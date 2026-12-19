"""Clay-style enrichment waterfall helper, dummy-data build.

Expertise shown here is the decision logic inside an enrichment table, not
an API client: per-field provider order, confidence scoring, email
verification states, catch-all handling, role-based and disposable holds,
domain-match checks, deduplication with a shared cache, simulated rate
limits, transient-error retry and fallback, a per-row budget guard, field
provenance, and cost per enriched record.

All rows, providers, costs and results are dummy fixtures. No API calls,
no real people or companies, no client table. Domains use .invalid.
"""
import csv
import io
import json
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    name: str
    cost: float
    reliability: float
    rate_limit: int


PROVIDERS = {
    "provider_a": Provider("provider_a", cost=1.0, reliability=0.82, rate_limit=10),
    "provider_b": Provider("provider_b", cost=2.0, reliability=0.90, rate_limit=100),
    "provider_c": Provider("provider_c", cost=1.0, reliability=0.78, rate_limit=100),
    "provider_d": Provider("provider_d", cost=4.0, reliability=0.94, rate_limit=100),
    "pattern_guess": Provider("pattern_guess", cost=0.0, reliability=0.30, rate_limit=1000),
}

# Field order matters: company_domain first so the email step can check
# that a returned email actually belongs to the company domain.
WATERFALL = {
    "company_domain": ["provider_b", "provider_c"],
    "email": ["provider_a", "provider_b", "provider_d", "pattern_guess"],
    "title": ["provider_a", "provider_c", "provider_d"],
    "linkedin_url": ["provider_c", "provider_d"],
    "employee_band": ["provider_c", "provider_b"],
}

THRESHOLDS = {"email": 0.80, "company_domain": 0.70, "title": 0.70,
              "linkedin_url": 0.70, "employee_band": 0.65}

# Catch-all means the domain accepts mail for any address, so the specific
# mailbox is unproven: held for review, never sequencer-ready.
VERIFICATION_SCORES = {
    "verified": 1.00, "catch_all": 0.55, "unknown": 0.45,
    "risky": 0.30, "unverified": 0.20, "invalid": 0.00,
}
ROLE_LOCALPARTS = {"info", "sales", "hello", "contact", "support", "admin", "team", "office"}
DISPOSABLE_DOMAINS = {"mailinator.invalid", "tempmail.invalid", "guerrillamail.invalid"}
TRANSIENT_ERRORS = {"timeout", "provider_error"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class ProviderResult:
    value: str = ""
    verification: str = "unknown"
    error: str = ""
    retryable: bool = False

    @classmethod
    def coerce(cls, raw):
        if raw is None:
            return cls(error="no_match")
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, dict):
            return cls(value=raw.get("value", ""),
                       verification=raw.get("verification", "unknown"),
                       error=raw.get("error", ""),
                       retryable=bool(raw.get("retryable", False)))
        value, verified = raw
        return cls(value=value, verification="verified" if verified else "unverified")


def confidence(provider_name, result, field, row):
    provider = PROVIDERS[provider_name]
    score = 0.45 * provider.reliability + 0.55 * VERIFICATION_SCORES.get(result.verification, 0.45)
    notes = []
    if field == "email" and result.value:
        local, _, domain = result.value.partition("@")
        if local.lower() in ROLE_LOCALPARTS:
            score -= 0.35
            notes.append("role-based mailbox")
        if domain.lower() in DISPOSABLE_DOMAINS:
            score -= 0.50
            notes.append("disposable domain")
        known = (row.get("company_domain") or "").lower()
        if known and domain.lower() != known:
            score -= 0.25
            notes.append(f"domain mismatch vs {known}")
        if not EMAIL_RE.match(result.value):
            score = 0.0
            notes.append("malformed address")
    return round(max(0.0, min(1.0, score)), 3), notes


def classify_email(value, verification):
    if not value:
        return "empty"
    local, _, domain = value.partition("@")
    if verification == "invalid" or not EMAIL_RE.match(value):
        return "suppress"
    if domain.lower() in DISPOSABLE_DOMAINS:
        return "suppress"
    if local.lower() in ROLE_LOCALPARTS:
        return "role_based_hold"
    if verification == "catch_all":
        return "catch_all_review"
    if verification == "verified":
        return "sendable"
    return "hold_unverified"


def person_key(row):
    norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return (norm(row.get("name")), norm(row.get("company")))


@dataclass
class Report:
    rows: list
    log: list = dc_field(default_factory=list)
    total_cost: float = 0.0
    provenance: dict = dc_field(default_factory=dict)
    held: list = dc_field(default_factory=list)
    suppressed: list = dc_field(default_factory=list)
    metrics: dict = dc_field(default_factory=dict)


def load_dummy_data(base=None):
    base = Path(base) if base else Path(__file__).parent
    with open(base / "dummy_rows.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    raw = json.loads((base / "dummy_provider_results.json").read_text())
    results = {}
    for key, value in raw.items():
        row_index, field, provider = key.split("|")
        results[(int(row_index), field, provider)] = ProviderResult.coerce(value)
    return rows, results


DUMMY_ROWS, DUMMY_RESULTS = load_dummy_data()


def enrich_detailed(rows, results=None, budget_per_row=25.0, max_retries=1):
    results = DUMMY_RESULTS if results is None else {
        k: ProviderResult.coerce(v) for k, v in results.items()}
    report = Report(rows=rows)
    calls = {name: 0 for name in PROVIDERS}
    cache = {}
    fills = {f: 0 for f in WATERFALL}
    attempts = {f: 0 for f in WATERFALL}
    provider_fills = {name: 0 for name in PROVIDERS}
    enriched_rows = set()
    wasted = 0.0

    for i, row in enumerate(rows):
        key = person_key(row)
        if key in cache and all(not row.get(f) for f in WATERFALL if f in row):
            source_index, filled = cache[key]
            for f, value in filled.items():
                if f in row and not row.get(f):
                    row[f] = value
                    report.provenance[(i, f)] = {"source": "dedupe_cache",
                                                  "from_row": source_index, "cost": 0.0}
            report.log.append(
                f"row {i}: duplicate of row {source_index} ({row.get('name')}), "
                f"served from dedupe cache, cost 0")
            continue

        row_cost = 0.0
        filled_here = {}
        for field, provider_names in WATERFALL.items():
            if field not in row:
                continue
            if row.get(field):
                report.log.append(f"row {i} {field}: already filled, skipped, cost 0")
                report.provenance[(i, field)] = {"source": "pre_existing", "cost": 0.0}
                filled_here[field] = row[field]
                continue
            for provider_name in provider_names:
                provider = PROVIDERS[provider_name]
                if calls[provider_name] >= provider.rate_limit:
                    report.log.append(
                        f"row {i} {field}: {provider_name} rate limit reached "
                        f"({provider.rate_limit}/window), deferred, fallback next")
                    continue
                if provider_name == "provider_d" and row.get("account_tier") != "tier_1":
                    report.log.append(
                        f"row {i} {field}: provider_d premium fallback gated to tier_1 accounts, skipped")
                    continue
                if row_cost + provider.cost > budget_per_row:
                    report.log.append(
                        f"row {i} {field}: budget guard, {provider_name} cost "
                        f"{provider.cost:g} would exceed per-row cap {budget_per_row:g}, skipped")
                    continue
                attempt = 0
                while True:
                    attempt += 1
                    calls[provider_name] += 1
                    attempts[field] += 1
                    result = results.get((i, field, provider_name),
                                         ProviderResult(error="no_match"))
                    if attempt > 1:
                        result = results.get((i, field, f"{provider_name}#{attempt}"), result)
                    if result.error in TRANSIENT_ERRORS:
                        retry = attempt <= max_retries and result.retryable
                        report.log.append(
                            f"row {i} {field}: {provider_name} {result.error} "
                            f"(attempt {attempt}), cost 0, "
                            + ("retrying" if retry else "fallback next"))
                        if retry:
                            continue
                        break
                    if result.error == "rate_limited":
                        calls[provider_name] = provider.rate_limit
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned rate_limited, "
                            f"provider parked for this window, fallback next")
                        break
                    report.total_cost += provider.cost
                    row_cost += provider.cost
                    if not result.value:
                        wasted += provider.cost
                        report.log.append(
                            f"row {i} {field}: {provider_name} empty, cost {provider.cost:g}, next")
                        break
                    score, notes = confidence(provider_name, result, field, row)
                    readiness = classify_email(result.value, result.verification) if field == "email" else ""
                    note_text = f" [{'; '.join(notes)}]" if notes else ""
                    if readiness == "suppress" or result.verification == "invalid":
                        report.suppressed.append({"row": i, "field": field, "value": result.value,
                                                  "provider": provider_name,
                                                  "reason": readiness or "invalid"})
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned {result.value!r} "
                            f"({result.verification}), suppressed, never written, cost {provider.cost:g}")
                        break
                    if score >= THRESHOLDS[field] and readiness in ("", "sendable"):
                        row[field] = result.value
                        filled_here[field] = result.value
                        fills[field] += 1
                        provider_fills[provider_name] += 1
                        enriched_rows.add(i)
                        report.provenance[(i, field)] = {
                            "source": provider_name, "confidence": score,
                            "verification": result.verification, "cost": provider.cost}
                        report.log.append(
                            f"row {i} {field}: filled by {provider_name} "
                            f"({result.verification}, confidence {score:.2f}), cost {provider.cost:g}, stop")
                    else:
                        reason = readiness or f"below threshold {THRESHOLDS[field]:.2f}"
                        report.held.append({"row": i, "field": field, "value": result.value,
                                            "provider": provider_name, "confidence": score,
                                            "verification": result.verification, "reason": reason})
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned {result.value!r} "
                            f"({result.verification}, confidence {score:.2f}){note_text}, "
                            f"held ({reason}), not written, cost {provider.cost:g}, next")
                    break
                if row.get(field):
                    break
            else:
                report.log.append(f"row {i} {field}: waterfall exhausted, left empty, fail closed")
        cache[key] = (i, dict(filled_here))
        report.provenance[(i, "_row_cost")] = {"cost": row_cost}

    total_fills = sum(fills.values())
    report.metrics = {
        "total_cost": report.total_cost,
        "enriched_records": len(enriched_rows),
        "cost_per_enriched_record": round(report.total_cost / len(enriched_rows), 2) if enriched_rows else None,
        "filled_fields": total_fills,
        "cost_per_filled_field": round(report.total_cost / total_fills, 2) if total_fills else None,
        "wasted_spend_empty_results": wasted,
        "held_candidates": len(report.held),
        "suppressed": len(report.suppressed),
        "fills_per_attempt_by_field": {f: (round(fills[f] / attempts[f], 2) if attempts[f] else None)
                               for f in WATERFALL},
        "fills_by_provider": {k: v for k, v in provider_fills.items() if v},
        "calls_by_provider": {k: v for k, v in calls.items() if v},
    }
    return report


def enrich(rows, results=None, **kwargs):
    report = enrich_detailed(rows, results, **kwargs)
    return report.rows, report.log, report.total_cost


if __name__ == "__main__":
    print("Waterfall run on dummy data only. No API calls, no real people or companies.\n")
    report = enrich_detailed([dict(r) for r in DUMMY_ROWS])
    for line in report.log:
        print("-", line)
    print("\nMetrics (dummy cost units):")
    for k, v in report.metrics.items():
        print(f"  {k}: {v}")
    print("\nHeld candidates (review queue, not sequencer-ready):")
    for h in report.held:
        print(f"  row {h['row']} {h['field']} {h['value']} via {h['provider']} "
              f"confidence {h['confidence']:.2f} reason {h['reason']}")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(report.rows[0].keys()))
    writer.writeheader()
    writer.writerows(report.rows)
    print("\n" + out.getvalue())

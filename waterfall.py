"""Clay-style enrichment waterfall helper, synthetic-data build.

Expertise shown here is the decision logic inside an enrichment table, not
an API client: per-field provider order, confidence scoring, email
verification states, catch-all handling, role-based and disposable holds,
domain-match checks, suppression that cannot re-enter through a later
provider, person and company deduplication, simulated rate-limit windows,
transient-error retry and fallback, per-row and global budget guards, stop
rules, an append-only call ledger, field provenance, and cost per sendable
contact.

All rows, providers, costs and results are synthetic fixtures. No API calls,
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
    """Provider configuration as data, not hardcoded branches.

    billing_mode: "per_call" charges every answered call including empty
    results. "per_match" charges only when a value is returned. The choice
    can reverse the best provider order, so it belongs in config.
    eligible_tiers: empty tuple means every tier may buy from this provider.
    source_group: providers sharing a group tend to share underlying data,
    so their coverage overlaps. Used by the synthetic generator and audit.
    """
    name: str
    cost: float
    reliability: float
    rate_limit: int
    billing_mode: str = "per_call"
    eligible_tiers: tuple = ()
    source_group: str = ""


PROVIDERS = {
    "provider_a": Provider("provider_a", cost=1.0, reliability=0.82, rate_limit=10,
                           source_group="group_1"),
    "provider_b": Provider("provider_b", cost=2.0, reliability=0.90, rate_limit=100,
                           source_group="group_2"),
    "provider_c": Provider("provider_c", cost=1.0, reliability=0.78, rate_limit=100,
                           source_group="group_1"),
    "provider_d": Provider("provider_d", cost=4.0, reliability=0.94, rate_limit=100,
                           eligible_tiers=("tier_1",), source_group="group_3"),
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

# Company-level fields are bought once per company, not once per contact.
COMPANY_FIELDS = ("company_domain", "employee_band")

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
COMPANY_SUFFIXES = {"inc", "ltd", "llc", "plc", "gmbh", "demo", "co", "company",
                    "group", "holdings", "the"}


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


def confidence(provider_name, result, field, row, providers=None):
    provider = (providers or PROVIDERS)[provider_name]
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


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def person_key(row):
    """Dedupe key, or None when identity is too weak to match on.

    Blank or fully non-Latin names and companies normalise to empty strings.
    Matching on an empty key would hand one person another person's email,
    so weak identities never dedupe.
    """
    name, company = _norm(row.get("name")), _norm(row.get("company"))
    if not name or not company:
        return None
    # Segment tie-breakers: two different people can share a name at one
    # company. Region and seniority, when present, must also match before
    # a cached email is served. Production should key on a stable person
    # ID or LinkedIn URL where available. This key is a floor, not proof.
    return (name, company, _norm(row.get("region")), _norm(row.get("seniority")))


def company_key(row):
    words = [w for w in re.split(r"[^a-z0-9]+", (row.get("company") or "").lower())
             if w and w not in COMPANY_SUFFIXES]
    key = "".join(words)
    return key or None


@dataclass
class Report:
    rows: list
    log: list = dc_field(default_factory=list)
    total_cost: float = 0.0
    provenance: dict = dc_field(default_factory=dict)
    held: list = dc_field(default_factory=list)
    suppressed: list = dc_field(default_factory=list)
    metrics: dict = dc_field(default_factory=dict)
    # Append-only ledger: one event per provider call. Every money metric
    # must reconcile to this list.
    ledger: list = dc_field(default_factory=list)
    quarantined: list = dc_field(default_factory=list)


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


def enrich_detailed(rows, results=None, budget_per_row=25.0, max_retries=1,
                    providers=None, waterfall=None, thresholds=None,
                    rate_window_ticks=None, global_budget=None,
                    stop_on_no_domain=False, stop_on_catch_all=False,
                    company_cache=True, policy_name="default"):
    """Run the waterfall.

    rate_window_ticks: simulated clock. Every provider attempt advances the
    clock one tick. Provider call counts reset each window of this many
    ticks, so capacity returns instead of a limit lasting the whole run.
    None keeps the legacy whole-run window used by the 9-row fixture.
    stop_on_no_domain: do not buy email lookups when no company domain was
    resolved. An email that cannot be domain-checked is not sendable, so
    the spend buys nothing the sequencer can use.
    stop_on_catch_all: once a domain is known catch-all, further email
    providers cannot prove the mailbox either. Stop and route to review.
    """
    providers = providers or PROVIDERS
    waterfall = waterfall or WATERFALL
    thresholds = thresholds or THRESHOLDS
    results = DUMMY_RESULTS if results is None else {
        k: ProviderResult.coerce(v) for k, v in results.items()}
    report = Report(rows=rows)
    calls = {name: 0 for name in providers}
    total_calls = {name: 0 for name in providers}
    cache = {}
    company_fills = {}
    suppressed_values = set()
    catch_all_domains = set()
    fills = {f: 0 for f in waterfall}
    attempts = {f: 0 for f in waterfall}
    provider_fills = {name: 0 for name in providers}
    enriched_rows = set()
    sendable_rows = set()
    waste = {"empty": 0.0, "held": 0.0, "suppressed": 0.0}
    dedupe_savings_rows = 0
    company_cache_hits = 0
    tick = 0
    current_window = 0

    def ledger_event(i, field, provider_name, cost, outcome, reason=""):
        report.ledger.append({
            "tick": tick, "window": current_window, "row": i, "field": field,
            "provider": provider_name, "cost": round(cost, 4),
            "outcome": outcome, "reason": reason, "policy": policy_name,
        })

    for i, row in enumerate(rows):
        key = person_key(row)
        if key and key in cache and all(not row.get(f) for f in waterfall if f in row):
            source_index, filled = cache[key]
            for f, value in filled.items():
                if f in row and not row.get(f):
                    row[f] = value
                    report.provenance[(i, f)] = {"source": "dedupe_cache",
                                                  "from_row": source_index, "cost": 0.0}
                    if f == "email" and value:
                        sendable_rows.add(i)
            dedupe_savings_rows += 1
            report.log.append(
                f"row {i}: duplicate of row {source_index} ({row.get('name')}), "
                f"served from dedupe cache, cost 0")
            report.provenance[(i, "_row_cost")] = {"cost": 0.0}
            continue

        row_cost = 0.0
        filled_here = {}
        ckey = company_key(row) if company_cache else None
        for field, provider_names in waterfall.items():
            if field not in row:
                continue
            if row.get(field):
                report.log.append(f"row {i} {field}: already filled, skipped, cost 0")
                report.provenance[(i, field)] = {"source": "pre_existing", "cost": 0.0}
                filled_here[field] = row[field]
                if ckey and field in COMPANY_FIELDS:
                    company_fills.setdefault(ckey, {})[field] = row[field]
                continue
            if ckey and field in COMPANY_FIELDS and company_fills.get(ckey, {}).get(field):
                row[field] = company_fills[ckey][field]
                filled_here[field] = row[field]
                company_cache_hits += 1
                report.provenance[(i, field)] = {"source": "company_cache", "cost": 0.0}
                report.log.append(
                    f"row {i} {field}: served from company cache, cost 0")
                continue
            if (field == "email" and stop_on_catch_all
                    and (row.get("company_domain") or "").lower() in catch_all_domains):
                report.log.append(
                    f"row {i} email: stop rule, domain "
                    f"{row.get('company_domain')} already known catch-all, "
                    f"email spend skipped, routed to review")
                ledger_event(i, field, "", 0.0, "stop_catch_all_domain")
                continue
            if field == "email" and stop_on_no_domain and not row.get("company_domain"):
                report.log.append(
                    f"row {i} email: stop rule, no company domain resolved, "
                    f"email spend skipped, cost 0")
                ledger_event(i, field, "", 0.0, "stop_no_domain")
                continue
            field_done = False
            for provider_name in provider_names:
                if field_done:
                    break
                provider = providers[provider_name]
                if provider.eligible_tiers and row.get("account_tier") not in provider.eligible_tiers:
                    report.log.append(
                        f"row {i} {field}: {provider_name} premium fallback gated to "
                        f"{'/'.join(provider.eligible_tiers)} accounts, skipped")
                    continue
                if calls[provider_name] >= provider.rate_limit:
                    if rate_window_ticks:
                        # Deferral queue: wait for the next window instead of
                        # dropping the lookup. The simulated clock advances,
                        # capacity returns, and the same provider is retried.
                        tick = (current_window + 1) * rate_window_ticks
                        current_window += 1
                        calls = {name: 0 for name in providers}
                        report.log.append(
                            f"row {i} {field}: {provider_name} rate limit reached "
                            f"({provider.rate_limit}/window), deferred to window "
                            f"{current_window}, capacity reset")
                        ledger_event(i, field, provider_name, 0.0, "rate_limited_defer")
                    else:
                        report.log.append(
                            f"row {i} {field}: {provider_name} rate limit reached "
                            f"({provider.rate_limit}/window), deferred, fallback next")
                        ledger_event(i, field, provider_name, 0.0, "rate_limited_defer")
                        continue
                if row_cost + provider.cost > budget_per_row:
                    report.log.append(
                        f"row {i} {field}: budget guard, {provider_name} cost "
                        f"{provider.cost:g} would exceed per-row cap {budget_per_row:g}, skipped")
                    ledger_event(i, field, provider_name, 0.0, "budget_guard_row")
                    continue
                if global_budget is not None and report.total_cost + provider.cost > global_budget:
                    report.log.append(
                        f"row {i} {field}: global budget guard, {provider_name} cost "
                        f"{provider.cost:g} would exceed run cap {global_budget:g}, skipped")
                    ledger_event(i, field, provider_name, 0.0, "budget_guard_global")
                    continue
                attempt = 0
                while True:
                    attempt += 1
                    tick += 1
                    if rate_window_ticks:
                        window = tick // rate_window_ticks
                        if window != current_window:
                            current_window = window
                            calls = {name: 0 for name in providers}
                    calls[provider_name] += 1
                    total_calls[provider_name] += 1
                    attempts[field] += 1
                    result = results.get((i, field, provider_name),
                                         ProviderResult(error="no_match"))
                    if attempt > 1:
                        result = results.get((i, field, f"{provider_name}#{attempt}"), result)
                    if result.error in TRANSIENT_ERRORS:
                        retry = attempt <= max_retries and result.retryable
                        ledger_event(i, field, provider_name, 0.0, "transient_error",
                                     result.error)
                        report.log.append(
                            f"row {i} {field}: {provider_name} {result.error} "
                            f"(attempt {attempt}), cost 0, "
                            + ("retrying" if retry else "fallback next"))
                        if retry:
                            continue
                        break
                    if result.error == "rate_limited":
                        calls[provider_name] = provider.rate_limit
                        ledger_event(i, field, provider_name, 0.0, "rate_limited")
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned rate_limited, "
                            f"provider parked for this window, fallback next")
                        break
                    charge = provider.cost
                    if provider.billing_mode == "per_match" and not result.value:
                        charge = 0.0
                    report.total_cost += charge
                    row_cost += charge
                    if not result.value:
                        waste["empty"] += charge
                        ledger_event(i, field, provider_name, charge, "empty")
                        report.log.append(
                            f"row {i} {field}: {provider_name} empty, cost {charge:g}, next")
                        break
                    score, notes = confidence(provider_name, result, field, row, providers)
                    readiness = classify_email(result.value, result.verification) if field == "email" else ""
                    note_text = f" [{'; '.join(notes)}]" if notes else ""
                    norm_value = result.value.strip().lower()
                    if readiness == "suppress" or result.verification == "invalid":
                        suppressed_values.add(norm_value)
                        waste["suppressed"] += charge
                        ledger_event(i, field, provider_name, charge, "suppressed",
                                     readiness or "invalid")
                        report.suppressed.append({"row": i, "field": field, "value": result.value,
                                                  "provider": provider_name,
                                                  "reason": readiness or "invalid"})
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned {result.value!r} "
                            f"({result.verification}), suppressed, never written, cost {charge:g}")
                        break
                    if norm_value in suppressed_values:
                        # A value one provider called invalid does not become
                        # sendable because a later provider disagrees. The
                        # conflict goes to review, never to the sequencer.
                        waste["held"] += charge
                        ledger_event(i, field, provider_name, charge, "held",
                                     "suppression_conflict")
                        report.held.append({"row": i, "field": field, "value": result.value,
                                            "provider": provider_name, "confidence": score,
                                            "verification": result.verification,
                                            "reason": "suppression_conflict"})
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned {result.value!r} "
                            f"({result.verification}) but the value is suppressed, "
                            f"held (suppression_conflict), not written, cost {charge:g}, next")
                        break
                    if score >= thresholds[field] and readiness in ("", "sendable"):
                        row[field] = result.value
                        filled_here[field] = result.value
                        fills[field] += 1
                        provider_fills[provider_name] += 1
                        enriched_rows.add(i)
                        if field == "email":
                            sendable_rows.add(i)
                        if ckey and field in COMPANY_FIELDS:
                            company_fills.setdefault(ckey, {})[field] = result.value
                        report.provenance[(i, field)] = {
                            "source": provider_name, "confidence": score,
                            "verification": result.verification, "cost": charge}
                        ledger_event(i, field, provider_name, charge, "filled")
                        report.log.append(
                            f"row {i} {field}: filled by {provider_name} "
                            f"({result.verification}, confidence {score:.2f}), cost {charge:g}, stop")
                        field_done = True
                    else:
                        reason = readiness or f"below threshold {thresholds[field]:.2f}"
                        waste["held"] += charge
                        ledger_event(i, field, provider_name, charge, "held", reason)
                        report.held.append({"row": i, "field": field, "value": result.value,
                                            "provider": provider_name, "confidence": score,
                                            "verification": result.verification, "reason": reason})
                        report.log.append(
                            f"row {i} {field}: {provider_name} returned {result.value!r} "
                            f"({result.verification}, confidence {score:.2f}){note_text}, "
                            f"held ({reason}), not written, cost {charge:g}, next")
                        if field == "email" and reason == "catch_all_review":
                            if row.get("company_domain"):
                                catch_all_domains.add(row["company_domain"].lower())
                        if field == "email" and stop_on_catch_all and reason == "catch_all_review":
                            report.log.append(
                                f"row {i} email: stop rule, domain is catch-all, "
                                f"further email spend skipped, routed to review")
                            ledger_event(i, field, "", 0.0, "stop_catch_all")
                            field_done = True
                    break
                if row.get(field):
                    break
            else:
                report.log.append(f"row {i} {field}: waterfall exhausted, left empty, fail closed")
            if not row.get(field) and not field_done:
                pass
        if key:
            cache[key] = (i, dict(filled_here))
        report.provenance[(i, "_row_cost")] = {"cost": round(row_cost, 4)}

    total_fills = sum(fills.values())
    wasted_total = round(sum(waste.values()), 4)
    report.total_cost = round(report.total_cost, 4)
    report.metrics = {
        "total_cost": report.total_cost,
        "ledger_total": round(sum(e["cost"] for e in report.ledger), 4),
        "enriched_records": len(enriched_rows),
        "cost_per_enriched_record": round(report.total_cost / len(enriched_rows), 2) if enriched_rows else None,
        "sendable_emails_written": len(sendable_rows),
        "cost_per_sendable_email": round(report.total_cost / len(sendable_rows), 2) if sendable_rows else None,
        "unique_sendable_emails": len({(rows[i].get("email") or "").lower() for i in sendable_rows}),
        "cost_per_unique_sendable_email": round(report.total_cost / len({(rows[i].get("email") or "").lower() for i in sendable_rows}), 2) if sendable_rows else None,
        "filled_fields": total_fills,
        "cost_per_filled_field": round(report.total_cost / total_fills, 2) if total_fills else None,
        "wasted_spend_empty_results": round(waste["empty"], 4),
        "wasted_spend_held_results": round(waste["held"], 4),
        "wasted_spend_suppressed_results": round(waste["suppressed"], 4),
        "wasted_spend_total": wasted_total,
        "held_candidates": len(report.held),
        "suppressed": len(report.suppressed),
        "dedupe_cache_rows": dedupe_savings_rows,
        "company_cache_hits": company_cache_hits,
        "fills_per_attempt_by_field": {f: (round(fills[f] / attempts[f], 2) if attempts[f] else None)
                               for f in waterfall},
        "fills_by_provider": {k: v for k, v in provider_fills.items() if v},
        "calls_by_provider": {k: v for k, v in total_calls.items() if v},
        "ledger_events": len(report.ledger),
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

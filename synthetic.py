"""Deterministic synthetic dataset for the enrichment waterfall.

Everything here is invented and labelled synthetic. No real people,
companies, providers or prices. Domains use .invalid and provider names are
generic (provider_a to provider_g, pattern_guess).

Design choices that keep the economics honest:

1. Correlated misses. Each contact has a difficulty level and each provider
   belongs to a source group. Providers in one group share a latent draw per
   contact and field, so they tend to miss the same hard contacts. Later
   waterfall steps therefore add less coverage than independence would imply.
2. Catch-all is a domain property, assigned once per company, consistent
   across contacts and providers. It is not a per-email coin flip.
3. Truth is separate from reported status. A provider can report verified
   for a stale or catch-all address (false verified) and invalid for a good
   address (false invalid). The engine never sees truth labels. Only the
   evaluator in economics.py does.
4. Coverage varies by segment: tier, region, seniority and company size.
   One provider is stronger outside North America and Europe, another is
   stronger on enterprise accounts, so order tradeoffs are segment-specific.
5. Billing modes differ. Per-match providers charge nothing for empty
   results, which can reverse the best order versus per-call providers.
6. Outcomes are pre-generated for every contact, field and provider before
   any policy runs, so every policy faces the same world. Policy choice
   cannot change the randomness it is scored on.
"""
import random
from dataclasses import replace

from waterfall import Provider, ProviderResult

SYNTHETIC_PROVIDERS = {
    "provider_a": Provider("provider_a", cost=1.0, reliability=0.82, rate_limit=400,
                           billing_mode="per_call", source_group="group_1"),
    "provider_b": Provider("provider_b", cost=2.0, reliability=0.90, rate_limit=400,
                           billing_mode="per_call", source_group="group_2"),
    "provider_c": Provider("provider_c", cost=1.0, reliability=0.78, rate_limit=400,
                           billing_mode="per_match", source_group="group_1"),
    "provider_d": Provider("provider_d", cost=4.0, reliability=0.94, rate_limit=250,
                           billing_mode="per_call", eligible_tiers=("tier_1",),
                           source_group="group_3"),
    "provider_e": Provider("provider_e", cost=1.5, reliability=0.86, rate_limit=400,
                           billing_mode="per_match", source_group="group_2"),
    "provider_f": Provider("provider_f", cost=2.5, reliability=0.92, rate_limit=300,
                           billing_mode="per_call",
                           eligible_tiers=("tier_1", "tier_2"),
                           source_group="group_3"),
    "provider_g": Provider("provider_g", cost=0.5, reliability=0.68, rate_limit=500,
                           billing_mode="per_call", source_group="group_1"),
    "pattern_guess": Provider("pattern_guess", cost=0.0, reliability=0.30,
                              rate_limit=100000),
}

# Assumed provider profiles. These are modelling assumptions chosen to make
# tradeoffs visible, not measurements of any real vendor.
# coverage: base probability of returning a value for a medium contact.
# accuracy: probability a returned value is the current true value.
PROVIDER_PROFILES = {
    "provider_a": {"coverage": {"company_domain": 0.55, "email": 0.52, "title": 0.60,
                                "linkedin_url": 0.35, "employee_band": 0.40},
                   "accuracy": 0.90, "false_verified": 0.06},
    "provider_b": {"coverage": {"company_domain": 0.72, "email": 0.58, "title": 0.55,
                                "linkedin_url": 0.45, "employee_band": 0.62},
                   "accuracy": 0.93, "false_verified": 0.04},
    "provider_c": {"coverage": {"company_domain": 0.68, "email": 0.30, "title": 0.52,
                                "linkedin_url": 0.55, "employee_band": 0.70},
                   "accuracy": 0.88, "false_verified": 0.08},
    "provider_d": {"coverage": {"company_domain": 0.80, "email": 0.66, "title": 0.70,
                                "linkedin_url": 0.68, "employee_band": 0.66},
                   "accuracy": 0.96, "false_verified": 0.02},
    "provider_e": {"coverage": {"company_domain": 0.60, "email": 0.50, "title": 0.48,
                                "linkedin_url": 0.40, "employee_band": 0.45},
                   "accuracy": 0.91, "false_verified": 0.05},
    "provider_f": {"coverage": {"company_domain": 0.74, "email": 0.60, "title": 0.62,
                                "linkedin_url": 0.58, "employee_band": 0.58},
                   "accuracy": 0.95, "false_verified": 0.03},
    "provider_g": {"coverage": {"company_domain": 0.45, "email": 0.42, "title": 0.38,
                                "linkedin_url": 0.22, "employee_band": 0.30},
                   "accuracy": 0.78, "false_verified": 0.14},
    "pattern_guess": {"coverage": {"email": 0.35}, "accuracy": 0.55,
                      "false_verified": 0.0},
}

SYNTHETIC_WATERFALL = {
    "company_domain": ["provider_c", "provider_g", "provider_b"],
    "email": ["provider_c", "provider_e", "provider_a", "provider_f",
              "provider_b", "pattern_guess"],
    "title": ["provider_a", "provider_c", "provider_e", "provider_d"],
    "linkedin_url": ["provider_c", "provider_e", "provider_f", "provider_d"],
    "employee_band": ["provider_c", "provider_b"],
}

REGIONS = ["north_america", "europe", "latam", "apac", "africa"]
REGION_WEIGHTS = [0.42, 0.30, 0.10, 0.12, 0.06]
SENIORITIES = ["c_level", "vp", "director", "manager", "individual_contributor"]
SENIORITY_WEIGHTS = [0.10, 0.20, 0.30, 0.25, 0.15]
TIERS = ["tier_1", "tier_2", "tier_3"]
TIER_WEIGHTS = [0.25, 0.40, 0.35]
SIZE_BANDS = ["11-50", "51-200", "201-500", "501-1000", "1001-5000", "5001+"]
TITLES = ["VP Revenue (synthetic)", "Head of Growth (synthetic)",
          "Director of Sales (synthetic)", "Growth Lead (synthetic)",
          "Chief Revenue Officer (synthetic)", "Marketing Manager (synthetic)"]
DIFFICULTY = [("easy", 0.45, 1.18), ("medium", 0.35, 0.88), ("hard", 0.20, 0.48)]


def _weighted(rng, items, weights):
    return rng.choices(items, weights=weights, k=1)[0]


def _segment_multiplier(provider, row, company):
    mult = 1.0
    if provider == "provider_e" and row["region"] in ("latam", "apac", "africa"):
        mult *= 1.35
    if provider == "provider_e" and row["region"] in ("north_america", "europe"):
        mult *= 0.85
    if provider == "provider_f" and company["employee_band"] in ("1001-5000", "5001+"):
        mult *= 1.20
    if provider == "provider_g" and row["seniority"] == "individual_contributor":
        mult *= 0.75
    if row["seniority"] in ("c_level", "vp"):
        mult *= 1.08
    if company["account_tier"] == "tier_1":
        mult *= 1.05
    if company["account_tier"] == "tier_3":
        mult *= 0.94
    return mult


def generate_dataset(n_rows=3000, seed=42):
    """Return (rows, results, truth, meta).

    rows: input rows the engine may see.
    results: pre-generated provider outcomes keyed (row, field, provider),
    plus (row, field, provider#2) retry outcomes after transient errors.
    truth: labels only the evaluator may see, keyed by row index.
    """
    rng = random.Random(seed)
    n_companies = max(40, n_rows // 4)
    companies = []
    for c in range(n_companies):
        tier = _weighted(rng, TIERS, TIER_WEIGHTS)
        companies.append({
            "company": f"Synthetic Company {c + 1:04d}",
            "domain": f"company{c + 1:04d}.invalid",
            "account_tier": tier,
            "employee_band": _weighted(rng, SIZE_BANDS, [0.18, 0.26, 0.22, 0.16, 0.12, 0.06]),
            "catch_all": rng.random() < 0.18,
        })

    rows, truth = [], {}
    person_seq = 0
    base_people = []
    for i in range(n_rows):
        roll = rng.random()
        if base_people and roll < 0.07:
            # Labelled duplicate import of an earlier person.
            src = rng.choice(base_people)
            row = dict(src["row"])
            for f in ("company_domain", "email", "title", "linkedin_url", "employee_band"):
                row[f] = ""
            row["contact_id"] = f"syn-{i + 1:05d}"
            rows.append(row)
            truth[i] = dict(src["truth"], duplicate_of=src["truth"]["person_id"])
            continue
        if roll < 0.075:
            # Weak identity row. Validation must quarantine it, and dedupe
            # must never match it to another blank identity.
            company = rng.choice(companies)
            row = {"contact_id": f"syn-{i + 1:05d}", "name": "", "company": "",
                   "account_tier": company["account_tier"],
                   "region": _weighted(rng, REGIONS, REGION_WEIGHTS),
                   "seniority": _weighted(rng, SENIORITIES, SENIORITY_WEIGHTS),
                   "company_size": company["employee_band"],
                   "company_domain": "", "email": "", "title": "",
                   "linkedin_url": "", "employee_band": ""}
            rows.append(row)
            truth[i] = {"person_id": f"person-weak-{i}", "email_state": "unknown",
                        "true_email": "", "duplicate_of": "", "weak_identity": True}
            continue

        person_seq += 1
        company = rng.choice(companies)
        region = _weighted(rng, REGIONS, REGION_WEIGHTS)
        seniority = _weighted(rng, SENIORITIES, SENIORITY_WEIGHTS)
        difficulty, _, diff_mult = rng.choices(
            DIFFICULTY, weights=[d[1] for d in DIFFICULTY], k=1)[0]
        # Same-name trap: a later person shares an earlier name at a
        # different company. Dedupe must not merge them.
        if base_people and rng.random() < 0.012:
            name = rng.choice(base_people)["row"]["name"]
        else:
            name = f"Synthetic Person {person_seq:05d}"
        local = f"person{person_seq:05d}"
        state_roll = rng.random()
        if company["catch_all"]:
            email_state = "catch_all"
            true_email = f"{local}@{company['domain']}"
        elif state_roll < 0.04:
            email_state, true_email = "role_only", f"sales@{company['domain']}"
        elif state_roll < 0.07:
            email_state, true_email = "invalid", f"{local}@{company['domain']}"
        elif state_roll < 0.08:
            email_state, true_email = "disposable", f"{local}@mailinator.invalid"
        elif state_roll < 0.13:
            email_state, true_email = "no_email", ""
        else:
            email_state, true_email = "sendable", f"{local}@{company['domain']}"

        row = {"contact_id": f"syn-{i + 1:05d}", "name": name,
               "company": company["company"],
               "account_tier": company["account_tier"], "region": region,
               "seniority": seniority, "company_size": company["employee_band"],
               "company_domain": "", "email": "", "title": "",
               "linkedin_url": "", "employee_band": ""}
        true_title = rng.choice(TITLES)
        true_linkedin = f"linkedin.invalid/in/synthetic-person-{person_seq:05d}"
        # About 8 percent of rows arrive partly pre-filled. Prefilled values
        # must never be overwritten or re-bought.
        if rng.random() < 0.08:
            row["company_domain"] = company["domain"]
            if email_state == "sendable" and rng.random() < 0.6:
                row["email"] = true_email
            if rng.random() < 0.5:
                row["title"] = true_title
        rows.append(row)
        t = {"person_id": f"person-{person_seq:05d}", "email_state": email_state,
             "true_email": true_email, "true_domain": company["domain"],
             "true_title": true_title, "true_linkedin": true_linkedin,
             "true_employee_band": company["employee_band"],
             "catch_all_domain": company["catch_all"],
             "difficulty": difficulty, "duplicate_of": "", "weak_identity": False,
             "_company": company, "_diff_mult": diff_mult, "_local": local}
        truth[i] = t
        base_people.append({"row": dict(row), "truth": t})

    # Pre-generate every provider outcome. Shared latent draws create
    # correlated coverage within a source group.
    results = {}
    fields = list(SYNTHETIC_WATERFALL)
    all_providers = sorted({p for ps in SYNTHETIC_WATERFALL.values() for p in ps}
                           | {"provider_a", "provider_b", "provider_d",
                              "provider_e", "provider_f", "provider_g"})
    for i, row in enumerate(rows):
        t = truth[i]
        if t.get("weak_identity"):
            continue
        company = t["_company"]
        for field in fields:
            group_latent = {}
            for provider in all_providers:
                profile = PROVIDER_PROFILES[provider]
                base_cov = profile["coverage"].get(field, 0.0)
                if base_cov <= 0:
                    continue
                group = SYNTHETIC_PROVIDERS[provider].source_group or provider
                if group not in group_latent:
                    group_latent[group] = rng.random()
                score = 0.65 * group_latent[group] + 0.35 * rng.random()
                coverage = min(0.97, base_cov * t["_diff_mult"]
                               * _segment_multiplier(provider, row, company))
                if rng.random() < 0.015 and provider != "pattern_guess":
                    results[(i, field, provider)] = ProviderResult(
                        error="timeout", retryable=True)
                    # Retry outcome is pre-generated too.
                    hit = score < coverage
                    results[(i, field, f"{provider}#2")] = _outcome(
                        rng, provider, field, row, t, company, hit)
                    continue
                hit = score < coverage
                results[(i, field, provider)] = _outcome(
                    rng, provider, field, row, t, company, hit)
    meta = {"n_rows": n_rows, "seed": seed, "n_companies": n_companies,
            "n_providers": len(SYNTHETIC_PROVIDERS),
            "provider_outcome_cells": len(results),
            "unique_persons": len({t["person_id"] for t in truth.values()
                                   if not t.get("weak_identity")}),
            "duplicate_rows": sum(1 for t in truth.values() if t.get("duplicate_of")),
            "weak_identity_rows": sum(1 for t in truth.values() if t.get("weak_identity")),
            "catch_all_companies": sum(1 for c in companies if c["catch_all"])}
    # Strip generator internals from truth before handing it to evaluators.
    for t in truth.values():
        for k in ("_company", "_diff_mult", "_local"):
            t.pop(k, None)
    return rows, results, truth, meta


def _outcome(rng, provider, field, row, t, company, hit):
    if not hit:
        return ProviderResult(error="no_match")
    profile = PROVIDER_PROFILES[provider]
    accurate = rng.random() < profile["accuracy"]
    if field == "company_domain":
        value = company["domain"] if accurate else f"old-{company['domain']}"
        return ProviderResult(value, "verified" if accurate else "unknown")
    if field == "employee_band":
        value = company["employee_band"] if accurate else "51-200"
        return ProviderResult(value, "verified" if accurate else "unknown")
    if field == "title":
        value = t["true_title"] if accurate else "Former Role (synthetic)"
        return ProviderResult(value, "verified" if accurate else "unknown")
    if field == "linkedin_url":
        value = t["true_linkedin"] if accurate else "linkedin.invalid/in/stale-profile"
        return ProviderResult(value, "verified" if accurate else "unknown")
    # Email.
    if provider == "pattern_guess":
        local = t["_local"] if accurate else "info"
        return ProviderResult(f"{local}@{company['domain']}", "unverified")
    if t["email_state"] == "no_email":
        # Provider invents a plausible address for someone with no mailbox.
        value = f"{t['_local']}@{company['domain']}"
        verification = "catch_all" if company["catch_all"] else (
            "verified" if rng.random() < profile["false_verified"] else "unknown")
        return ProviderResult(value, verification)
    if accurate:
        value = t["true_email"]
    elif t["email_state"] in ("sendable", "catch_all", "invalid"):
        value = f"{t['_local']}.old@{company['domain']}"
    else:
        value = t["true_email"]
    state = t["email_state"]
    if state == "sendable" and accurate:
        roll = rng.random()
        # False invalid: a good address reported invalid. Suppression then
        # blocks it even if a later provider disagrees, and that cost is
        # charged to the suppression rule in evaluation.
        verification = ("invalid" if roll < 0.015 else
                        "unknown" if roll < 0.045 else "verified")
    elif state == "catch_all" or company["catch_all"]:
        verification = ("verified" if rng.random() < profile["false_verified"]
                        else "catch_all")
    elif state == "invalid":
        verification = ("verified" if rng.random() < profile["false_verified"]
                        else "invalid")
    elif state == "disposable":
        verification = "verified" if rng.random() < 0.5 else "risky"
    elif state == "role_only":
        verification = "verified"
    else:
        verification = "unknown"
    if not accurate and state == "sendable":
        # Stale address reported with more confidence than it deserves.
        verification = ("verified" if rng.random() < profile["false_verified"] + 0.10
                        else "risky")
    return ProviderResult(value, verification)


def ungated_providers(providers=None):
    """Same providers with tier gates removed, for policy comparison."""
    providers = providers or SYNTHETIC_PROVIDERS
    return {name: replace(p, eligible_tiers=()) for name, p in providers.items()}


def scaled_price_providers(factor, providers=None):
    providers = providers or SYNTHETIC_PROVIDERS
    return {name: replace(p, cost=round(p.cost * factor, 4))
            for name, p in providers.items()}

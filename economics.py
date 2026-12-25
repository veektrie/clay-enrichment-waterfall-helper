"""Commercial layer: what a usable contact costs, and where to stop buying.

The engine in waterfall.py decides what gets written. This module scores
those decisions against synthetic truth labels the engine never sees, and
compares buying policies on the same pre-generated world:

- cost per unique, correct, sendable contact (the headline metric)
- coverage versus spend as providers are added, with marginal cost
- provider order tradeoffs (cheapest, coverage first, marginal value)
- stop rules, measured in units saved and contacts lost
- fixed-budget allocation across tiers
- calibration and holdout split for order selection
- price and value sensitivity, and range across seeds

All costs are synthetic units. Assumed value per correct sendable contact
is stated wherever a stop decision depends on it.
"""
import copy
from collections import Counter, defaultdict

from synthetic import (PROVIDER_PROFILES, SYNTHETIC_PROVIDERS,
                       SYNTHETIC_WATERFALL, generate_dataset,
                       scaled_price_providers, ungated_providers)
from validation import validate_rows
from waterfall import enrich_detailed

EMAIL_PROVIDERS = ["provider_a", "provider_b", "provider_c", "provider_d",
                   "provider_e", "provider_f", "provider_g"]
ASSUMED_VALUE_PER_CONTACT = 20.0


def prepare(rows, results):
    """Validate, quarantine weak rows, remap results to clean positions."""
    clean, quarantined = validate_rows(rows)
    pos = {r["_index"]: j for j, r in enumerate(clean)}
    remapped = {(pos[i], f, p): v for (i, f, p), v in results.items() if i in pos}
    return clean, quarantined, remapped


def run_policy(clean, remapped, email_order, providers=None, waterfall=None,
               stop_rules=True, global_budget=None, policy_name="policy",
               budget_per_row=30.0):
    providers = providers or SYNTHETIC_PROVIDERS
    wf = {f: list(ps) for f, ps in (waterfall or SYNTHETIC_WATERFALL).items()}
    wf["email"] = list(email_order)
    return enrich_detailed(
        copy.deepcopy(clean), remapped, providers=providers, waterfall=wf,
        rate_window_ticks=1000, budget_per_row=budget_per_row,
        stop_on_no_domain=stop_rules, stop_on_catch_all=stop_rules,
        global_budget=global_budget, policy_name=policy_name)


def evaluate(report, truth):
    """Score a run against truth. Unique people, not rows: a duplicate
    import of the same person is not a second contact."""
    correct, wrong, prefilled_correct = set(), set(), set()
    correct_by_tier, wrong_by_tier = Counter(), Counter()
    sendable_people = set()
    for row in report.rows:
        t = truth[row["_index"]]
        if t["email_state"] == "sendable":
            sendable_people.add(t["person_id"])
        email = (row.get("email") or "").lower()
        if not email:
            continue
        is_correct = email == t["true_email"].lower() and t["email_state"] == "sendable"
        if is_correct:
            correct.add(t["person_id"])
        else:
            if t["person_id"] not in wrong:
                wrong_by_tier[row["account_tier"]] += 1
            wrong.add(t["person_id"])
    # Prefilled correct contacts were not bought in this run. Exclude them
    # from the purchased denominator so the headline metric cannot flatter.
    for j, row in enumerate(report.rows):
        prov = report.provenance.get((j, "email"), {})
        t = truth[row["_index"]]
        email = (row.get("email") or "").lower()
        if (prov.get("source") == "pre_existing" and email
                and email == t["true_email"].lower()
                and t["email_state"] == "sendable"):
            prefilled_correct.add(t["person_id"])
    purchased_correct = correct - prefilled_correct
    counted = set()
    for row in report.rows:
        t = truth[row["_index"]]
        email = (row.get("email") or "").lower()
        if (email and t["person_id"] in purchased_correct
                and t["person_id"] not in counted
                and email == t["true_email"].lower()
                and t["email_state"] == "sendable"):
            correct_by_tier[row["account_tier"]] += 1
            counted.add(t["person_id"])
    cost_by_tier = Counter()
    cost_by_provider = Counter()
    cost_by_field = Counter()
    for e in report.ledger:
        if e["cost"]:
            cost_by_tier[report.rows[e["row"]]["account_tier"]] += e["cost"]
            cost_by_provider[e["provider"]] += e["cost"]
            cost_by_field[e["field"]] += e["cost"]
    total = report.total_cost
    return {
        "total_cost": total,
        "unique_correct_sendable": len(correct),
        "unique_correct_purchased": len(purchased_correct),
        "prefilled_correct_excluded": len(prefilled_correct),
        "unique_wrong_sendable": len(wrong - correct),
        "sendable_people_in_dataset": len(sendable_people),
        "coverage_of_sendable": round(len(correct) / len(sendable_people), 4)
        if sendable_people else None,
        "cost_per_correct_purchased": round(total / len(purchased_correct), 2)
        if purchased_correct else None,
        "wrong_sendable_rate": round(len(wrong - correct) / max(1, len(correct | wrong)), 4),
        "held_candidates": len(report.held),
        "held_by_reason": dict(Counter(h["reason"] for h in report.held)),
        "suppressed": len(report.suppressed),
        "wasted_spend_total": report.metrics["wasted_spend_total"],
        "waste_share": round(report.metrics["wasted_spend_total"] / total, 4) if total else None,
        "dedupe_cache_rows": report.metrics["dedupe_cache_rows"],
        "company_cache_hits": report.metrics["company_cache_hits"],
        "cost_by_tier": {k: round(v, 2) for k, v in sorted(cost_by_tier.items())},
        "correct_by_tier": dict(sorted(correct_by_tier.items())),
        "cost_per_correct_by_tier": {
            tier: round(cost_by_tier[tier] / correct_by_tier[tier], 2)
            for tier in sorted(correct_by_tier) if correct_by_tier[tier]},
        "cost_by_provider": {k: round(v, 2) for k, v in sorted(cost_by_provider.items())},
        "cost_by_field": {k: round(v, 2) for k, v in sorted(cost_by_field.items())},
        "ledger_total": report.metrics["ledger_total"],
    }


def marginal_order():
    """Order email providers by cost per expected correct hit, using the
    assumed profiles. Per-match providers pay only on a returned value, so
    their expected charge per contact is cost x coverage."""
    scored = []
    for name in EMAIL_PROVIDERS:
        p = SYNTHETIC_PROVIDERS[name]
        profile = PROVIDER_PROFILES[name]
        cov = profile["coverage"]["email"]
        expected_charge = p.cost * cov if p.billing_mode == "per_match" else p.cost
        expected_correct = cov * profile["accuracy"]
        scored.append((round(expected_charge / expected_correct, 3), name))
    return [name for _, name in sorted(scored)], dict(
        (name, score) for score, name in scored)


POLICIES = {
    "cheapest_first": {
        "email_order": ["provider_g", "provider_a", "provider_e", "provider_b",
                        "provider_f", "provider_d", "pattern_guess"],
        "providers": "gated", "stop_rules": False,
        "description": "Lowest sticker price first, no stop rules."},
    "cheapest_first_stop_rules": {
        "email_order": ["provider_g", "provider_a", "provider_e", "provider_b",
                        "provider_f", "provider_d", "pattern_guess"],
        "providers": "gated", "stop_rules": True,
        "description": "Cheapest-first order with the same stop rules as recommended. The like-for-like comparator."},
    "coverage_first_ungated": {
        "email_order": ["provider_d", "provider_f", "provider_b", "provider_e",
                        "provider_a", "provider_g", "pattern_guess"],
        "providers": "ungated", "stop_rules": False,
        "description": "Highest assumed coverage first, premium for every tier."},
    "marginal_value_order": {
        "email_order": None,  # filled from marginal_order()
        "providers": "gated", "stop_rules": False,
        "description": "Ordered by cost per expected correct hit, no stop rules."},
    "recommended": {
        "email_order": ["provider_c", "provider_e", "provider_a", "provider_f",
                        "provider_b", "pattern_guess"],
        "providers": "gated", "stop_rules": True,
        "description": "Per-match providers first, stop rules on, premium step dropped. Order chosen on calibration split, checked on holdout."},
    "recommended_plus_premium": {
        "email_order": ["provider_c", "provider_e", "provider_a", "provider_f",
                        "provider_b", "provider_d", "pattern_guess"],
        "providers": "gated", "stop_rules": True,
        "description": "Recommended plus premium provider_d for tier_1 only. Priced separately so its marginal cost is visible."},
    "recommended_no_stop_rules": {
        "email_order": ["provider_c", "provider_e", "provider_a", "provider_f",
                        "provider_b", "pattern_guess"],
        "providers": "gated", "stop_rules": False,
        "description": "Same order as recommended, stop rules off. Isolates stop-rule value."},
}


def compare_policies(clean, remapped, truth):
    order, scores = marginal_order()
    results = {}
    for name, spec in POLICIES.items():
        email_order = spec["email_order"] or order + ["pattern_guess"]
        providers = (ungated_providers() if spec["providers"] == "ungated"
                     else SYNTHETIC_PROVIDERS)
        report = run_policy(clean, remapped, email_order, providers=providers,
                            stop_rules=spec["stop_rules"], policy_name=name)
        ev = evaluate(report, truth)
        ev["email_order"] = email_order
        ev["description"] = spec["description"]
        results[name] = ev
    return results, scores


def coverage_vs_spend(clean, remapped, truth,
                      value_per_contact=ASSUMED_VALUE_PER_CONTACT):
    """Add email providers one at a time in recommended order. The stop
    point is the last step whose marginal cost per incremental correct
    contact stays at or below the assumed value of a contact."""
    order = POLICIES["recommended_plus_premium"]["email_order"]
    steps, prev_cost, prev_correct = [], 0.0, 0
    for k in range(1, len(order) + 1):
        report = run_policy(clean, remapped, order[:k], stop_rules=True,
                            policy_name=f"coverage_step_{k}")
        ev = evaluate(report, truth)
        incremental_cost = round(ev["total_cost"] - prev_cost, 2)
        incremental_correct = ev["unique_correct_purchased"] - prev_correct
        marginal = (round(incremental_cost / incremental_correct, 2)
                    if incremental_correct > 0 else None)
        steps.append({
            "step": k, "providers_included": order[:k],
            "added_provider": order[k - 1],
            "total_cost": ev["total_cost"],
            "unique_correct_purchased": ev["unique_correct_purchased"],
            "coverage_of_sendable": ev["coverage_of_sendable"],
            "incremental_cost": incremental_cost,
            "incremental_correct": incremental_correct,
            "marginal_cost_per_incremental_correct": marginal,
            "worth_buying_at_assumed_value": bool(
                marginal is not None and marginal <= value_per_contact),
        })
        prev_cost, prev_correct = ev["total_cost"], ev["unique_correct_purchased"]
    worth = [s for s in steps if s["worth_buying_at_assumed_value"]]
    stop_step = worth[-1]["step"] if worth else 0
    return {"assumed_value_per_contact": value_per_contact, "steps": steps,
            "stop_after_step": stop_step}


def fixed_budget_allocation(clean, remapped, truth, budget):
    """Same budget, three ways to spend it. Row order is the default most
    tables run. Tier priority and tier-then-seniority order are deliberate choices."""
    order = POLICIES["recommended"]["email_order"]
    seniority_rank = {"c_level": 0, "vp": 1, "director": 2, "manager": 3,
                      "individual_contributor": 4}
    tier_rank = {"tier_1": 0, "tier_2": 1, "tier_3": 2}
    allocations = {
        "row_order": list(range(len(clean))),
        "tier_priority": sorted(range(len(clean)),
                                key=lambda j: (tier_rank[clean[j]["account_tier"]], j)),
        "tier_seniority_order": sorted(
            range(len(clean)),
            key=lambda j: (tier_rank[clean[j]["account_tier"]],
                           seniority_rank.get(clean[j]["seniority"], 9), j)),
    }
    out = {}
    for name, permutation in allocations.items():
        reordered = [clean[j] for j in permutation]
        new_pos = {old: new for new, old in enumerate(permutation)}
        res = {(new_pos[i], f, p): v for (i, f, p), v in remapped.items()}
        report = run_policy(reordered, res, order, stop_rules=True,
                            global_budget=budget, policy_name=f"budget_{name}")
        ev = evaluate(report, truth)
        out[name] = {"total_cost": ev["total_cost"],
                     "unique_correct_purchased": ev["unique_correct_purchased"],
                     "cost_per_correct_purchased": ev["cost_per_correct_purchased"],
                     "coverage_of_sendable": ev["coverage_of_sendable"],
                     "correct_by_tier": ev["correct_by_tier"]}
    return {"budget": budget, "allocations": out}


def calibration_holdout(clean, remapped, truth):
    """Choose the email order on half the rows, score it on the other half.
    Tuning and scoring on the same rows would flatter the chosen order."""
    calib_idx = [j for j in range(len(clean)) if j % 2 == 0]
    hold_idx = [j for j in range(len(clean)) if j % 2 == 1]

    def subset(idxs):
        rows = [clean[j] for j in idxs]
        pos = {old: new for new, old in enumerate(idxs)}
        res = {(pos[i], f, p): v for (i, f, p), v in remapped.items() if i in pos}
        return rows, res

    candidates = {
        "cheapest_first": POLICIES["cheapest_first"]["email_order"],
        "recommended": POLICIES["recommended"]["email_order"],
        "marginal_value_order": marginal_order()[0] + ["pattern_guess"],
        "coverage_first_gated": ["provider_d", "provider_f", "provider_b",
                                 "provider_e", "provider_a", "provider_g",
                                 "pattern_guess"],
        "regional_first": ["provider_e", "provider_a", "provider_f",
                           "provider_b", "provider_d", "pattern_guess"],
        "premium_late": ["provider_a", "provider_b", "provider_e",
                         "provider_f", "provider_d", "pattern_guess"],
        "per_match_first": ["provider_c", "provider_e", "provider_a",
                            "provider_f", "provider_b", "pattern_guess"],
    }
    calib_rows, calib_res = subset(calib_idx)
    hold_rows, hold_res = subset(hold_idx)
    calib_scores = {}
    for name, order in candidates.items():
        ev = evaluate(run_policy(calib_rows, calib_res, order, stop_rules=True,
                                 policy_name=f"calib_{name}"), truth)
        calib_scores[name] = ev["cost_per_correct_purchased"]
    chosen = min(calib_scores, key=calib_scores.get)
    holdout = {}
    for name in (chosen, "cheapest_first", "recommended"):
        if name in holdout:
            continue
        ev = evaluate(run_policy(hold_rows, hold_res, candidates[name],
                                 stop_rules=True, policy_name=f"hold_{name}"), truth)
        holdout[name] = {"cost_per_correct_purchased": ev["cost_per_correct_purchased"],
                         "unique_correct_purchased": ev["unique_correct_purchased"],
                         "total_cost": ev["total_cost"]}
    return {"calibration_cost_per_correct": calib_scores, "chosen_on_calibration": chosen,
            "holdout": holdout,
            "calibration_rows": len(calib_rows), "holdout_rows": len(hold_rows)}


def provider_overlap(clean, remapped):
    """Pairwise email coverage overlap and hit rate given earlier misses.
    This is the evidence that later steps add less than independence implies."""
    hits = {p: set() for p in EMAIL_PROVIDERS}
    for (i, field, provider), result in remapped.items():
        if field == "email" and provider in hits and result.value:
            hits[provider].add(i)
    overlap = {}
    for a in EMAIL_PROVIDERS:
        for b in EMAIL_PROVIDERS:
            if a < b and hits[a]:
                overlap[f"{a} x {b}"] = round(len(hits[a] & hits[b]) / len(hits[a]), 3)
    order = POLICIES["recommended_plus_premium"]["email_order"][:-1]
    seen, conditional = set(), {}
    for provider in order:
        eligible = {j for j, row in enumerate(clean)
                    if not SYNTHETIC_PROVIDERS[provider].eligible_tiers
                    or row["account_tier"] in SYNTHETIC_PROVIDERS[provider].eligible_tiers}
        remaining = eligible - seen
        conditional[provider] = {
            "standalone_hit_rate": round(len(hits[provider] & eligible) / max(1, len(eligible)), 3),
            "hit_rate_given_earlier_misses": round(
                len(hits[provider] & remaining) / max(1, len(remaining)), 3),
            "incremental_rows_covered": len((hits[provider] & eligible) - seen),
            "eligible_rows": len(eligible),
        }
        seen |= hits[provider] & eligible
    return {"pairwise_overlap_share_of_first": overlap,
            "conditional_hit_rates_recommended_order": conditional}


def sensitivity(clean, remapped, truth):
    order = POLICIES["recommended"]["email_order"]
    out = {}
    for label, factor in (("prices_minus_25pct", 0.75), ("prices_plus_25pct", 1.25)):
        ev = evaluate(run_policy(clean, remapped, order,
                                 providers=scaled_price_providers(factor),
                                 stop_rules=True, policy_name=label), truth)
        out[label] = {"total_cost": ev["total_cost"],
                      "cost_per_correct_purchased": ev["cost_per_correct_purchased"],
                      "unique_correct_purchased": ev["unique_correct_purchased"]}
    return out


def seed_range(seeds=(1, 2, 3, 4, 5, 6, 7, 8), n_rows=1500):
    """Recommended policy across seeds, so one seed cannot carry the claim."""
    order = POLICIES["recommended"]["email_order"]
    cheap = POLICIES["cheapest_first_stop_rules"]["email_order"]
    values = []
    for seed in seeds:
        rows, results, truth, _ = generate_dataset(n_rows=n_rows, seed=seed)
        clean, _, remapped = prepare(rows, results)
        ev = evaluate(run_policy(clean, remapped, order, stop_rules=True,
                                 policy_name=f"seed_{seed}"), truth)
        ev_cheap = evaluate(run_policy(clean, remapped, cheap, stop_rules=True,
                                       policy_name=f"seed_cheap_{seed}"), truth)
        values.append({"seed": seed,
                       "cost_per_correct_purchased": ev["cost_per_correct_purchased"],
                       "cheapest_stop_rules_cost_per_correct":
                           ev_cheap["cost_per_correct_purchased"],
                       "recommended_wins": ev["cost_per_correct_purchased"]
                       < ev_cheap["cost_per_correct_purchased"],
                       "coverage_of_sendable": ev["coverage_of_sendable"],
                       "wrong_sendable_rate": ev["wrong_sendable_rate"]})
    costs = [v["cost_per_correct_purchased"] for v in values]
    return {"runs": values, "cost_per_correct_min": min(costs),
            "cost_per_correct_max": max(costs),
            "cost_per_correct_mean": round(sum(costs) / len(costs), 2),
            "recommended_wins_of_seeds": sum(1 for v in values if v["recommended_wins"]),
            "n_seeds": len(values)}

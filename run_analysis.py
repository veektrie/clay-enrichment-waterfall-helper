"""One-command reproducible analysis.

    python3 run_analysis.py

Regenerates data/synthetic_contacts.csv, results.json, REPORT.md and
coverage_spend.svg from a fixed seed. REPORT.md figures come from this
run. README.md figures are transcribed from results.json and checked
against it by tests. All data is synthetic and labelled as such.
"""
import csv
import json
from pathlib import Path

from economics import (ASSUMED_VALUE_PER_CONTACT, calibration_holdout,
                       compare_policies, coverage_vs_spend,
                       fixed_budget_allocation, prepare, provider_overlap,
                       seed_range, sensitivity)
from synthetic import generate_dataset

BASE = Path(__file__).parent
SEED = 42
N_ROWS = 3000


def pct(x):
    return f"{x * 100:.1f}%"


def svg_chart(steps):
    width, height, pad = 720, 420, 64
    xs = [s["total_cost"] for s in steps]
    ys = [s["unique_correct_purchased"] for s in steps]
    x_min, x_max = min(xs) * 0.95, max(xs) * 1.02
    y_min, y_max = 0, max(ys) * 1.12

    def px(x):
        return pad + (x - x_min) / (x_max - x_min) * (width - 2 * pad)

    def py(y):
        return height - pad - (y - y_min) / (y_max - y_min) * (height - 2 * pad)

    points = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in zip(xs, ys))
    circles = "\n".join(
        f'<circle cx="{px(s["total_cost"]):.1f}" cy="{py(s["unique_correct_purchased"]):.1f}" '
        f'r="5" fill="#0B0F12"/><text x="{px(s["total_cost"]) + 8:.1f}" '
        f'y="{py(s["unique_correct_purchased"]) - 8:.1f}" font-size="12" '
        f'font-family="sans-serif">{s["added_provider"]}</text>'
        for s in steps)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<rect width="{width}" height="{height}" fill="#FFFFFF"/>
<text x="{pad}" y="32" font-size="17" font-family="sans-serif" font-weight="bold">Coverage versus spend, synthetic data</text>
<text x="{pad}" y="52" font-size="12" font-family="sans-serif">Email providers added in recommended order. Other fields fixed. Synthetic units.</text>
<line x1="{pad}" y1="{height - pad}" x2="{width - pad}" y2="{height - pad}" stroke="#0B0F12"/>
<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{height - pad}" stroke="#0B0F12"/>
<polyline points="{points}" fill="none" stroke="#0B0F12" stroke-width="2.5"/>
{circles}
<text x="{pad}" y="{height - pad + 18}" font-size="11" font-family="sans-serif">{min(xs):,.0f}</text>
<text x="{width - pad - 44}" y="{height - pad + 18}" font-size="11" font-family="sans-serif">{max(xs):,.0f}</text>
<text x="{pad - 34}" y="{height - pad}" font-size="11" font-family="sans-serif">0</text>
<text x="{pad - 44}" y="{py(max(ys)):.1f}" font-size="11" font-family="sans-serif">{max(ys):,}</text>
<text x="{px(xs[4]) - 30:.1f}" y="{py(ys[4]) + 26:.1f}" font-size="12" font-family="sans-serif" font-weight="bold">stop here</text>
<text x="{width // 2 - 90}" y="{height - 18}" font-size="12" font-family="sans-serif">Total cost (synthetic units)</text>
<text x="14" y="{height // 2}" font-size="12" font-family="sans-serif" transform="rotate(-90 14 {height // 2})">Unique correct sendable contacts purchased</text>
</svg>
"""


def main():
    rows, results, truth, meta = generate_dataset(n_rows=N_ROWS, seed=SEED)
    clean, quarantined, remapped = prepare(rows, results)
    policies, marginal_scores = compare_policies(clean, remapped, truth)
    coverage = coverage_vs_spend(clean, remapped, truth)
    budget = fixed_budget_allocation(
        clean, remapped, truth, round(policies["recommended"]["total_cost"] * 0.4))
    holdout = calibration_holdout(clean, remapped, truth)
    overlap = provider_overlap(clean, remapped)
    sens = sensitivity(clean, remapped, truth)
    seeds = seed_range()

    rec = policies["recommended"]
    no_stop = policies["recommended_no_stop_rules"]
    premium = policies["recommended_plus_premium"]
    stop_saved = round(no_stop["total_cost"] - rec["total_cost"], 2)
    stop_lost = no_stop["unique_correct_purchased"] - rec["unique_correct_purchased"]
    derived = {
        "stop_rules_saved_units": stop_saved,
        "stop_rules_contacts_lost": stop_lost,
        "stop_rules_marginal_cost_per_contact_recovered": round(stop_saved / stop_lost, 2)
        if stop_lost else None,
        "premium_step_extra_cost": round(premium["total_cost"] - rec["total_cost"], 2),
        "premium_step_extra_correct": premium["unique_correct_purchased"]
        - rec["unique_correct_purchased"],
    }
    derived["premium_step_marginal_cost"] = round(
        derived["premium_step_extra_cost"] / derived["premium_step_extra_correct"], 2) \
        if derived["premium_step_extra_correct"] else None

    payload = {
        "synthetic": True,
        "seed": SEED,
        "dataset": {**meta, "clean_rows": len(clean),
                    "quarantined_rows": len(quarantined),
                    "quarantine_reasons": [q["reasons"] for q in quarantined[:5]]},
        "assumed_value_per_contact_units": ASSUMED_VALUE_PER_CONTACT,
        "marginal_value_scores": marginal_scores,
        "policies": policies,
        "coverage_vs_spend": coverage,
        "fixed_budget": budget,
        "calibration_holdout": holdout,
        "provider_overlap": overlap,
        "sensitivity": sens,
        "seed_range": seeds,
        "derived": derived,
    }

    data_dir = BASE / "data"
    data_dir.mkdir(exist_ok=True)
    fieldnames = [k for k in rows[0] if not k.startswith("_")]
    with open(data_dir / "synthetic_contacts.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows({k: r[k] for k in fieldnames} for r in rows)
    (BASE / "results.json").write_text(json.dumps(payload, indent=2) + "\n")
    (BASE / "coverage_spend.svg").write_text(svg_chart(coverage["steps"][:6]))
    (BASE / "REPORT.md").write_text(render_report(payload))
    print(f"Synthetic rows: {meta['n_rows']}  companies: {meta['n_companies']}  "
          f"providers: {meta['n_providers']}  outcome cells: {meta['provider_outcome_cells']}")
    print(f"Recommended: cost {rec['total_cost']} units, "
          f"{rec['unique_correct_purchased']} unique correct purchased, "
          f"{rec['cost_per_correct_purchased']} units per correct contact, "
          f"coverage {pct(rec['coverage_of_sendable'])}")
    print("Wrote data/synthetic_contacts.csv, results.json, REPORT.md, coverage_spend.svg")


def render_report(p):
    meta, policies = p["dataset"], p["policies"]
    rec, d = policies["recommended"], p["derived"]
    lines = []
    add = lines.append
    add("# Enrichment waterfall decision report (synthetic data)")
    add("")
    add("All rows, companies, providers, prices and outcomes in this report are "
        "synthetic and invented for this artefact. No real people, companies, "
        "vendors or client data. Domains use `.invalid`. The figures show how "
        "the decision method behaves under stated assumptions. They are not "
        "evidence about any real provider.")
    add("")
    add("## Decision memo")
    add("")
    add(f"Recommendation: run email enrichment as provider_c, provider_e, "
        f"provider_a, provider_f, provider_b, then pattern_guess held for review, with "
        f"stop rules on and the premium provider_d step dropped at an assumed "
        f"value of {p['assumed_value_per_contact_units']:g} units per correct "
        f"sendable contact.")
    add("")
    add(f"On {meta['n_rows']:,} synthetic rows ({meta['unique_persons']:,} unique "
        f"people, {meta['duplicate_rows']} duplicate imports, "
        f"{meta['quarantined_rows']} quarantined weak-identity rows), the "
        f"recommended policy costs {rec['total_cost']:,.1f} units and buys "
        f"{rec['unique_correct_purchased']:,} unique, correct, sendable "
        f"contacts at {rec['cost_per_correct_purchased']} units each, covering "
        f"{pct(rec['coverage_of_sendable'])} of sendable people in the dataset. "
        f"{rec['unique_wrong_sendable']} written addresses are wrong or not "
        f"sendable in truth ({pct(rec['wrong_sendable_rate'])} of written "
        f"unique contacts), which is the deliverability risk that remains "
        f"after verification, stated plainly instead of hidden.")
    add("")
    add(f"Tradeoff: cheapest-first buys "
        f"{policies['cheapest_first']['unique_correct_purchased']:,} correct "
        f"contacts at {policies['cheapest_first']['cost_per_correct_purchased']} "
        f"units each with {policies['cheapest_first']['unique_wrong_sendable']} "
        f"wrong. Coverage-first with premium for every tier buys "
        f"{policies['coverage_first_ungated']['unique_correct_purchased']:,} at "
        f"{policies['coverage_first_ungated']['cost_per_correct_purchased']} "
        f"units each. More coverage is available. It is just expensive, and "
        f"the price per extra contact is the decision.")
    add("")
    add(f"Stop rules save {d['stop_rules_saved_units']:,.1f} units and give up "
        f"{d['stop_rules_contacts_lost']} correct contacts. Recovering those "
        f"contacts would cost "
        f"{d['stop_rules_marginal_cost_per_contact_recovered']} units each, "
        f"above the assumed {p['assumed_value_per_contact_units']:g}-unit "
        f"value, so the stop rules stay. The premium step adds "
        f"{d['premium_step_extra_correct']} contacts for "
        f"{d['premium_step_extra_cost']:,.1f} units, "
        f"{d['premium_step_marginal_cost']} units per contact. Keep it only "
        f"for accounts where a correct contact is worth more than that.")
    add("")
    add("What would change my mind: a measured value per correct contact above "
        f"{d['premium_step_marginal_cost']} units, provider prices moving "
        "enough to reorder the marginal table, or live pilot data showing "
        "catch-all share or false-verified rates far from these assumptions.")
    add("")
    add("## Dataset")
    add("")
    add(f"- Rows: {meta['n_rows']:,}. Companies: {meta['n_companies']:,}. "
        f"Providers: {meta['n_providers']} (7 paid, plus pattern_guess). "
        f"Pre-generated provider outcome cells: "
        f"{meta['provider_outcome_cells']:,} across 5 fields.")
    add(f"- Unique people: {meta['unique_persons']:,}. Duplicate imports: "
        f"{meta['duplicate_rows']}. Weak-identity rows quarantined: "
        f"{meta['quarantined_rows']}. Catch-all companies: "
        f"{meta['catch_all_companies']} of {meta['n_companies']:,}.")
    add("- Provider misses are correlated through shared contact difficulty "
        "and shared source groups. Catch-all is a domain property. Reported "
        "verification can be wrong in both directions. Truth labels are "
        "visible only to the evaluator, never to the engine.")
    add("- Input rows are committed at `data/synthetic_contacts.csv`. Provider "
        "outcomes are regenerated deterministically from the seed in code, so "
        "every policy faces the same world.")
    add("")
    add("## Policy comparison, same world, same rows")
    add("")
    add("| Policy | Total cost | Correct purchased | Cost per correct | Coverage | Wrong sendable | Waste share |")
    add("|---|---:|---:|---:|---:|---:|---:|")
    for name, ev in policies.items():
        add(f"| {name} | {ev['total_cost']:,.1f} | {ev['unique_correct_purchased']:,} | "
            f"{ev['cost_per_correct_purchased']} | {pct(ev['coverage_of_sendable'])} | "
            f"{ev['unique_wrong_sendable']} | {pct(ev['waste_share'])} |")
    add("")
    add("Cost per correct counts unique people, excludes prefilled contacts "
        "that were not bought in the run, and divides total table spend, not "
        "email spend alone. Waste is charged spend on empty, held and "
        "suppressed results.")
    add("")
    add("Cost per correct by tier, recommended policy: " + ", ".join(
        f"{tier} {value} units" for tier, value in
        rec["cost_per_correct_by_tier"].items()) + ". Tier 1 costs more per "
        "contact because premium eligibility and enterprise coverage differ. "
        "Tier 1 pays premium-eligible provider_f rates and a different "
        "segment mix. That is an allocation fact, not a reason to starve tier 1.")
    add("")
    add("## Coverage versus spend")
    add("")
    add("![Coverage versus spend](coverage_spend.svg)")
    add("")
    add("Other fields are held fixed while email providers are added, so step 1 "
        "includes domain, title, LinkedIn and employee-band spend. Later steps "
        "isolate the email decision.")
    add("")
    add("| Step | Added | Total cost | Correct purchased | Incremental cost | Incremental correct | Marginal cost per contact |")
    add("|---:|---|---:|---:|---:|---:|---:|")
    for s in p["coverage_vs_spend"]["steps"]:
        marginal = s["marginal_cost_per_incremental_correct"]
        add(f"| {s['step']} | {s['added_provider']} | {s['total_cost']:,.1f} | "
            f"{s['unique_correct_purchased']:,} | {s['incremental_cost']:,.1f} | "
            f"{s['incremental_correct']} | {marginal if marginal is not None else 'n/a'} |")
    add("")
    add(f"Stop after step {p['coverage_vs_spend']['stop_after_step']} at the "
        f"assumed value. pattern_guess adds no sendable contacts because its "
        "output is always held. A free guess that cannot be sent is not coverage.")
    add("")
    add("## Fixed budget allocation")
    add("")
    fb = p["fixed_budget"]
    add(f"Budget capped at {fb['budget']:,} units, about 40 percent of the "
        "recommended run. Same budget, three spending orders:")
    add("")
    add("| Allocation | Correct purchased | Cost per correct | Tier 1 correct | Tier 3 correct |")
    add("|---|---:|---:|---:|---:|")
    for name, ev in fb["allocations"].items():
        add(f"| {name} | {ev['unique_correct_purchased']} | "
            f"{ev['cost_per_correct_purchased']} | "
            f"{ev['correct_by_tier'].get('tier_1', 0)} | "
            f"{ev['correct_by_tier'].get('tier_3', 0)} |")
    add("")
    add("Differences are small on one seed, so treat this as a mechanism "
        "check, not a finding. Tier priority alone buys slightly fewer "
        "contacts overall because tier 1 contacts cost more to enrich. "
        "Tier-then-seniority order buys the most contacts and keeps the "
        "tier 1 mix. If a tier 1 contact is worth several tier 3 contacts, "
        "tier priority can still be right. The table makes that exchange "
        "rate explicit instead of assumed.")
    add("")
    add("## Calibration and holdout")
    add("")
    ho = p["calibration_holdout"]
    add(f"Order selected on {ho['calibration_rows']:,} calibration rows, scored "
        f"on {ho['holdout_rows']:,} holdout rows. Chosen on calibration: "
        f"{ho['chosen_on_calibration']}. Holdout cost per correct: " + ", ".join(
            f"{name} {ev['cost_per_correct_purchased']}"
            for name, ev in ho["holdout"].items()) + ".")
    add("")
    add("## Provider overlap")
    add("")
    add("| Provider | Standalone email hit rate | Hit rate given earlier misses | Incremental rows covered |")
    add("|---|---:|---:|---:|")
    for name, ev in p["provider_overlap"]["conditional_hit_rates_recommended_order"].items():
        add(f"| {name} | {pct(ev['standalone_hit_rate'])} | "
            f"{pct(ev['hit_rate_given_earlier_misses'])} | "
            f"{ev['incremental_rows_covered']:,} |")
    add("")
    add("These are raw pre-generated hit rates among tier-eligible rows, "
        "before holds and stop rules, so incremental rows covered differs "
        "from incremental correct contacts in the coverage table. Hit rate "
        "given earlier misses is far below standalone hit rate. That gap is "
        "correlated coverage, modelled here through shared difficulty and "
        "source groups: providers miss many of the same hard contacts. Any "
        "waterfall plan built on independence overstates what later steps buy.")
    add("")
    add("## Sensitivity and seed range")
    add("")
    sens = p["sensitivity"]
    add(f"All provider prices down 25 percent: cost per correct "
        f"{sens['prices_minus_25pct']['cost_per_correct_purchased']} units. "
        f"Up 25 percent: {sens['prices_plus_25pct']['cost_per_correct_purchased']} "
        "units. Contacts bought do not change because order and stop rules do "
        "not change. Price moves change the bill first and the decision only "
        "when relative prices move.")
    sr = p["seed_range"]
    add(f"Across {len(sr['runs'])} seeds at 1,500 rows, recommended cost per "
        f"correct ranges from {sr['cost_per_correct_min']} to "
        f"{sr['cost_per_correct_max']} units, mean "
        f"{sr['cost_per_correct_mean']}, and beats cheapest-first with the "
        f"same stop rules in {sr['recommended_wins_of_seeds']} of "
        f"{sr['n_seeds']} seeds. One seed does not carry the claim.")
    add("")
    add("## Where the spend goes")
    add("")
    add("Spend by field, recommended policy: " + ", ".join(
        f"{k} {v:,.1f}" for k, v in rec["cost_by_field"].items()) +
        " units. Email order is the decision priced here because email "
        "decides sequencer readiness, but most spend sits in the other "
        "fields. The same marginal method should be run on title and "
        "LinkedIn order next, and premium provider_d still serves those "
        "fields for tier 1 even though its email step is dropped.")
    add("")
    add("## Audit")
    add("")
    add(f"- Ledger total equals reported total: {rec['ledger_total']:,.1f} units. "
        "Every provider call is one ledger event with row, field, provider, "
        "cost, outcome and policy.")
    add(f"- Dedupe cache served {rec['dedupe_cache_rows']} duplicate rows at "
        f"cost 0. Company cache served {rec['company_cache_hits']:,} domain "
        "and employee-band fields at cost 0.")
    add(f"- Held queue: {rec['held_candidates']:,} candidates. Reasons: " +
        ", ".join(f"{k} {v:,}" for k, v in
                  sorted(rec["held_by_reason"].items(), key=lambda kv: -kv[1])) + ".")
    add(f"- Suppressed values: {rec['suppressed']}. A suppressed address cannot "
        "re-enter through a later provider. Conflicts are held for review.")
    add("")
    add("## Limits, and what a live pilot must measure")
    add("")
    add("- Provider coverage, accuracy, false-verified rates and prices are "
        "assumptions chosen to expose tradeoffs. They rank no real vendor.")
    add("- A live pilot should measure, per provider, field and segment: hit "
        "rate given earlier misses, false-verified rate from bounce data, "
        "catch-all share by domain, cost per correct contact by tier, and "
        "review-queue clearance time and cost.")
    add("- Catch-all and role-based holds need a downstream path: secondary "
        "verification, LinkedIn-first sequencing, or a deliberate accept with "
        "volume caps. Holding forever is a queue, not a strategy.")
    add("- Production needs real provider clients with authentication, "
        "pagination, backoff with jitter, circuit breakers, a persistent "
        "dedupe and suppression store with a freshness window, and weekly "
        "reporting of cost per correct contact by tier.")
    add("")
    add("Reproduce with `python3 run_analysis.py`. Figures in this report and "
        "in README.md are generated from that run and checked by tests.")
    add("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()

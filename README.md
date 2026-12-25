# Clay enrichment waterfall helper

Enrichment spend leaks quietly: duplicate imports bought twice, catch-all addresses written as verified, role-based mailboxes sent to a sequencer, premium providers running on accounts that were never worth the credits, and nobody able to say what one usable contact cost. This repo models the controls that fix each leak, then prices the buying decisions on synthetic data at scale.

**Headline result, synthetic data:** on 3,000 synthetic rows, the recommended waterfall buys 1,465 unique, correct, sendable contacts at 11.45 synthetic units each, covering 78.2% of the 1,985 sendable people in the dataset. Against cheapest-first with the same stop rules, it buys more contacts (1,465 against 1,455) for less money (16,772.0 against 17,844.0 units) with fewer wrong addresses (46 against 75). Coverage-first with premium for every tier reaches 86.9% coverage, but its extra contacts cost 108.03 units each against the recommended policy. More coverage is available. The price per extra contact is the decision, and this repo makes that price explicit.

![Coverage versus spend](coverage_spend.svg)

Full decision memo, policy tables and audit: [REPORT.md](REPORT.md). Machine-readable figures: [results.json](results.json). Input rows: [data/synthetic_contacts.csv](data/synthetic_contacts.csv).

## Synthetic data disclosure

Everything is invented and labelled synthetic. No real people, companies, vendors, prices or client data. Domains use `.invalid`, providers are generic (`provider_a` to `provider_g`, plus `pattern_guess`), and costs are synthetic units. Provider coverage, accuracy and false-verified rates are stated assumptions chosen to expose tradeoffs. The results demonstrate the decision method under those assumptions. They rank no real vendor and claim no client outcome.

Dataset: 3,000 rows, 750 companies, 2,769 unique people, 214 duplicate imports, 17 weak-identity rows quarantined, 8 providers, 5 fields, 109,011 pre-generated provider outcome cells. Outcomes are generated before any policy runs, so every policy faces the same world.

## The decision

Recommended email order: `provider_c`, `provider_e`, `provider_a`, `provider_f`, `provider_b`, then `pattern_guess` held for review. Per-match providers run first because empty results are free under that billing mode. Stop rules on. Premium `provider_d` step dropped at an assumed value of 20 units per correct sendable contact.

| Policy | Total cost | Correct purchased | Cost per correct | Coverage | Wrong sendable |
|---|---:|---:|---:|---:|---:|
| cheapest_first | 20,847.0 | 1,499 | 13.91 | 80.0% | 141 |
| cheapest_first_stop_rules | 17,844.0 | 1,455 | 12.26 | 77.7% | 75 |
| coverage_first_ungated | 35,354.0 | 1,637 | 21.6 | 86.9% | 112 |
| marginal_value_order | 20,783.5 | 1,517 | 13.7 | 80.9% | 132 |
| recommended | 16,772.0 | 1,465 | 11.45 | 78.2% | 46 |
| recommended_plus_premium | 17,228.0 | 1,470 | 11.72 | 78.5% | 46 |
| recommended_no_stop_rules | 19,336.5 | 1,509 | 12.81 | 80.5% | 97 |

Cost per correct divides total table spend by unique, correct, sendable contacts purchased in the run. Prefilled contacts are excluded from the denominator. Duplicate imports of one person count once. That denominator choice is deliberate: cost per enriched record flatters, because a row with only an employee band is not a contact anyone can email.

Three findings drive the recommendation:

1. **Stop rules pay.** Skipping email spend when no company domain resolves, and stopping for every later contact once a domain is known catch-all, saves 2,564.5 units and gives up 44 correct contacts. Recovering them would cost 58.28 units each, above the assumed 20-unit value. Wrong sendable addresses also fall from 97 to 46. Waste, charged spend on empty, held and suppressed results, is still 46.2% of the recommended bill, stated rather than hidden.
2. **The premium step does not pay at this value.** `provider_d` for tier 1 adds 5 contacts for 456.0 units, 91.2 units per contact. Keep it only for accounts where a correct contact is worth more than that. The order was selected on a 1,492-row calibration split and checked on 1,491 holdout rows, where recommended cost 12.78 units per correct against 13.45 for cheapest-first, both with stop rules on.
3. **Later providers add less than their brochure coverage.** In raw pre-generated outcomes among tier-eligible rows, `provider_b` hits 57.5% standalone but only 24.0% of rows earlier providers missed. Provider misses are correlated through shared contact difficulty and shared source groups in the generator. A waterfall planned on independence overstates what later steps buy.

Fixed-budget check: capped at 6,709 units, about 40% of the recommended run, spending in tier-then-seniority order buys 506 correct contacts, against 500 in row order and 490 in tier-priority order. Differences are small on one seed, so this is a mechanism check, not a finding. Tier 1 contacts cost more to enrich (13.13 units per correct, against 11.83 for tier 2 and 9.63 for tier 3). If a tier 1 contact is worth several tier 3 contacts, tier priority can still be right. The repo states the exchange rate instead of assuming it.

Sensitivity: all provider prices down 25% gives 8.59 units per correct, up 25% gives 14.31, with the same contacts bought, because relative prices and stop rules do not move. Across 8 seeds at 1,500 rows, recommended cost per correct ranges from 11.29 to 12.55 units, mean 11.87, and beats cheapest-first with the same stop rules in 8 of 8 seeds. One seed does not carry the claim. Email is also not most of the bill: spend by field is email 5,913.5 units of 16,772.0, with LinkedIn 4,370.0, title 4,004.5, employee band 1,286.0 and domain 1,198.0. The same marginal method should run on title and LinkedIn order next.

## How it works

Five fields enrich in dependency order: `company_domain` first so email can be checked against it, then `email`, `title`, `linkedin_url`, `employee_band`. Provider configuration is data, not hardcoded branches: cost, reliability prior, rate limit per window, billing mode (per call or per match, which can reverse the best order), tier eligibility and source group.

Every returned value is confidence-scored before anything is written:

```text
confidence = 0.45 x provider reliability + 0.55 x verification score, minus penalties
```

Verification states score verified 1.00, catch_all 0.55, unknown 0.45, risky 0.30, unverified 0.20, invalid 0.00. Email penalties: role-based mailbox minus 0.35, disposable domain minus 0.50, domain mismatch against the resolved company domain minus 0.25, malformed address scores zero. Write thresholds are per field. Below threshold, the value is held in a review queue with its reason, never written.

Controls, each with a test:

- **Suppression cannot re-enter.** An address one provider calls invalid stays suppressed even when a later provider calls the same address verified. The conflict is held for review, fail closed. A 9-row worked fixture (`dummy_rows.csv`) shows this case line by line.
- **Two-level dedupe.** Duplicate people serve from a person cache. Company domain and employee band serve from a company cache, bought once per company: 214 duplicate rows and 3,685 company-cache fields at cost 0 in the recommended run. Blank identities never match each other, name and company must also agree on region and seniority before a cached email is served, and weak rows are quarantined by validation before they can burn spend. Production should key dedupe on a stable person ID or LinkedIn URL where available. The name-based key is a floor, not proof of identity.
- **Catch-all and role-based holds.** Verified and useful are different tests. Catch-all mailboxes are unproven, role-based mailboxes go nowhere, and neither is sequencer-ready.
- **Tier-gated premium spend.** Eligibility lives in provider config. Ineligible tiers never reach premium providers, checked in the ledger.
- **Rate-limit windows with a simulated clock.** Capacity returns in the next window and deferred lookups retry, instead of a limit silently lasting the whole run.
- **Transient errors retry once at cost 0, then fall back.** A timeout is not an empty result, and errors are not charged.
- **Budget guards.** Per-row and global caps. No row or run exceeds its cap in tests.
- **Append-only ledger and provenance.** One event per provider call with row, field, provider, cost, outcome and policy. Every money metric reconciles to the ledger, and every written field traces to a provider, a cache or a pre-existing value. Prefilled values are never overwritten.
- **Truth stays out of the engine.** The generator keeps true deliverability, right-person labels and reported verification separate, including false verified and false invalid outcomes. Only the evaluator sees truth, so wrong-but-sendable rate is measured, not assumed away: 46 written addresses, 2.9% of written unique contacts, under the recommended policy.

## How this maps to a Clay table

This is Clay-style logic modelled in Python, not a Clay API client. In a Clay table each provider step is an enrichment column with a run condition: run only when the target field is still empty, the account tier is eligible, and no stop rule has fired. Confidence, verification state and hold reason are formula columns beside each step. The write-back column takes the first value that clears its threshold, and only rows marked sendable export to Smartlead or Instantly. Held rows route to a review view with the reason attached. The ledger here is the audit export a Clay table needs before finance will trust the credit bill: one row per provider call, with cost and outcome.

## Repository map

| File | Role |
|---|---|
| `waterfall.py` | Engine: provider config, confidence, holds, suppression, dedupe, rate windows, budget guards, ledger, provenance |
| `synthetic.py` | Deterministic generator: correlated coverage, catch-all per domain, segment effects, truth labels |
| `validation.py` | Input validation and quarantine with reasons |
| `economics.py` | Evaluator and commercial layer: policies, coverage versus spend, stop rules, budget allocation, calibration and holdout, overlap, sensitivity |
| `run_analysis.py` | One command regenerates the CSV, `results.json`, `REPORT.md` and the chart |
| `REPORT.md` | Generated decision report with audit and pilot measurement plan |
| `dummy_rows.csv`, `dummy_provider_results.json`, `run-log.txt` | 9-row worked fixture, one control per row, readable end to end |
| `test_waterfall.py`, `test_synthetic_economics.py` | 46 tests: unit and scale invariants |

## Run it

```bash
python3 waterfall.py             # 9-row worked fixture, log and metrics
python3 run_analysis.py          # 3,000-row synthetic analysis, regenerates REPORT.md
python3 -m unittest discover -v  # 46 tests
```

Python 3 standard library only. No API calls, no keys, no network.

## What this demonstrates, and what it does not

It demonstrates waterfall design judgement with commercial pricing attached: provider order as a cost decision, stop rules measured in units saved and contacts lost, premium spend gated by account value and dropped when its marginal cost exceeds that value, deliverability holds that protect the sequencer, dedupe before purchase, and an audit trail that makes enrichment spend defensible to finance.

It does not demonstrate results with any real provider or client. The synthetic assumptions are the argument's premises, stated so a reviewer can challenge them. A live pilot would measure, per provider, field and segment: hit rate given earlier misses, false-verified rate from bounce data, catch-all share by domain, cost per correct contact by tier, and review-queue clearance cost. Production would also need real provider clients with authentication, pagination, backoff with jitter, circuit breakers, a persistent dedupe and suppression store with a freshness window, and a downstream path for catch-all holds, because holding forever is a queue, not a strategy.

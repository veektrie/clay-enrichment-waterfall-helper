# Enrichment waterfall decision report (synthetic data)

All rows, companies, providers, prices and outcomes in this report are synthetic and invented for this artefact. No real people, companies, vendors or client data. Domains use `.invalid`. The figures show how the decision method behaves under stated assumptions. They are not evidence about any real provider.

## Decision memo

Recommendation: run email enrichment as provider_c, provider_e, provider_a, provider_f, provider_b, then pattern_guess held for review, with stop rules on and the premium provider_d step dropped at an assumed value of 20 units per correct sendable contact.

On 3,000 synthetic rows (2,769 unique people, 214 duplicate imports, 17 quarantined weak-identity rows), the recommended policy costs 16,772.0 units and buys 1,465 unique, correct, sendable contacts at 11.45 units each, covering 78.2% of sendable people in the dataset. 46 written addresses are wrong or not sendable in truth (2.9% of written unique contacts), which is the deliverability risk that remains after verification, stated plainly instead of hidden.

Tradeoff: cheapest-first buys 1,499 correct contacts at 13.91 units each with 141 wrong. Coverage-first with premium for every tier buys 1,637 at 21.6 units each. More coverage is available. It is just expensive, and the price per extra contact is the decision.

Stop rules save 2,564.5 units and give up 44 correct contacts. Recovering those contacts would cost 58.28 units each, above the assumed 20-unit value, so the stop rules stay. The premium step adds 5 contacts for 456.0 units, 91.2 units per contact. Keep it only for accounts where a correct contact is worth more than that.

What would change my mind: a measured value per correct contact above 91.2 units, provider prices moving enough to reorder the marginal table, or live pilot data showing catch-all share or false-verified rates far from these assumptions.

## Dataset

- Rows: 3,000. Companies: 750. Providers: 8 (7 paid, plus pattern_guess). Pre-generated provider outcome cells: 109,011 across 5 fields.
- Unique people: 2,769. Duplicate imports: 214. Weak-identity rows quarantined: 17. Catch-all companies: 134 of 750.
- Provider misses are correlated through shared contact difficulty and shared source groups. Catch-all is a domain property. Reported verification can be wrong in both directions. Truth labels are visible only to the evaluator, never to the engine.
- Input rows are committed at `data/synthetic_contacts.csv`. Provider outcomes are regenerated deterministically from the seed in code, so every policy faces the same world.

## Policy comparison, same world, same rows

| Policy | Total cost | Correct purchased | Cost per correct | Coverage | Wrong sendable | Waste share |
|---|---:|---:|---:|---:|---:|---:|
| cheapest_first | 20,847.0 | 1,499 | 13.91 | 80.0% | 141 | 57.9% |
| cheapest_first_stop_rules | 17,844.0 | 1,455 | 12.26 | 77.7% | 75 | 51.7% |
| coverage_first_ungated | 35,354.0 | 1,637 | 21.6 | 86.9% | 112 | 58.7% |
| marginal_value_order | 20,783.5 | 1,517 | 13.7 | 80.9% | 132 | 56.9% |
| recommended | 16,772.0 | 1,465 | 11.45 | 78.2% | 46 | 46.2% |
| recommended_plus_premium | 17,228.0 | 1,470 | 11.72 | 78.5% | 46 | 47.5% |
| recommended_no_stop_rules | 19,336.5 | 1,509 | 12.81 | 80.5% | 97 | 52.6% |

Cost per correct counts unique people, excludes prefilled contacts that were not bought in the run, and divides total table spend, not email spend alone. Waste is charged spend on empty, held and suppressed results.

Cost per correct by tier, recommended policy: tier_1 13.13 units, tier_2 11.83 units, tier_3 9.63 units. Tier 1 costs more per contact because premium eligibility and enterprise coverage differ. Tier 1 pays premium-eligible provider_f rates and a different segment mix. That is an allocation fact, not a reason to starve tier 1.

## Coverage versus spend

![Coverage versus spend](coverage_spend.svg)

Other fields are held fixed while email providers are added, so step 1 includes domain, title, LinkedIn and employee-band spend. Later steps isolate the email decision.

| Step | Added | Total cost | Correct purchased | Incremental cost | Incremental correct | Marginal cost per contact |
|---:|---|---:|---:|---:|---:|---:|
| 1 | provider_c | 11,348.5 | 301 | 11,348.5 | 301 | 37.7 |
| 2 | provider_e | 12,693.0 | 931 | 1,344.5 | 630 | 2.13 |
| 3 | provider_a | 13,880.5 | 1,198 | 1,187.5 | 267 | 4.45 |
| 4 | provider_f | 15,320.5 | 1,349 | 1,440.0 | 151 | 9.54 |
| 5 | provider_b | 16,772.0 | 1,465 | 1,451.5 | 116 | 12.51 |
| 6 | provider_d | 17,228.0 | 1,470 | 456.0 | 5 | 91.2 |
| 7 | pattern_guess | 17,228.0 | 1,470 | 0.0 | 0 | n/a |

Stop after step 5 at the assumed value. pattern_guess adds no sendable contacts because its output is always held. A free guess that cannot be sent is not coverage.

## Fixed budget allocation

Budget capped at 6,709 units, about 40 percent of the recommended run. Same budget, three spending orders:

| Allocation | Correct purchased | Cost per correct | Tier 1 correct | Tier 3 correct |
|---|---:|---:|---:|---:|
| row_order | 500 | 13.42 | 120 | 161 |
| tier_priority | 490 | 13.69 | 369 | 0 |
| tier_seniority_order | 506 | 13.26 | 369 | 0 |

Differences are small on one seed, so treat this as a mechanism check, not a finding. Tier priority alone buys slightly fewer contacts overall because tier 1 contacts cost more to enrich. Tier-then-seniority order buys the most contacts and keeps the tier 1 mix. If a tier 1 contact is worth several tier 3 contacts, tier priority can still be right. The table makes that exchange rate explicit instead of assumed.

## Calibration and holdout

Order selected on 1,492 calibration rows, scored on 1,491 holdout rows. Chosen on calibration: recommended. Holdout cost per correct: recommended 12.78, cheapest_first 13.45.

## Provider overlap

| Provider | Standalone email hit rate | Hit rate given earlier misses | Incremental rows covered |
|---|---:|---:|---:|
| provider_c | 19.6% | 19.6% | 585 |
| provider_e | 46.9% | 44.8% | 1,074 |
| provider_a | 49.3% | 32.0% | 424 |
| provider_f | 64.0% | 44.5% | 251 |
| provider_b | 57.5% | 24.0% | 156 |
| provider_d | 69.2% | 12.3% | 10 |

These are raw pre-generated hit rates among tier-eligible rows, before holds and stop rules, so incremental rows covered differs from incremental correct contacts in the coverage table. Hit rate given earlier misses is far below standalone hit rate. That gap is correlated coverage, modelled here through shared difficulty and source groups: providers miss many of the same hard contacts. Any waterfall plan built on independence overstates what later steps buy.

## Sensitivity and seed range

All provider prices down 25 percent: cost per correct 8.59 units. Up 25 percent: 14.31 units. Contacts bought do not change because order and stop rules do not change. Price moves change the bill first and the decision only when relative prices move.
Across 8 seeds at 1,500 rows, recommended cost per correct ranges from 11.29 to 12.55 units, mean 11.87, and beats cheapest-first with the same stop rules in 8 of 8 seeds. One seed does not carry the claim.

## Where the spend goes

Spend by field, recommended policy: company_domain 1,198.0, email 5,913.5, employee_band 1,286.0, linkedin_url 4,370.0, title 4,004.5 units. Email order is the decision priced here because email decides sequencer readiness, but most spend sits in the other fields. The same marginal method should be run on title and LinkedIn order next, and premium provider_d still serves those fields for tier 1 even though its email step is dropped.

## Audit

- Ledger total equals reported total: 16,772.0 units. Every provider call is one ledger event with row, field, provider, cost, outcome and policy.
- Dedupe cache served 214 duplicate rows at cost 0. Company cache served 3,685 domain and employee-band fields at cost 0.
- Held queue: 1,541 candidates. Reasons: below threshold 0.70 573, hold_unverified 433, role_based_hold 280, catch_all_review 123, below threshold 0.65 87, suppression_conflict 45.
- Suppressed values: 169. A suppressed address cannot re-enter through a later provider. Conflicts are held for review.

## Limits, and what a live pilot must measure

- Provider coverage, accuracy, false-verified rates and prices are assumptions chosen to expose tradeoffs. They rank no real vendor.
- A live pilot should measure, per provider, field and segment: hit rate given earlier misses, false-verified rate from bounce data, catch-all share by domain, cost per correct contact by tier, and review-queue clearance time and cost.
- Catch-all and role-based holds need a downstream path: secondary verification, LinkedIn-first sequencing, or a deliberate accept with volume caps. Holding forever is a queue, not a strategy.
- Production needs real provider clients with authentication, pagination, backoff with jitter, circuit breakers, a persistent dedupe and suppression store with a freshness window, and weekly reporting of cost per correct contact by tier.

Reproduce with `python3 run_analysis.py`. Figures in this report and in README.md are generated from that run and checked by tests.

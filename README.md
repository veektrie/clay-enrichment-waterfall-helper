# Clay enrichment waterfall helper

A dummy enrichment waterfall in Python, showing the decision logic I run inside Clay-style tables. Dummy rows, dummy providers and dummy costs only: no API calls, no real people or companies, no client table. Every domain uses `.invalid`.

## The problem

Enrichment spend leaks in more places than the provider bill. You pay twice for the same person imported twice. A catch-all address gets written as verified and bounces in the sequencer. A role-based mailbox (sales@, info@) passes verification and still goes nowhere. A premium provider runs on tier 3 accounts that were never worth the credits. A provider times out, the row is marked empty, and a good account is dropped. And when finance asks what a usable record cost, nobody can answer per record, only per invoice.

This artefact models the controls that fix each leak, in one auditable run.

## How it works

Five fields enrich in dependency order: company_domain first (so email can be checked against it), then email, title, linkedin_url, employee_band. Each field has an ordered provider list. Providers carry a dummy cost, a reliability prior, and a rate limit per window. Every returned value is confidence-scored before anything is written:

```text
confidence = 0.45 x provider reliability + 0.55 x verification score, minus penalties
```

Verification states score verified 1.00, catch_all 0.55, unknown 0.45, risky 0.30, unverified 0.20, invalid 0.00. Email penalties: role-based mailbox minus 0.35, disposable domain minus 0.50, domain mismatch against the resolved company domain minus 0.25, malformed address scores zero. Write thresholds are per field: email 0.80, domain, title and LinkedIn 0.70, employee band 0.65. Below threshold, the value is held in a review queue with its reason, never written.

## Rules

| # | Rule | Why |
|---|------|-----|
| 1 | Resolve company domain before email | An email on the wrong domain is a wrong person, however verified |
| 2 | Cheapest reliable provider first, per field | Order is a cost decision, set per field, not a habit |
| 3 | Already-filled fields skip at cost 0 | Never pay twice for the same field |
| 4 | Duplicate people serve from a dedupe cache | Same name and company imported twice is one purchase, not two |
| 5 | Catch-all is held for review, never sequencer-ready | The domain accepts any address, so the mailbox is unproven |
| 6 | Invalid and disposable results are suppressed | They must not re-enter through a later provider or a re-import |
| 7 | Role-based mailboxes are held even when verified | Verified and useful are different tests |
| 8 | Premium fallback (provider_d) is gated to tier_1 accounts | Spend follows account value, not row order |
| 9 | Transient errors retry once at cost 0, then fall back | A timeout is not an empty result, and errors are not charged |
| 10 | Rate-limited providers defer to the next provider | The window limit is modelled, so fallback order is tested before it bites |
| 11 | A per-row budget guard caps spend | One bad row cannot eat the table budget |
| 12 | Every fill records provenance | Provider, verification, confidence and cost, per field, per row |
| 13 | Exhausted waterfall leaves the field empty | Fail closed beats a guessed record |

Waterfall in this artefact (dummy cost units): company_domain runs provider_b (2), provider_c (1). Email runs provider_a (1), provider_b (2), provider_d (4, tier_1 only), pattern_guess (0, always held). Title runs provider_a (1), provider_c (1), provider_d (4, tier_1 only). LinkedIn runs provider_c (1), provider_d (4, tier_1 only). Employee band runs provider_c (1), provider_b (2). Provider_a is rate limited to 10 calls per window in the fixture, deliberately, so the deferral path runs.

## Worked example

Nine dummy rows, each built to exercise one control: a clean fill, a pre-filled row, a no-data row, an exact duplicate, a catch-all domain, an invalid-then-verified email, a role-based mailbox, a provider timeout with retry, and a tier_1 row that falls through to the premium provider after the rate limit bites.

```text
- row 0 email: provider_a empty, cost 1, next
- row 0 email: filled by provider_b (verified, confidence 0.95), cost 2, stop
- row 3: duplicate of row 0 (Dummy One), served from dedupe cache, cost 0
- row 4 email: provider_a returned 'four@catchall.invalid' (catch_all, confidence 0.67), held (catch_all_review), not written, cost 1, next
- row 5 email: provider_a returned 'five@risky.invalid' (invalid), suppressed, never written, cost 1
- row 5 email: filled by provider_b (verified, confidence 0.95), cost 2, stop
- row 6 email: provider_a returned 'sales@roleco.invalid' (verified, confidence 0.57) [role-based mailbox], held (role_based_hold), not written, cost 1, next
- row 7 email: provider_a rate limit reached (10/window), deferred, fallback next
- row 7 email: provider_b timeout (attempt 1), cost 0, retrying
- row 7 email: filled by provider_b (verified, confidence 0.95), cost 2, stop
- row 8 email: filled by provider_d (verified, confidence 0.97), cost 4, stop
```

Run metrics, dummy units, computed by the code:

```text
total_cost: 73.0
enriched_records: 6
cost_per_enriched_record: 12.17
filled_fields: 28
cost_per_filled_field: 2.61
wasted_spend_empty_results: 23.0
held_candidates: 4
suppressed: 1
fills_by_provider: provider_a 4, provider_b 10, provider_c 11, provider_d 3
```

Cost per enriched record is the number that matters: total spend divided by records that gained at least one usable field, duplicates and pre-filled rows excluded. Wasted spend on empty results (23.0 of 73.0) is reported separately, because that is the line item a waterfall reorder attacks first. Full run in `run-log.txt`, generated by running the code.

## Run it

```bash
python3 waterfall.py            # log, metrics, held queue, enriched CSV
python3 -m unittest discover -v # 20 tests
```

Python 3 standard library only. Sample data: `dummy_rows.csv`, `dummy_provider_results.json`. The `enrich()` wrapper keeps the original (rows, log, total_cost) signature; `enrich_detailed()` returns provenance, held candidates, suppressed values and metrics.

## What this proves

Waterfall design judgement at production depth: dependency-ordered fields, confidence scoring with verification states and penalties, catch-all and role-based handling that protects deliverability, tier-gated premium spend, dedupe before purchase, rate-limit and error fallback, budget guards, field provenance, and cost per enriched record. This is the logic that sits inside a Clay table before rows reach Smartlead or Instantly, and the log is what makes enrichment spend defensible to a client.

## Limits, and what production would need

- Provider results are dummy fixtures, including the timeout and rate-limit cases. Production needs real provider clients with authentication, pagination, backoff with jitter, and circuit breakers per provider.
- Reliability priors and thresholds here are illustrative. Production should calibrate both from measured fill and bounce data per provider, per field, per segment, and reorder the waterfall from that evidence.
- The dedupe cache is in-memory for one run. Production should persist it by person key and domain, with a freshness window, so re-imports next month do not re-buy enrichment.
- Catch-all holds need a downstream decision path: a secondary verification method, a LinkedIn-first sequence, or a deliberate accept with volume caps. Holding forever is a queue, not a strategy.
- Costs are dummy units. Production should log real credits and currency per provider and report cost per enriched record and cost per sendable email weekly, by tier.

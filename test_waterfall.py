"""Tests for the enrichment waterfall helper. Dummy data only."""
import copy
import unittest

from waterfall import (DUMMY_ROWS, ProviderResult, classify_email, confidence,
                       enrich, enrich_detailed, load_dummy_data, person_key)


class TestWaterfall(unittest.TestCase):
    def setUp(self):
        self.report = enrich_detailed(copy.deepcopy(DUMMY_ROWS))
        self.rows, self.log = self.report.rows, self.report.log

    def test_sample_files_load(self):
        rows, results = load_dummy_data()
        self.assertEqual(len(rows), 9)
        self.assertTrue(results)

    def test_verified_value_fills_and_stops(self):
        self.assertEqual(self.rows[0]["email"], "one@exampleco.invalid")
        self.assertTrue(any("filled by provider_b (verified, confidence 0.95)" in l for l in self.log))

    def test_domain_resolved_before_email(self):
        domain_line = next(i for i, l in enumerate(self.log) if "row 0 company_domain" in l)
        email_line = next(i for i, l in enumerate(self.log) if "row 0 email" in l)
        self.assertLess(domain_line, email_line)

    def test_already_filled_row_costs_nothing(self):
        self.assertEqual(sum("row 1" in l and "already filled" in l for l in self.log), 5)
        self.assertEqual(self.report.provenance[(1, "_row_cost")]["cost"], 0)

    def test_duplicate_served_from_dedupe_cache(self):
        self.assertEqual(self.rows[3]["email"], "one@exampleco.invalid")
        self.assertEqual(self.report.provenance[(3, "email")]["source"], "dedupe_cache")
        self.assertTrue(any("duplicate of row 0" in l for l in self.log))

    def test_person_key_normalises(self):
        a = {"name": "Dummy One", "company": "ExampleCo, Demo!"}
        b = {"name": "dummy-one", "company": "exampleco demo"}
        self.assertEqual(person_key(a), person_key(b))

    def test_catch_all_held_for_review_not_written(self):
        self.assertEqual(self.rows[4]["email"], "")
        held = [h for h in self.report.held if h["row"] == 4 and h["reason"] == "catch_all_review"]
        self.assertEqual(len(held), 1)
        self.assertLess(held[0]["confidence"], 0.80)

    def test_invalid_suppressed_then_fallback_fills(self):
        self.assertEqual(len(self.report.suppressed), 1)
        self.assertEqual(self.rows[5]["email"], "five@risky.invalid")
        self.assertEqual(self.report.provenance[(5, "email")]["source"], "provider_b")

    def test_role_based_held_personal_fills(self):
        self.assertEqual(self.rows[6]["email"], "six@roleco.invalid")
        self.assertTrue(any(h["reason"] == "role_based_hold" for h in self.report.held))

    def test_pattern_guess_held_fail_closed(self):
        self.assertEqual(self.rows[2]["email"], "")
        self.assertTrue(any("waterfall exhausted" in l for l in self.log))

    def test_rate_limit_defers_to_fallback(self):
        self.assertTrue(any("provider_a rate limit reached" in l for l in self.log))
        self.assertEqual(self.rows[7]["title"], "VP Revenue (dummy)")

    def test_timeout_retried_without_charge_then_fills(self):
        self.assertTrue(any("timeout (attempt 1), cost 0, retrying" in l for l in self.log))
        self.assertEqual(self.rows[7]["email"], "seven@timeout.invalid")

    def test_premium_fallback_gated_by_tier(self):
        self.assertTrue(any("premium fallback gated to tier_1" in l for l in self.log))
        self.assertEqual(self.report.provenance[(8, "email")]["source"], "provider_d")

    def test_provenance_records_provider_confidence_cost(self):
        prov = self.report.provenance[(0, "email")]
        self.assertEqual(prov["source"], "provider_b")
        self.assertEqual(prov["verification"], "verified")
        self.assertEqual(prov["cost"], 2.0)
        self.assertGreaterEqual(prov["confidence"], 0.80)

    def test_metrics_cost_per_enriched_record(self):
        m = self.report.metrics
        self.assertEqual(m["total_cost"], 73.0)
        self.assertEqual(m["enriched_records"], 6)
        self.assertEqual(m["cost_per_enriched_record"], 12.17)
        self.assertEqual(m["filled_fields"], 28)
        self.assertEqual(m["cost_per_filled_field"], 2.61)
        self.assertEqual(m["held_candidates"], 4)
        self.assertEqual(m["suppressed"], 1)

    def test_confidence_penalties(self):
        row = {"company_domain": "acme.invalid"}
        good, _ = confidence("provider_b", ProviderResult("a@acme.invalid", "verified"), "email", row)
        mismatch, notes = confidence("provider_b", ProviderResult("a@other.invalid", "verified"), "email", row)
        role, _ = confidence("provider_b", ProviderResult("sales@acme.invalid", "verified"), "email", row)
        disposable, _ = confidence("provider_b", ProviderResult("a@mailinator.invalid", "verified"), "email", {})
        self.assertGreater(good, mismatch)
        self.assertGreater(good, role)
        self.assertLess(disposable, 0.80)
        self.assertTrue(any("domain mismatch" in n for n in notes))

    def test_classify_email_states(self):
        self.assertEqual(classify_email("a@x.invalid", "verified"), "sendable")
        self.assertEqual(classify_email("a@x.invalid", "catch_all"), "catch_all_review")
        self.assertEqual(classify_email("info@x.invalid", "verified"), "role_based_hold")
        self.assertEqual(classify_email("a@x.invalid", "invalid"), "suppress")
        self.assertEqual(classify_email("not-an-email", "verified"), "suppress")
        self.assertEqual(classify_email("a@x.invalid", "risky"), "hold_unverified")

    def test_budget_guard_skips_expensive_provider(self):
        rows = [{"name": "Dummy", "company": "X Demo", "account_tier": "tier_1",
                 "company_domain": "x.invalid", "email": ""}]
        results = {(0, "email", "provider_d"): {"value": "a@x.invalid", "verification": "verified"}}
        report = enrich_detailed(rows, results, budget_per_row=3.0)
        self.assertEqual(report.rows[0]["email"], "")
        self.assertTrue(any("budget guard" in l for l in report.log))

    def test_non_retryable_error_falls_back(self):
        rows = [{"name": "Dummy", "company": "X Demo", "account_tier": "tier_2",
                 "company_domain": "x.invalid", "email": ""}]
        results = {(0, "email", "provider_a"): {"error": "provider_error", "retryable": False},
                   (0, "email", "provider_b"): {"value": "a@x.invalid", "verification": "verified"}}
        report = enrich_detailed(rows, results)
        self.assertEqual(report.rows[0]["email"], "a@x.invalid")
        self.assertTrue(any("fallback next" in l for l in report.log))

    def test_legacy_tuple_results_still_work(self):
        rows = [{"name": "Dummy", "company": "X Demo", "email": "",
                 "title": "T", "company_domain": "x.invalid"}]
        out, log, cost = enrich(rows, {(0, "email", "provider_a"): ("a@x.invalid", True)})
        self.assertEqual(out[0]["email"], "a@x.invalid")
        self.assertEqual(cost, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Scale, economics and audit invariants. Synthetic data only."""
import copy
import json
import unittest
from pathlib import Path

from economics import (POLICIES, calibration_holdout, compare_policies,
                       coverage_vs_spend, evaluate, fixed_budget_allocation,
                       prepare, provider_overlap, run_policy)
from synthetic import SYNTHETIC_PROVIDERS, generate_dataset
from validation import validate_rows
from waterfall import ROLE_LOCALPARTS, classify_email

BASE = Path(__file__).parent


class TestSyntheticDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.results, cls.truth, cls.meta = generate_dataset(1200, seed=7)
        cls.clean, cls.quarantined, cls.remapped = prepare(cls.rows, cls.results)

    def test_dataset_scale_and_labels(self):
        self.assertEqual(self.meta["n_rows"], 1200)
        self.assertEqual(self.meta["n_providers"], 8)
        self.assertGreater(self.meta["provider_outcome_cells"], 30000)
        self.assertGreater(self.meta["duplicate_rows"], 0)
        self.assertTrue(all(r["company"].startswith("Synthetic Company")
                            or r["company"] == "" for r in self.rows))

    def test_deterministic_same_seed(self):
        rows2, results2, _, meta2 = generate_dataset(1200, seed=7)
        self.assertEqual(self.rows, rows2)
        self.assertEqual(self.meta, meta2)
        sample = list(self.results.items())[:50]
        for key, value in sample:
            self.assertEqual(value.value, results2[key].value)
            self.assertEqual(value.verification, results2[key].verification)

    def test_validation_quarantines_weak_identity(self):
        clean, quarantined = validate_rows([
            {"contact_id": "a", "name": "", "company": "", "account_tier": "tier_1"},
            {"contact_id": "a", "name": "Synthetic Person", "company": "Synthetic Co",
             "account_tier": "tier_9", "email": "not-an-email",
             "company_domain": "bad domain"},
            {"contact_id": "b", "name": "Synthetic Person", "company": "Synthetic Co",
             "account_tier": "tier_2", "email": "", "company_domain": ""},
        ])
        self.assertEqual(len(clean), 1)
        self.assertEqual(len(quarantined), 2)
        self.assertIn("missing_identity", quarantined[0]["reasons"])
        self.assertIn("duplicate_contact_id", quarantined[1]["reasons"])
        self.assertIn("unknown_account_tier", quarantined[1]["reasons"])

    def test_terminal_state_accounting(self):
        # Input = clean processed rows + quarantined rows. Duplicates are
        # processed rows served from cache, counted inside clean.
        self.assertEqual(len(self.clean) + len(self.quarantined), len(self.rows))


class TestEconomicsInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.results, cls.truth, cls.meta = generate_dataset(1500, seed=42)
        cls.clean, cls.quarantined, cls.remapped = prepare(cls.rows, cls.results)
        cls.order = POLICIES["recommended"]["email_order"]
        cls.report = run_policy(cls.clean, cls.remapped, cls.order,
                                stop_rules=True, policy_name="test_recommended")
        cls.ev = evaluate(cls.report, cls.truth)

    def test_ledger_reconciles_at_scale(self):
        self.assertEqual(round(sum(e["cost"] for e in self.report.ledger), 4),
                         self.report.total_cost)
        self.assertEqual(self.ev["ledger_total"], self.ev["total_cost"])
        tier_total = round(sum(self.ev["cost_by_tier"].values()), 2)
        self.assertAlmostEqual(tier_total, self.ev["total_cost"], places=1)
        provider_total = round(sum(self.ev["cost_by_provider"].values()), 2)
        self.assertAlmostEqual(provider_total, self.ev["total_cost"], places=1)

    def test_no_unsafe_email_written(self):
        suppressed = {s["value"].lower() for s in self.report.suppressed}
        for row in self.report.rows:
            email = (row.get("email") or "").lower()
            if not email:
                continue
            self.assertNotIn(email, suppressed)
            self.assertNotIn(email.partition("@")[0], ROLE_LOCALPARTS)
            self.assertNotIn("mailinator.invalid", email)
            self.assertEqual(classify_email(email, "verified"), "sendable")

    def test_prefilled_values_never_overwritten(self):
        for before, after in zip(self.clean, self.report.rows):
            for field in ("company_domain", "email", "title", "linkedin_url",
                          "employee_band"):
                if before.get(field):
                    self.assertEqual(after[field], before[field])

    def test_every_written_field_has_provenance(self):
        for j, row in enumerate(self.report.rows):
            for field in ("company_domain", "email", "title", "linkedin_url",
                          "employee_band"):
                if row.get(field):
                    self.assertIn((j, field), self.report.provenance)

    def test_premium_gate_respected(self):
        for e in self.report.ledger:
            if e["provider"] == "provider_d" and e["cost"]:
                self.assertEqual(self.report.rows[e["row"]]["account_tier"], "tier_1")
            if e["provider"] == "provider_f" and e["cost"]:
                self.assertIn(self.report.rows[e["row"]]["account_tier"],
                              ("tier_1", "tier_2"))

    def test_truth_labels_do_not_change_engine(self):
        # Engine inputs are rows and provider outcomes only. Mutating truth
        # changes evaluation, never the written rows or the bill.
        report2 = run_policy(self.clean, self.remapped, self.order,
                             stop_rules=True, policy_name="test_recommended")
        self.assertEqual([r["email"] for r in self.report.rows],
                         [r["email"] for r in report2.rows])
        self.assertEqual(self.report.total_cost, report2.total_cost)
        mutated = copy.deepcopy(self.truth)
        for t in mutated.values():
            t["true_email"] = "changed@elsewhere.invalid"
            t["email_state"] = "sendable"
        self.assertNotEqual(evaluate(self.report, mutated)["unique_correct_purchased"],
                            self.ev["unique_correct_purchased"])

    def test_recommended_beats_cheapest_on_cost_per_correct(self):
        policies, _ = compare_policies(self.clean, self.remapped, self.truth)
        self.assertLess(policies["recommended"]["cost_per_correct_purchased"],
                        policies["cheapest_first"]["cost_per_correct_purchased"])
        self.assertLess(policies["recommended"]["unique_wrong_sendable"],
                        policies["cheapest_first"]["unique_wrong_sendable"])
        self.assertGreater(
            policies["coverage_first_ungated"]["unique_correct_purchased"],
            policies["recommended"]["unique_correct_purchased"])

    def test_coverage_steps_monotonic_and_stop_rule_priced(self):
        coverage = coverage_vs_spend(self.clean, self.remapped, self.truth)
        correct = [s["unique_correct_purchased"] for s in coverage["steps"]]
        self.assertEqual(correct, sorted(correct))
        premium_step = next(s for s in coverage["steps"]
                            if s["added_provider"] == "provider_d")
        self.assertGreater(premium_step["marginal_cost_per_incremental_correct"],
                           coverage["assumed_value_per_contact"])
        self.assertEqual(coverage["stop_after_step"], 5)

    def test_fixed_budget_never_exceeded(self):
        budget = 3000
        result = fixed_budget_allocation(self.clean, self.remapped, self.truth, budget)
        for ev in result["allocations"].values():
            self.assertLessEqual(ev["total_cost"], budget)
            self.assertGreater(ev["unique_correct_purchased"], 0)

    def test_holdout_choice_is_scored_out_of_sample(self):
        result = calibration_holdout(self.clean, self.remapped, self.truth)
        self.assertIn(result["chosen_on_calibration"],
                      result["calibration_cost_per_correct"])
        self.assertIn(result["chosen_on_calibration"], result["holdout"])
        self.assertEqual(result["calibration_rows"] + result["holdout_rows"],
                         len(self.clean))

    def test_correlated_coverage_conditional_below_standalone(self):
        overlap = provider_overlap(self.clean, self.remapped)
        cond = overlap["conditional_hit_rates_recommended_order"]
        later = cond["provider_b"]
        self.assertLess(later["hit_rate_given_earlier_misses"],
                        later["standalone_hit_rate"])


class TestCommittedArtefacts(unittest.TestCase):
    def test_results_json_matches_report_and_readme(self):
        results = json.loads((BASE / "results.json").read_text())
        report = (BASE / "REPORT.md").read_text()
        readme = (BASE / "README.md").read_text()
        rec = results["policies"]["recommended"]
        for text in (report, readme):
            self.assertIn(str(rec["cost_per_correct_purchased"]), text)
            self.assertIn(f"{rec['unique_correct_purchased']:,}", text)
            self.assertIn(f"{rec['total_cost']:,.1f}", text)
        for name in ("cheapest_first_stop_rules", "coverage_first_ungated"):
            ev = results["policies"][name]
            self.assertIn(str(ev["cost_per_correct_purchased"]), readme)
            self.assertIn(f"{ev['unique_correct_purchased']:,}", readme)
        self.assertIn(str(results["derived"]["premium_step_marginal_cost"]), readme)
        self.assertIn(f"{results['derived']['stop_rules_saved_units']:,.1f}", readme)
        self.assertTrue(results["synthetic"])
        self.assertEqual(results["dataset"]["n_rows"], 3000)

    def test_no_em_dashes_in_docs(self):
        for name in ("README.md", "REPORT.md"):
            self.assertNotIn("\u2014", (BASE / name).read_text(), name)

    def test_synthetic_csv_committed_with_header(self):
        lines = (BASE / "data" / "synthetic_contacts.csv").read_text().splitlines()
        self.assertEqual(len(lines), 3001)
        self.assertIn("contact_id", lines[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

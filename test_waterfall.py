"""Tests for the enrichment waterfall helper. Dummy data only."""
import copy
import unittest

from waterfall import DUMMY_RESULTS, DUMMY_ROWS, enrich, load_dummy_data


class TestWaterfall(unittest.TestCase):
    def setUp(self):
        self.rows, self.log, self.cost = enrich(copy.deepcopy(DUMMY_ROWS))

    def test_sample_files_load(self):
        rows, results = load_dummy_data()
        self.assertEqual(len(rows), 3)
        self.assertTrue(results)

    def test_verified_value_fills_and_stops(self):
        self.assertEqual(self.rows[0]["email"], "one@exampleco.invalid")
        self.assertTrue(any("filled by provider_b (verified)" in line for line in self.log))

    def test_already_filled_row_costs_nothing(self):
        self.assertEqual(self.rows[1]["email"], "two@sample.invalid")
        self.assertEqual(sum("row 1" in line and "already filled" in line for line in self.log), 3)

    def test_unverified_pattern_guess_is_held_not_written(self):
        self.assertEqual(self.rows[2]["email"], "")
        self.assertTrue(any("unverified" in line and "not written" in line for line in self.log))

    def test_exhausted_waterfall_fails_closed(self):
        self.assertEqual(self.rows[2]["title"], "")
        self.assertTrue(any("waterfall exhausted" in line for line in self.log))

    def test_total_dummy_cost(self):
        self.assertEqual(self.cost, 12)

    def test_custom_results_are_respected(self):
        rows = [{"name": "Dummy", "company": "X Demo", "email": "", "title": "T", "company_domain": "x.invalid"}]
        results = {(0, "email", "provider_a"): ("a@x.invalid", True)}
        out, log, cost = enrich(rows, results)
        self.assertEqual(out[0]["email"], "a@x.invalid")
        self.assertEqual(cost, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

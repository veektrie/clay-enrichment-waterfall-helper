"""Enrichment waterfall helper, dummy-data build.

Shows the order I run enrichment in Clay-style tables: cheapest reliable
source first, stop when a field is filled and verified, never overwrite a
verified value with an unverified one, and log which provider filled what.
All rows and provider results below are dummy. No API calls, no client data.
"""
import csv
import io
import json
from pathlib import Path

# Provider order per field: (provider, cost_units). Dummy costs.
WATERFALL = {
    "email": [("provider_a", 1), ("provider_b", 2), ("pattern_guess", 0)],
    "title": [("provider_a", 1), ("provider_c", 1)],
    "company_domain": [("provider_b", 1), ("provider_c", 1)],
}

def load_dummy_data(base=None):
    """Load dummy rows and dummy provider results from sample files."""
    base = Path(base) if base else Path(__file__).parent
    with open(base / "dummy_rows.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    raw = json.loads((base / "dummy_provider_results.json").read_text())
    results = {}
    for key, (value, verified) in raw.items():
        row_index, field, provider = key.split("|")
        results[(int(row_index), field, provider)] = (value, verified)
    return rows, results


DUMMY_ROWS, DUMMY_RESULTS = load_dummy_data()


def enrich(rows, results=None):
    results = DUMMY_RESULTS if results is None else results
    log = []
    total_cost = 0
    for i, row in enumerate(rows):
        for field, providers in WATERFALL.items():
            if row.get(field):
                log.append(f"row {i} {field}: already filled, skipped, cost 0")
                continue
            for provider, cost in providers:
                total_cost += cost
                value, verified = results.get((i, field, provider), ("", False))
                if value and verified:
                    row[field] = value
                    log.append(f"row {i} {field}: filled by {provider} (verified), cost {cost}, stop")
                    break
                if value and not verified:
                    log.append(f"row {i} {field}: {provider} returned unverified {value!r}, held, not written")
                    continue
                log.append(f"row {i} {field}: {provider} empty, cost {cost}, next")
            else:
                log.append(f"row {i} {field}: waterfall exhausted, left empty, fail closed")
    return rows, log, total_cost


if __name__ == "__main__":
    print("Waterfall run on dummy data only. No API calls, no real people or companies.\n")
    rows, log, cost = enrich([dict(r) for r in DUMMY_ROWS])
    for line in log:
        print("-", line)
    print(f"\nTotal dummy cost units: {cost}")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    print("\n" + out.getvalue())

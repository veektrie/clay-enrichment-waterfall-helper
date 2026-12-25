"""Input validation and quarantine for enrichment rows.

Rows that cannot be enriched safely are quarantined with a reason instead
of entering the waterfall, where they would burn provider spend or, worse,
match the wrong person in dedupe. Every input row ends in exactly one
terminal state: processed, duplicate, or quarantined.
"""
import re

from waterfall import EMAIL_RE, person_key

KNOWN_TIERS = {"tier_1", "tier_2", "tier_3"}
DOMAIN_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def validate_rows(rows):
    """Return (clean_rows, quarantined) preserving original order.

    quarantined entries carry the original index and every reason found.
    Clean rows keep their original index in row["_index"] so provider
    results and truth labels stay aligned after quarantine.
    """
    clean, quarantined = [], []
    seen_ids = set()
    for i, row in enumerate(rows):
        reasons = []
        contact_id = (row.get("contact_id") or "").strip()
        if contact_id:
            if contact_id in seen_ids:
                reasons.append("duplicate_contact_id")
            seen_ids.add(contact_id)
        if person_key(row) is None:
            reasons.append("missing_identity")
        if row.get("account_tier") not in KNOWN_TIERS:
            reasons.append("unknown_account_tier")
        email = (row.get("email") or "").strip()
        if email and not EMAIL_RE.match(email):
            reasons.append("malformed_prefilled_email")
        domain = (row.get("company_domain") or "").strip().lower()
        if domain and not DOMAIN_RE.match(domain):
            reasons.append("malformed_prefilled_domain")
        if reasons:
            quarantined.append({"index": i, "contact_id": contact_id,
                                "reasons": reasons})
        else:
            kept = dict(row)
            kept["_index"] = i
            clean.append(kept)
    return clean, quarantined

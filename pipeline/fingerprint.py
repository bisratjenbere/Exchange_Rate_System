import hashlib
import json
from decimal import Decimal
from datetime import date
from domain.records import AdapterRecord
FINGERPRINT_VERSION = 5
def _canonical_decimal(d) -> str | None:
    if d is None:
        return None
    return format(Decimal(d).normalize(), "f")
def compute_fingerprint(record: AdapterRecord, source_id: int, collection_date: date) -> str:
    """
    Compute a fingerprint scoped to a single collection day.

    collection_date is included so the same rate published on two different
    days produces two distinct fingerprints. Cross-day deduplication (detecting
    that a rate is unchanged from yesterday) is handled by classify_observation
    via logical_key + find_current_by_logical_key, which returns 'changed'
    when the logical key matches but the fingerprint differs.

    Without collection_date (v4 behaviour), every bank's second daily run
    returned accepted=0 / dupes=N because the hash matched yesterday's row.
    """
    payload = {
        "v": FINGERPRINT_VERSION,
        "source_id": source_id,
        "collection_date": collection_date.isoformat(),
        "source_currency_code": record.source_currency_code,
        "category": record.category,
        "buying_rate": _canonical_decimal(record.buying_rate),
        "selling_rate": _canonical_decimal(record.selling_rate),
        "source_publication_key": record.source_publication_key,
        "unit_multiplier": _canonical_decimal(record.unit_multiplier),
        "quote_currency_code": record.quote_currency_code,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()

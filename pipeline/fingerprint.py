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
    Compute a content-based fingerprint for duplicate detection.
    
    Version 5 changes:
    - Removed effective_date from fingerprint to prevent duplicates when banks
      publish the same rate with different effective_date values in their feed.
    - Example: CBE API returns multiple publications (Nov 28, 29, 30) all with
      the same rate. These should produce the same fingerprint.
    
    NOTE: Both collection_date and effective_date are intentionally EXCLUDED.
    The fingerprint should identify the rate content itself (source + currency + values),
    not metadata about when it was published or collected.
    """
    payload = {
        "v": FINGERPRINT_VERSION,
        "source_id": source_id,
        "source_currency_code": record.source_currency_code,
        "category": record.category,
        # collection_date intentionally EXCLUDED - same rate = same fingerprint
        # effective_date intentionally EXCLUDED - prevents duplicate storage when
        # banks publish same rate with multiple dates (e.g., CBE historical rates)
        "buying_rate": _canonical_decimal(record.buying_rate),
        "selling_rate": _canonical_decimal(record.selling_rate),
        "source_publication_key": record.source_publication_key,
        "unit_multiplier": _canonical_decimal(record.unit_multiplier),
        "quote_currency_code": record.quote_currency_code,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()

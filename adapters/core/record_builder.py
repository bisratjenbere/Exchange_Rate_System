"""
RecordBuilder - ONE place to construct AdapterRecord.

Centralizes effective_date logic and field mapping.
"""

from datetime import date
from decimal import Decimal
from typing import Optional

from domain.records import AdapterRecord
from adapters.core.contract import ParseContext


def build_record(
    currency_code: str,
    category: str,
    buying_rate: Optional[Decimal],
    selling_rate: Optional[Decimal],
    ctx: ParseContext,
    effective_date: Optional[date] = None,
    effective_date_basis: Optional[str] = None,
    currency_name: Optional[str] = None,
    source_rate_text: Optional[str] = None,
    per_units: int = 1,
    mapping_notes: list = None,
) -> AdapterRecord:
    """
    Build AdapterRecord with consistent field mapping.
    """
    # Effective date fallback
    if effective_date is None:
        effective_date = ctx.collection_date
        effective_date_basis = "collection_date_fallback"
    elif effective_date_basis is None:
        effective_date_basis = "source_published"
    
    # Build record
    return AdapterRecord(
        source_currency_code=currency_code,
        quote_currency_code="ETB",
        category=category,
        buying_rate=buying_rate,
        selling_rate=selling_rate,
        effective_date=effective_date,
        effective_date_basis=effective_date_basis,
        currency_name=currency_name,
        source_rate_text=source_rate_text,
        unit_multiplier=per_units,
    )

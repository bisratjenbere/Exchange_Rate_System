from datetime import date
from decimal import Decimal
from typing import List, Optional

from domain.records import AdapterRecord
from pipeline.normalize import normalize_rate
from .detector import FieldPair
from .mapper import CategoryMapper


class RecordEmitter:

    def emit_records_from_fields(
        self,
        data: dict,
        field_pairs: List[FieldPair],
        category_mapper: CategoryMapper,
        *,
        currency: str,
        effective_date: Optional[date] = None,
        effective_date_basis: str = "collection_date_fallback",
        unit_multiplier: int = 1,
        currency_name: Optional[str] = None,
        quote_currency: Optional[str] = None,
        **_ignored,
    ) -> List[AdapterRecord]:
        records = []

        for pair in field_pairs:
            buying_raw  = data.get(pair.buy_field)
            selling_raw = data.get(pair.sell_field)

            buying_rate  = self._safe_rate(buying_raw)
            selling_rate = self._safe_rate(selling_raw)
            if buying_rate is None and selling_rate is None:
                continue

            category = category_mapper.map_field_pair(pair)

            records.append(AdapterRecord(
                source_currency_code=currency,
                currency_name=currency_name,
                category=category,
                buying_rate=buying_rate,
                selling_rate=selling_rate,
                source_rate_text=f"{buying_raw}/{selling_raw}",
                effective_date=effective_date,
                effective_date_basis=effective_date_basis,
                quote_currency_code=quote_currency,
                unit_multiplier=unit_multiplier,
            ))

        return records

    @staticmethod
    def _safe_rate(raw) -> Optional[Decimal]:
        try:
            return normalize_rate(raw)
        except (ValueError, TypeError):
            return None

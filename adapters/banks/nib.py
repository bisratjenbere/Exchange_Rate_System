"""
Nib International Bank — 3 tables:
  table[0]: date header row
  table[1]: Currency | CashBuy | CashSell | TxnBuy | TxnSell
  table[2]: (empty) | Currency | Buy | Sell  → weighted_average
"""
import re
import hashlib
from datetime import date
from typing import Optional
from bs4 import BeautifulSoup

from adapters.core.contract import ParseContext, ParseOutcome, IssueCode
from adapters.core.numbers import parse_decimal
from adapters.core.currency import normalize_currency
from adapters.core.record_builder import build_record
from adapters.transport.base import FetchKind

ADAPTER_KEY = "nib_html"
SOURCE_URL  = "https://www.nibbanksc.com/exchange-rate/"

_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_DATE_RE = re.compile(rf"({_MONTHS})\w*\s+(\d{{1,2}}),?\s+(\d{{4}})", re.IGNORECASE)
_MONTH_MAP = {m: i+1 for i, m in enumerate(
    ["jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"]
)}


class NIBAdapter:
    key        = ADAPTER_KEY
    url        = SOURCE_URL
    fetch_kind = FetchKind.HTTP_GET

    def parse(self, raw: str, ctx: ParseContext) -> ParseOutcome:
        if not raw or not raw.strip():
            return ParseOutcome.failed(IssueCode.EMPTY_PAYLOAD, "empty body")

        soup   = BeautifulSoup(raw, "lxml")
        tables = soup.find_all("table")
        if len(tables) < 2:
            return ParseOutcome.failed(IssueCode.NO_TABLE, f"expected 3 tables, got {len(tables)}")

        effective_date = _extract_date(tables[0]) if tables else None
        date_basis     = "source_published" if effective_date else "collection_date_fallback"

        records, rows_seen = [], 0

        # Table 1: cash + transactional
        for row in tables[1].find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if len(cells) < 5:
                continue
            currency_code = normalize_currency(cells[0])
            if not currency_code:
                continue
            rows_seen += 1
            for category, buy_idx, sell_idx in [("cash", 1, 2), ("transactional", 3, 4)]:
                try:
                    buy  = parse_decimal(cells[buy_idx])
                except ValueError:
                    buy = None
                try:
                    sell = parse_decimal(cells[sell_idx])
                except ValueError:
                    sell = None
                if buy is None and sell is None:
                    continue
                records.append(build_record(
                    currency_code=currency_code,
                    category=category,
                    buying_rate=buy,
                    selling_rate=sell,
                    ctx=ctx,
                    effective_date=effective_date,
                    effective_date_basis=date_basis,
                ))

        # Table 2: weighted average (optional)
        if len(tables) >= 3:
            for row in tables[2].find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
                if len(cells) < 4:
                    continue
                currency_code = normalize_currency(cells[1])
                if not currency_code:
                    continue
                rows_seen += 1
                try:
                    buy  = parse_decimal(cells[2])
                except ValueError:
                    buy = None
                try:
                    sell = parse_decimal(cells[3])
                except ValueError:
                    sell = None
                if buy is None and sell is None:
                    continue
                records.append(build_record(
                    currency_code=currency_code,
                    category="weighted_average",
                    buying_rate=buy,
                    selling_rate=sell,
                    ctx=ctx,
                    effective_date=effective_date,
                    effective_date_basis=date_basis,
                ))

        if not records:
            return ParseOutcome.failed(IssueCode.NO_TABLE, "no data rows parsed")

        records.sort(key=lambda r: (r.source_currency_code, r.category))
        h = hashlib.sha256("|".join(r.source_currency_code for r in records).encode()).hexdigest()[:16]
        return ParseOutcome(records=tuple(records), rows_seen=rows_seen, structure_hash=h)


def _extract_date(table) -> Optional[date]:
    m = _DATE_RE.search(table.get_text(" ", strip=True))
    if not m:
        return None
    month = _MONTH_MAP.get(m.group(1).lower()[:3])
    if not month:
        return None
    try:
        return date(int(m.group(3)), month, int(m.group(2)))
    except ValueError:
        return None


ADAPTER = NIBAdapter()

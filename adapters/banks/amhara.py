"""
Amhara Bank — 2 tables:
  table[0]: No | Currency Name (CODE) | CashBuy | CashSell | TxnBuy | TxnSell
  table[1]: No | Currency Name (CODE) | Buy | Sell  → weighted_average
"""
import re
import hashlib
from datetime import datetime, date
from typing import Optional
from bs4 import BeautifulSoup

from adapters.core.contract import ParseContext, ParseOutcome, IssueCode
from adapters.core.numbers import parse_decimal
from adapters.core.record_builder import build_record
from adapters.transport.base import FetchKind

ADAPTER_KEY = "amhara_html"
SOURCE_URL  = "https://www.amharabank.com/daily-exchange-rate/"

_CODE_RE = re.compile(r'\(\s*([A-Z]{3})\s*\)', re.IGNORECASE)


class AmharaAdapter:
    key        = ADAPTER_KEY
    url        = SOURCE_URL
    fetch_kind = FetchKind.HTTP_GET

    def parse(self, raw: str, ctx: ParseContext) -> ParseOutcome:
        if not raw or not raw.strip():
            return ParseOutcome.failed(IssueCode.EMPTY_PAYLOAD, "empty body")

        soup   = BeautifulSoup(raw, "lxml")
        tables = soup.find_all("table")
        if not tables:
            return ParseOutcome.failed(IssueCode.NO_TABLE, "no table found")

        effective_date = _parse_date(soup)
        date_basis     = "source_published" if effective_date else "collection_date_fallback"

        records, rows_seen = [], 0

        # Table 0: cash + transactional
        for row in tables[0].find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if len(cells) < 6:
                continue
            currency_code, currency_name = _parse_name_code(cells[1])
            if not currency_code:
                continue
            rows_seen += 1
            for category, buy_idx, sell_idx in [("cash", 2, 3), ("transactional", 4, 5)]:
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

        # Table 1: weighted average (optional)
        if len(tables) >= 2:
            for row in tables[1].find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
                if len(cells) < 4:
                    continue
                currency_code, _ = _parse_name_code(cells[1])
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


def _parse_name_code(text: str):
    m = _CODE_RE.search(text)
    if m:
        return m.group(1).upper(), text[:m.start()].strip() or None
    text = text.strip()
    return (text, None) if text else ("", None)


def _parse_date(soup) -> Optional[date]:
    text = re.sub(r'\s+', ' ', soup.get_text(" "))
    m = re.search(r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s*\d{4}', text)
    if not m:
        return None
    raw = re.sub(r'\s+', ' ', m.group(0).strip())
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    return None


ADAPTER = AmharaAdapter()

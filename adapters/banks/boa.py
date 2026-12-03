"""
Bank of Abyssinia — single table divided by section headers.
"Cash Rates" section → cash. "Transactional Rates" section → transactional.
"""
import re
import hashlib
from datetime import date
from typing import Optional
from bs4 import BeautifulSoup

from adapters.core.contract import ParseContext, ParseOutcome, RowIssue, IssueCode, Severity
from adapters.core.numbers import parse_decimal
from adapters.core.currency import normalize_currency
from adapters.core.record_builder import build_record
from pipeline.category_normalizer import normalize_category
from adapters.transport.base import FetchKind

ADAPTER_KEY = "boa_html"
SOURCE_URL  = "https://www.bankofabyssinia.com/"

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE_RE = re.compile(rf"({_MONTHS})\s+(\d{{1,2}}),?\s+(\d{{4}})", re.IGNORECASE)
_MONTH_MAP = {m.lower(): i+1 for i, m in enumerate(
    ["january","february","march","april","may","june",
     "july","august","september","october","november","december"]
)}


class BOAAdapter:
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

        records, issues = [], []
        current_category = None
        rows_seen = 0

        for row in tables[0].find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if not cells or all(c == "" for c in cells):
                continue

            text = " ".join(cells)

            # Section header row
            cat = _detect_section(text)
            if cat:
                current_category = cat
                continue

            # Sub-header row
            if any(kw in c.lower() for c in cells for kw in ("buying", "selling", "currency")):
                continue

            if current_category is None:
                continue

            currency_code = normalize_currency(cells[0])
            if not currency_code or len(cells) < 3:
                continue

            rows_seen += 1
            try:
                buy  = parse_decimal(cells[1])
            except ValueError:
                buy = None
            try:
                sell = parse_decimal(cells[2])
            except ValueError:
                sell = None

            if buy is None and sell is None:
                continue

            records.append(build_record(
                currency_code=currency_code,
                category=current_category,
                buying_rate=buy,
                selling_rate=sell,
                ctx=ctx,
                effective_date=effective_date,
                effective_date_basis=date_basis,
            ))

        if not records:
            return ParseOutcome.failed(IssueCode.NO_TABLE, "no data rows parsed")

        records.sort(key=lambda r: (r.source_currency_code, r.category))
        h = hashlib.sha256("|".join(str(r.source_currency_code) for r in records).encode()).hexdigest()[:16]
        return ParseOutcome(records=tuple(records), issues=tuple(issues),
                            rows_seen=rows_seen, structure_hash=h)


def _detect_section(text: str) -> Optional[str]:
    if "rate" not in text.lower():
        return None
    cat = normalize_category(text)
    return cat if cat != "UNKNOWN" else None


def _parse_date(soup) -> Optional[date]:
    m = _DATE_RE.search(soup.get_text(" "))
    if not m:
        return None
    month = _MONTH_MAP.get(m.group(1).lower())
    if not month:
        return None
    try:
        return date(int(m.group(3)), month, int(m.group(2)))
    except ValueError:
        return None


ADAPTER = BOAAdapter()

"""
Ahadu Bank adapter - Parses exchange rates from homepage.

The bank displays two types of rates on their homepage:
1. Regular exchange rates (transactional/cash)
2. Weighted average rates

Migration notes:
- Updated: December 1, 2026
- Previous: Stub adapter (website structure changed)
- Current: Parsing text-based rate display from homepage
- Format: "Currency\nBuying: X.XXXX\nSelling: Y.YYYY"
"""

import re
import hashlib
from bs4 import BeautifulSoup

from adapters.core.contract import (
    ParseContext,
    ParseOutcome,
    RowIssue,
    IssueCode,
    Severity,
)
from adapters.core.currency import normalize_currency
from adapters.core.numbers import parse_decimal
from adapters.core.record_builder import build_record
from adapters.transport.base import FetchKind


ADAPTER_KEY = "ahadu_html"
SOURCE_URL = "https://ahadubank.com/"

# Currency name mappings
CURRENCY_MAPPINGS = {
    "us - dollar": "USD",
    "us-dollar": "USD",
    "us dollar": "USD",
    "pound sterling": "GBP",
    "euro": "EUR",
    "canadian dollar": "CAD",
    "saudi riyal": "SAR",
    "uae dirham": "AED",
    "curr : usd": "USD",
    "curr : eur": "EUR",
    "curr : gbp": "GBP",
    "curr : aed": "AED",
    "curr: usd": "USD",
    "curr: eur": "EUR",
    "curr: gbp": "GBP",
    "curr: aed": "AED",
}


class AhaduAdapter:
    """
    Ahadu Bank adapter - parses homepage exchange rates.
    
    The homepage displays rates in two sections:
    1. "Exchange Rates" - Regular rates with buying/selling
    2. "WEIGHTED AVERAGE RATE" - Weighted average rates with buying/selling
    """
    
    key = ADAPTER_KEY
    url = SOURCE_URL
    fetch_kind = FetchKind.HTTP_GET
    
    def parse(self, raw: str, ctx: ParseContext) -> ParseOutcome:
        """
        Parse Ahadu Bank HTML to extract exchange rates.
        
        Strategy:
        1. Find "Exchange Rates" section for regular rates
        2. Find "WEIGHTED AVERAGE RATE" section for weighted rates
        3. Use regex to extract currency, buying, selling values
        4. Handle "No Trade" values
        """
        if not raw or not raw.strip():
            return ParseOutcome.failed(
                IssueCode.EMPTY_PAYLOAD,
                "Empty HTML body"
            )
        
        soup = BeautifulSoup(raw, "html.parser")
        text = soup.get_text(separator="\n", strip=False)
        
        records = []
        issues = []
        rows_seen = 0
        
        # Pattern 1: Regular rates format
        # "US - DOLLAR\nBuying:  161.2929\n\nSelling:  164.5188"
        regular_rate_pattern = re.compile(
            r'([A-Za-z\s\-:]+)\s+'
            r'Buying:\s*([\d.,]+|No Trade)\s*'
            r'Selling:\s*([\d.,]+|No Trade)',
            re.IGNORECASE | re.MULTILINE
        )
        
        # Pattern 2: Weighted average rates format
        # "CURR : USD\nBuying Rate :  164.7037 \n        Selling Rate :   164.0739"
        weighted_rate_pattern = re.compile(
            r'CURR\s*:\s*([A-Z]{3})\s+'
            r'Buying Rate\s*:\s*([\d.,]+|No Trade)\s+'
            r'Selling Rate\s*:\s*([\d.,]+|No Trade)',
            re.IGNORECASE | re.MULTILINE
        )
        
        # Extract regular rates
        for match in regular_rate_pattern.finditer(text):
            currency_text = match.group(1).strip()
            buy_text = match.group(2).strip()
            sell_text = match.group(3).strip()
            
            # Normalize currency
            currency_key = currency_text.lower().replace("  ", " ").strip()
            currency_code = CURRENCY_MAPPINGS.get(currency_key)
            
            if not currency_code:
                currency_code = normalize_currency(currency_text)
            
            if not currency_code:
                issues.append(RowIssue(
                    f"regular_{rows_seen}",
                    IssueCode.UNKNOWN_CURRENCY,
                    f"Unknown currency: {currency_text}",
                    Severity.WARNING
                ))
                continue
            
            # Parse rates (handle "No Trade")
            buy_rate = None
            sell_rate = None
            
            if buy_text.lower() != "no trade":
                try:
                    buy_rate = parse_decimal(buy_text)
                except ValueError as e:
                    issues.append(RowIssue(
                        currency_code,
                        IssueCode.BAD_NUMBER,
                        f"Bad buy rate: {buy_text}",
                        Severity.ERROR
                    ))
            
            if sell_text.lower() != "no trade":
                try:
                    sell_rate = parse_decimal(sell_text)
                except ValueError as e:
                    issues.append(RowIssue(
                        currency_code,
                        IssueCode.BAD_NUMBER,
                        f"Bad sell rate: {sell_text}",
                        Severity.ERROR
                    ))
            
            # Skip if both rates are missing
            if buy_rate is None and sell_rate is None:
                continue
            
            # Create records for both transactional and cash categories
            for category in ["transactional", "cash"]:
                record = build_record(
                    currency_code=currency_code,
                    category=category,
                    buying_rate=buy_rate,
                    selling_rate=sell_rate,
                    ctx=ctx
                )
                records.append(record)
            
            rows_seen += 1
        
        # Extract weighted average rates
        for match in weighted_rate_pattern.finditer(text):
            currency_code = match.group(1).strip().upper()
            buy_text = match.group(2).strip()
            sell_text = match.group(3).strip()
            
            # Parse rates (handle "No Trade")
            buy_rate = None
            sell_rate = None
            
            if buy_text.lower() != "no trade":
                try:
                    buy_rate = parse_decimal(buy_text)
                except ValueError:
                    issues.append(RowIssue(
                        currency_code,
                        IssueCode.BAD_NUMBER,
                        f"Bad weighted buy rate: {buy_text}",
                        Severity.ERROR
                    ))
            
            if sell_text.lower() != "no trade":
                try:
                    sell_rate = parse_decimal(sell_text)
                except ValueError:
                    issues.append(RowIssue(
                        currency_code,
                        IssueCode.BAD_NUMBER,
                        f"Bad weighted sell rate: {sell_text}",
                        Severity.ERROR
                    ))
            
            # Skip if both rates are missing
            if buy_rate is None and sell_rate is None:
                continue
            
            # Create weighted_average record
            record = build_record(
                currency_code=currency_code,
                category="weighted_average",
                buying_rate=buy_rate,
                selling_rate=sell_rate,
                ctx=ctx
            )
            records.append(record)
            rows_seen += 1
        
        if not records:
            return ParseOutcome.failed(
                IssueCode.NO_TABLE,
                "No exchange rates found in page content"
            )
        
        # Sort for determinism
        records.sort(key=lambda r: (r.source_currency_code, r.category))
        
        # Compute structure hash
        structure_text = f"ahadu_homepage_rates:regular={len([r for r in records if r.category != 'weighted_average'])},weighted={len([r for r in records if r.category == 'weighted_average'])}"
        structure_hash = hashlib.sha256(structure_text.encode()).hexdigest()[:16]
        
        return ParseOutcome(
            records=tuple(records),
            issues=tuple(issues),
            rows_seen=rows_seen,
            structure_hash=structure_hash,
        )


ADAPTER = AhaduAdapter()

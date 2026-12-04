from copy import copy
from dataclasses import replace

from adapters.core.html_table import HtmlTableAdapter, TableSpec
from adapters.core.contract import ParseContext, ParseOutcome
from adapters.transport.base import FetchKind

SPEC = TableSpec(
    key="siinqee_html",
    url="https://siinqeebank.com/",
    headers={
        "currency": ("currency", "code"),
        "buy": ("buying",),
        "sell": ("selling",),
    },
    required=("currency", "buy", "sell"),
)

_BASE_ADAPTER = HtmlTableAdapter(SPEC)


class SiinqeeAdapter:
    """Siinqee publishes one unlabeled buy/sell table (no cash/transactional header).
    We emit both 'cash' and 'transactional' from the same figures so both dashboard
    tabs are populated."""

    key = SPEC.key
    url = SPEC.url
    fetch_kind = FetchKind.HTTP_GET

    def parse(self, raw: str, ctx: ParseContext) -> ParseOutcome:
        outcome = _BASE_ADAPTER.parse(raw, ctx)

        if not outcome.records:
            return outcome

        # The base adapter emits records with ctx.category (= 'transactional' from seed).
        # Duplicate each record as both 'cash' and 'transactional'.
        expanded = []
        for rec in outcome.records:
            cash_rec = copy(rec)
            cash_rec.category = "cash"
            txn_rec = copy(rec)
            txn_rec.category = "transactional"
            expanded.append(cash_rec)
            expanded.append(txn_rec)

        return replace(outcome, records=tuple(expanded))


ADAPTER = SiinqeeAdapter()

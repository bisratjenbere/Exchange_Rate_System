from typing import Optional, List, Dict, Any
from datetime import date

MAJOR_CURRENCIES = {
    "USD", "EUR", "GBP", "SAR", "AED", "CNY", "JPY", "CAD", "CHF", "AUD",
}

# ---------------------------------------------------------------------------
# Base query fragments
# ---------------------------------------------------------------------------

_SELECT = """
    SELECT
        o.id,
        o.source_id,
        b.name                      AS bank_name,
        b.code                      AS bank_code,
        o.currency_code             AS source_currency_code,
        o.category,
        o.buying_rate,
        o.selling_rate,
        o.valid_from                AS effective_date,
        o.fetched_at,
        o.is_fallback,
        rs.verification_status      AS source_verification_status
"""

_FROM = """
    FROM rate_observation o
    JOIN rate_source rs ON rs.id = o.source_id
    JOIN bank b         ON b.id  = rs.bank_id
"""

_WHERE_CURRENT = """
    WHERE o.valid_until IS NULL
      AND o.validation_status != 'rejected'
      AND rs.is_enabled = TRUE
"""

_WHERE_HISTORY = """
    WHERE o.validation_status != 'rejected'
      AND rs.is_enabled = TRUE
"""


def _staleness(alias="o"):
    return f"""
        CASE WHEN {alias}.valid_from IS NOT NULL
             THEN (CURRENT_DATE - {alias}.valid_from) > 3
             ELSE FALSE
        END                         AS staleness_warning,
        CASE WHEN {alias}.valid_from IS NOT NULL
             THEN (CURRENT_DATE - {alias}.valid_from)
             ELSE NULL
        END                         AS days_stale
    """


def _is_provisional(row: dict) -> bool:
    return row.get("source_verification_status") in ("unverified", "provisional")


def _to_rows(cur) -> List[Dict[str, Any]]:
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in rows:
        r["is_provisional"] = _is_provisional(r)
    return rows


# ---------------------------------------------------------------------------
# Public query functions
# ---------------------------------------------------------------------------

def get_trusted_rates(
    conn, source_id: Optional[int] = None, as_of: Optional[date] = None
) -> List[Dict[str, Any]]:
    params = []
    extra = ""

    if source_id is not None:
        extra += " AND o.source_id = %s"
        params.append(source_id)

    if as_of is not None:
        # Historical: row was open on as_of date
        where = """
            WHERE o.valid_from <= %s
              AND (o.valid_until IS NULL OR o.valid_until > %s)
              AND o.validation_status != 'rejected'
              AND rs.is_enabled = TRUE
        """
        params = [as_of, as_of] + params
        extra_as_of = extra.replace(" AND o.source_id", " AND o.source_id")
        query = f"{_SELECT}, {_staleness()} {_FROM} {where} {extra_as_of}"
    else:
        query = f"{_SELECT}, {_staleness()} {_FROM} {_WHERE_CURRENT} {extra}"

    with conn.cursor() as cur:
        cur.execute(query, params)
        return _to_rows(cur)


def get_trusted_rates_by_currency(conn, currency_code: str) -> List[Dict[str, Any]]:
    query = f"""
        {_SELECT}, {_staleness()}
        {_FROM}
        {_WHERE_CURRENT}
          AND o.currency_code = %s
        ORDER BY o.buying_rate DESC NULLS LAST
    """
    with conn.cursor() as cur:
        cur.execute(query, (currency_code.upper(),))
        return _to_rows(cur)


def get_best_rates_by_currency(
    conn, currency_code: str, category: str = None
) -> List[Dict[str, Any]]:
    cat_clause = "AND o.category = %s" if category else ""
    params = [currency_code.upper()]
    if category:
        params.append(category)

    query = f"""
        SELECT DISTINCT ON (o.source_id)
            o.id, o.source_id,
            b.name AS bank_name, b.code AS bank_code,
            o.currency_code AS source_currency_code,
            o.category,
            o.buying_rate, o.selling_rate,
            o.valid_from AS effective_date, o.fetched_at,
            o.is_fallback,
            rs.verification_status AS source_verification_status,
            (CURRENT_DATE - o.valid_from) > 3   AS staleness_warning,
            (CURRENT_DATE - o.valid_from)        AS days_stale
        {_FROM}
        {_WHERE_CURRENT}
          AND o.currency_code = %s
          {cat_clause}
        ORDER BY o.source_id, o.buying_rate DESC NULLS LAST
    """
    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = _to_rows(cur)

    if not rows:
        return rows

    # Previous rate for delta calculation
    source_ids = [r["source_id"] for r in rows]
    prev_query = f"""
        SELECT DISTINCT ON (o.source_id)
            o.source_id,
            o.buying_rate  AS prev_buying,
            o.selling_rate AS prev_selling,
            o.valid_from   AS prev_date
        {_FROM}
        {_WHERE_HISTORY}
          AND o.currency_code = %s
          AND o.source_id = ANY(%s)
          {cat_clause}
          AND o.valid_until IS NOT NULL
        ORDER BY o.source_id, o.valid_from DESC NULLS LAST
    """
    prev_params = [currency_code.upper(), source_ids]
    if category:
        prev_params.append(category)

    with conn.cursor() as cur:
        cur.execute(prev_query, prev_params)
        prev_cols = [d[0] for d in cur.description]
        prev_map = {r[0]: dict(zip(prev_cols, r)) for r in cur.fetchall()}

    valid = [r for r in rows if r["buying_rate"]]
    avg_buy  = sum(float(r["buying_rate"]) for r in valid) / len(valid) if valid else None
    avg_sell = (
        sum(float(r["selling_rate"]) for r in valid if r["selling_rate"]) /
        max(1, sum(1 for r in valid if r["selling_rate"]))
    ) if valid else None

    for r in rows:
        prev = prev_map.get(r["source_id"])
        if prev and r["buying_rate"] and prev["prev_buying"]:
            r["delta_buying"] = float(r["buying_rate"]) - float(prev["prev_buying"])
            r["prev_date"]    = prev["prev_date"]
        else:
            r["delta_buying"] = None
            r["prev_date"]    = None

        r["industry_avg_buying"]  = round(avg_buy,  4) if avg_buy  else None
        r["industry_avg_selling"] = round(avg_sell, 4) if avg_sell else None

        if r["buying_rate"] and r["selling_rate"] and r["buying_rate"] > 0:
            r["spread_pct"] = round(
                (float(r["selling_rate"]) - float(r["buying_rate"])) /
                float(r["buying_rate"]) * 100, 2
            )
        else:
            r["spread_pct"] = None

    rows.sort(key=lambda r: r["buying_rate"] or 0, reverse=True)
    return rows


def get_bank_rates_pivoted(conn, source_id: int) -> dict:
    rows = get_trusted_rates(conn, source_id=source_id)
    if not rows:
        return {}

    pivoted: Dict[str, Dict] = {}
    for r in rows:
        cur = r["source_currency_code"]
        cat = r["category"] or "unknown"
        pivoted.setdefault(cur, {})[cat] = {
            "buying":           r["buying_rate"],
            "selling":          r["selling_rate"],
            "effective_date":   r["effective_date"],
            "fetched_at":       r["fetched_at"],
            "staleness_warning": r["staleness_warning"],
            "is_provisional":   r["is_provisional"],
        }

    return {
        "bank_name":        rows[0]["bank_name"],
        "source_id":        source_id,
        "currencies":       pivoted,
        "latest_date":      max((r["effective_date"] for r in rows if r["effective_date"]), default=None),
        "latest_fetch":     max((r["fetched_at"]     for r in rows if r["fetched_at"]),     default=None),
        "is_provisional":   any(r["is_provisional"]  for r in rows),
        "staleness_warning": any(r["staleness_warning"] for r in rows),
        "categories":       sorted({r["category"] for r in rows if r.get("category")}),
    }


def get_currency_matrix(conn, major_only: bool = False) -> dict:
    extra = "AND o.currency_code = ANY(%s)" if major_only else ""
    params = [list(MAJOR_CURRENCIES)] if major_only else []

    query = f"""
        SELECT DISTINCT ON (o.currency_code, o.source_id)
            o.currency_code AS source_currency_code,
            b.name AS bank_name, b.code AS bank_code,
            o.source_id,
            o.buying_rate, o.selling_rate,
            (CURRENT_DATE - o.valid_from) > 3 AS staleness_warning
        {_FROM}
        {_WHERE_CURRENT}
          {extra}
        ORDER BY o.currency_code, o.source_id, o.buying_rate DESC NULLS LAST
    """
    with conn.cursor() as cur:
        cur.execute(query, params)
        raw = _to_rows(cur)

    matrix: Dict[str, Dict] = {}
    bank_ids: Dict[str, int]  = {}
    bank_codes: Dict[str, str] = {}

    for r in raw:
        currency  = r["source_currency_code"]
        bank_name = r["bank_name"]
        bank_ids[bank_name]   = r["source_id"]
        bank_codes[bank_name] = r["bank_code"]
        matrix.setdefault(currency, {})[bank_name] = {
            "buying":           r["buying_rate"],
            "selling":          r["selling_rate"],
            "staleness_warning": r["staleness_warning"],
        }

    currencies = sorted(matrix.keys())
    banks      = sorted({b for row in matrix.values() for b in row})
    best_buying = {
        c: max((matrix[c][b]["buying"] for b in matrix[c] if matrix[c][b]["buying"]), default=None)
        for c in currencies
    }
    return {
        "currencies": currencies,
        "banks":      banks,
        "bank_ids":   bank_ids,
        "bank_codes": bank_codes,
        "matrix":     matrix,
        "best_buying": best_buying,
    }


def get_history_by_currency(
    conn, currency_code: str, effective_date: Optional[date] = None
) -> List[Dict[str, Any]]:
    date_clause = "AND o.valid_from = %s" if effective_date else ""
    params = [currency_code.upper()]
    if effective_date:
        params.append(effective_date)

    query = f"""
        SELECT DISTINCT ON (o.valid_from, o.source_id)
            o.valid_from        AS effective_date,
            b.name              AS bank_name,
            o.category,
            o.buying_rate,
            o.selling_rate,
            rs.verification_status AS source_verification_status
        {_FROM}
        {_WHERE_HISTORY}
          AND o.currency_code = %s
          {date_clause}
        ORDER BY o.valid_from DESC, o.source_id, o.buying_rate DESC NULLS LAST
    """
    with conn.cursor() as cur:
        cur.execute(query, params)
        cols = [d[0] for d in cur.description]
        rows = []
        for row in cur.fetchall():
            d = dict(zip(cols, row))
            d["is_provisional"] = d["source_verification_status"] in ("unverified", "provisional")
            rows.append(d)
    return rows


def get_available_currencies(conn) -> List[str]:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT o.currency_code
            FROM rate_observation o
            JOIN rate_source rs ON rs.id = o.source_id
            WHERE o.valid_until IS NULL
              AND o.validation_status != 'rejected'
              AND rs.is_enabled = TRUE
            ORDER BY o.currency_code
        """)
        return [r[0] for r in cur.fetchall()]


def get_available_banks(conn) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT rs.id, b.name
            FROM rate_observation o
            JOIN rate_source rs ON rs.id = o.source_id
            JOIN bank b         ON b.id  = rs.bank_id
            WHERE o.valid_until IS NULL
              AND o.validation_status != 'rejected'
              AND rs.is_enabled = TRUE
            ORDER BY b.name
        """)
        return [{"id": r[0], "name": r[1]} for r in cur.fetchall()]


def get_available_dates(conn) -> List[date]:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT o.valid_from
            FROM rate_observation o
            JOIN rate_source rs ON rs.id = o.source_id
            WHERE o.validation_status != 'rejected'
              AND rs.is_enabled = TRUE
            ORDER BY o.valid_from DESC
        """)
        return [r[0] for r in cur.fetchall() if r[0] is not None]


def get_search_suggestions(conn) -> dict:
    return {
        "currencies": get_available_currencies(conn),
        "banks":      get_available_banks(conn),
    }


def get_usd_matrix_data(conn, category: str) -> tuple:
    # Generate a 31-day date spine and join SCD2 periods that were active on each date.
    # A period is active on date D when valid_from <= D AND (valid_until IS NULL OR valid_until > D).
    # Category priority: requested category first, then cash, then any available.
    with conn.cursor() as cur:
        cur.execute("""
            WITH dates AS (
                SELECT generate_series(
                    CURRENT_DATE - 30, CURRENT_DATE, INTERVAL '1 day'
                )::date AS d
            ),
            ranked AS (
                SELECT
                    o.source_id,
                    b.name          AS bank_name,
                    b.code          AS bank_code,
                    dates.d         AS collection_date,
                    o.valid_from    AS effective_date,
                    o.buying_rate,
                    o.selling_rate,
                    o.category,
                    ROW_NUMBER() OVER (
                        PARTITION BY o.source_id, dates.d
                        ORDER BY
                            CASE o.category
                                WHEN %s    THEN 1
                                WHEN 'cash' THEN 2
                                ELSE 3
                            END,
                            o.buying_rate DESC NULLS LAST
                    ) AS rn
                FROM dates
                JOIN rate_observation o
                  ON o.valid_from <= dates.d
                 AND (o.valid_until IS NULL OR o.valid_until > dates.d)
                JOIN rate_source rs ON rs.id = o.source_id
                JOIN bank b         ON b.id  = rs.bank_id
                WHERE o.validation_status != 'rejected'
                  AND rs.is_enabled = TRUE
                  AND o.currency_code = 'USD'
            )
            SELECT source_id, bank_name, bank_code, collection_date, effective_date, buying_rate, selling_rate
            FROM ranked
            WHERE rn = 1
            ORDER BY collection_date DESC, source_id
        """, (category,))
        return cur.fetchall(), []

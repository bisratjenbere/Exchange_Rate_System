from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from pipeline.validate import validate
from pipeline.normalize import normalize_currency_code
from domain.enums import ValidationStatus


@dataclass
class IngestResult:
    accepted: int = 0
    rejected: int = 0
    duplicates: int = 0
    errors: list = field(default_factory=list)


def ingest(
    conn,
    records: list,
    source_id: int,
    run_id: int,
    fetched_at: Optional[datetime] = None,
    is_fallback: bool = False,
) -> IngestResult:
    if fetched_at is None:
        fetched_at = datetime.now(timezone.utc)

    result = IngestResult()
    today = fetched_at.date()

    for record in records:
        status, messages = validate(record)
        if status == ValidationStatus.REJECTED:
            result.rejected += 1
            result.errors.append((record.source_currency_code, messages))
            continue

        try:
            _upsert(conn, record, source_id, run_id, fetched_at, today, is_fallback, result)
        except Exception as exc:
            result.rejected += 1
            result.errors.append((record.source_currency_code, str(exc)))

    return result


def _upsert(conn, record, source_id, run_id, fetched_at, today, is_fallback, result):
    currency = normalize_currency_code(record.source_currency_code)
    category = record.category
    valid_from = min(record.effective_date, today) if record.effective_date else today
    validation_status = _validation_status(record)

    current = _get_current(conn, source_id, currency, category)

    if current is None:
        _insert(conn, source_id, run_id, currency, category,
                record, valid_from, None, is_fallback, fetched_at, validation_status)
        result.accepted += 1

    elif _rates_differ(current, record):
        # Close the current row and open a new one
        _close(conn, current['id'], valid_until=valid_from)
        _insert(conn, source_id, run_id, currency, category,
                record, valid_from, None, is_fallback, fetched_at, validation_status)
        result.accepted += 1

    else:
        result.duplicates += 1


def _get_current(conn, source_id, currency_code, category):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, buying_rate, selling_rate
            FROM rate_observation
            WHERE source_id = %s
              AND currency_code = %s
              AND category = %s
              AND valid_until IS NULL
            LIMIT 1
        """, (source_id, currency_code, category))
        row = cur.fetchone()
    if row is None:
        return None
    return {'id': row[0], 'buying_rate': row[1], 'selling_rate': row[2]}


def _rates_differ(current, record) -> bool:
    return (
        current['buying_rate']  != record.buying_rate or
        current['selling_rate'] != record.selling_rate
    )


def _close(conn, observation_id, valid_until):
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE rate_observation
            SET valid_until = %s
            WHERE id = %s AND valid_until IS NULL
        """, (valid_until, observation_id))


def _insert(conn, source_id, run_id, currency_code, category,
            record, valid_from, valid_until, is_fallback, fetched_at, validation_status):
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO rate_observation (
                source_id, collection_run_id, currency_code, category,
                buying_rate, selling_rate,
                valid_from, valid_until,
                is_fallback, fetched_at, validation_status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            source_id, run_id, currency_code, category,
            record.buying_rate, record.selling_rate,
            valid_from, valid_until,
            is_fallback, fetched_at, validation_status,
        ))


def _validation_status(record) -> str:
    from pipeline.validate import validate
    status, _ = validate(record)
    return status.value

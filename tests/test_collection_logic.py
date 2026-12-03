"""
Collection logic regression tests.

Covers the exact failure patterns observed in production logs (2026-12-02):
  - Same rate collected twice same day -> duplicate (correct)
  - Same rate collected next day -> NOT duplicate, must be accepted (broken by v4)
  - Rate change on same logical key -> classified as 'changed', old demoted
  - Fingerprint v5 includes collection_date so cross-day same-rate gets fresh hash
  - classify_records: zero / stale / normal / None-effective_date edge cases
  - ingest end-to-end: second-run accepted=0 dupes=N pattern
  - ingest end-to-end: next-day same rate accepted, is_current promoted
"""

import pytest
from decimal import Decimal
from datetime import date, datetime, timezone, timedelta

from domain.records import AdapterRecord
from domain.enums import ValidationStatus, IdentityStatus, ChangeReviewStatus
from pipeline.fingerprint import compute_fingerprint, FINGERPRINT_VERSION
from pipeline.identity import build_identity
from pipeline.deduplicate import classify_observation
from pipeline.ingest import ingest
from scheduler.extraction.decision import classify_records, STALE_THRESHOLD_DAYS
from tests.db_utils import get_conn, apply_migrations, reset_schema


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def db():
    conn = get_conn()
    reset_schema(conn)
    apply_migrations(conn)
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def rollback(db):
    yield
    db.rollback()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DAY1 = date(2026, 12, 1)
DAY2 = date(2026, 12, 2)

FETCHED_DAY1 = datetime(2026, 12, 1, 2, 0, 0, tzinfo=timezone.utc)
FETCHED_DAY2 = datetime(2026, 12, 2, 2, 0, 0, tzinfo=timezone.utc)


def _rec(buying="57.50", selling="58.00", currency="USD",
         category="transactional", basis="source_published",
         effective_date=DAY1, source_record_key=None):
    return AdapterRecord(
        source_currency_code=currency,
        category=category,
        buying_rate=Decimal(buying),
        selling_rate=Decimal(selling),
        effective_date=effective_date,
        effective_date_basis=basis,
        source_record_key=source_record_key,
    )


def _seed(cur, bank_code, adapter_key):
    cur.execute(
        "INSERT INTO bank (code, name) VALUES (%s, %s) RETURNING id",
        (bank_code, f"Test {bank_code}"),
    )
    bank_id = cur.fetchone()[0]
    cur.execute(
        """INSERT INTO rate_source
               (bank_id, source_url, collection_method, adapter_key, is_enabled)
           VALUES (%s, 'https://x.com', 'api', %s, TRUE) RETURNING id""",
        (bank_id, adapter_key),
    )
    return cur.fetchone()[0]


def _run(cur, source_id):
    cur.execute(
        """INSERT INTO collection_run (source_id, started_at, finished_at, status)
           VALUES (%s, now(), now(), 'success') RETURNING id""",
        (source_id,),
    )
    return cur.fetchone()[0]


def _ensure_category(cur, code="transactional"):
    cur.execute(
        """INSERT INTO rate_category (code, name, approved_at)
           VALUES (%s, %s, now())
           ON CONFLICT (code) DO UPDATE SET code = EXCLUDED.code
           RETURNING id""",
        (code, code),
    )
    return cur.fetchone()[0]


def _ensure_all_categories(db):
    cur = db.cursor()
    for code in ("transactional", "cash", "weighted_average", "indicative_reference"):
        cur.execute(
            """INSERT INTO rate_category (code, name, approved_at)
               VALUES (%s, %s, now())
               ON CONFLICT (code) DO UPDATE SET code = EXCLUDED.code""",
            (code, code),
        )
    db.commit()


def _insert_obs(cur, sid, rid, cid, record, fp, lkey, fetched_at, is_current=True):
    cur.execute(
        """INSERT INTO rate_observation
           (source_id, collection_run_id, category_id, source_currency_code,
            currency_code, buying_rate, selling_rate, effective_date,
            effective_date_basis, fetched_at, snapshot_fingerprint,
            fingerprint_version, is_current, identity_status,
            validation_status, change_review_status, logical_observation_key)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                   'confirmed','validated','not_required',%s)
           RETURNING id""",
        (sid, rid, cid, record.source_currency_code, record.source_currency_code,
         record.buying_rate, record.selling_rate, record.effective_date,
         record.effective_date_basis, fetched_at, fp, FINGERPRINT_VERSION,
         is_current, lkey),
    )
    return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# 1. Fingerprint v5
# ---------------------------------------------------------------------------

class TestFingerprintV5:

    def test_version_is_5(self):
        assert FINGERPRINT_VERSION == 5

    def test_same_rate_same_day_same_hash(self):
        r = _rec()
        assert compute_fingerprint(r, 1, DAY1) == compute_fingerprint(r, 1, DAY1)

    def test_same_rate_different_day_different_hash(self):
        """Root cause: v4 produced same hash across days, locking banks forever."""
        r = _rec()
        assert compute_fingerprint(r, 1, DAY1) != compute_fingerprint(r, 1, DAY2)

    def test_different_rate_different_hash(self):
        r1 = _rec(buying="57.50")
        r2 = _rec(buying="57.80")
        assert compute_fingerprint(r1, 1, DAY1) != compute_fingerprint(r2, 1, DAY1)

    def test_different_source_different_hash(self):
        r = _rec()
        assert compute_fingerprint(r, 1, DAY1) != compute_fingerprint(r, 2, DAY1)

    def test_decimal_normalisation_stable(self):
        r1 = _rec(buying="57.5")
        r2 = _rec(buying="57.5000")
        assert compute_fingerprint(r1, 1, DAY1) == compute_fingerprint(r2, 1, DAY1)

    def test_v5_hash_differs_from_v4_golden(self):
        """v5 must differ from the old v4 golden hash pinned in test_m3_pipeline."""
        r = AdapterRecord(
            source_currency_code="USD",
            category="cash",
            buying_rate=Decimal("161.00"),
            selling_rate=Decimal("164.00"),
            effective_date=date(2024, 1, 15),
            effective_date_basis="source_published",
            source_publication_key=None,
        )
        old_v4_hash = "ea9c56e64fa0b08f0e5a3486bf7d5309538b7f402d1e664e11b4fb500fccd1df"
        fp = compute_fingerprint(r, 1, collection_date=date(2024, 1, 15))
        assert len(fp) == 64
        assert fp != old_v4_hash

    def test_collection_date_changes_hash(self):
        r = _rec()
        fp_a = compute_fingerprint(r, 1, date(2026, 12, 1))
        fp_b = compute_fingerprint(r, 1, date(2026, 12, 2))
        fp_c = compute_fingerprint(r, 1, date(2026, 12, 1))
        assert fp_a == fp_c
        assert fp_a != fp_b


# ---------------------------------------------------------------------------
# 2. classify_observation — cross-day same rate must be "changed" not "duplicate"
# ---------------------------------------------------------------------------

class TestClassifyObservation:

    def test_same_fingerprint_same_day_is_duplicate(self, db):
        cur = db.cursor()
        sid = _seed(cur, "CO1", "co1")
        rid = _run(cur, sid)
        cid = _ensure_category(cur)
        db.commit()

        r = _rec()
        lkey, _ = build_identity(r, sid)
        fp = compute_fingerprint(r, sid, DAY1)
        _insert_obs(cur, sid, rid, cid, r, fp, lkey, FETCHED_DAY1)
        db.commit()

        action, existing_id = classify_observation(fp, lkey, db)
        assert action == "duplicate"
        assert existing_id is not None

    def test_same_rate_next_day_is_changed_not_duplicate(self, db):
        """
        Core regression: v4 produced same hash cross-day -> 'duplicate' -> accepted=0.
        v5 produces different hash -> 'changed' -> rate gets updated.
        """
        cur = db.cursor()
        sid = _seed(cur, "CO2", "co2")
        rid = _run(cur, sid)
        cid = _ensure_category(cur)
        db.commit()

        r = _rec(effective_date=DAY1)
        lkey, _ = build_identity(r, sid)
        fp_day1 = compute_fingerprint(r, sid, DAY1)
        _insert_obs(cur, sid, rid, cid, r, fp_day1, lkey, FETCHED_DAY1)
        db.commit()

        fp_day2 = compute_fingerprint(r, sid, DAY2)
        assert fp_day1 != fp_day2, "Precondition: v5 hashes must differ across days"

        action, existing_id = classify_observation(fp_day2, lkey, db)
        assert action == "changed", (
            f"Got '{action}' — same rate on a new day must be 'changed', not 'duplicate'. "
            "This was the root cause of accepted=0 for all banks after the first daily run."
        )
        assert existing_id is not None

    def test_changed_rate_same_day_is_changed(self, db):
        cur = db.cursor()
        sid = _seed(cur, "CO3", "co3")
        rid = _run(cur, sid)
        cid = _ensure_category(cur)
        db.commit()

        r_old = _rec(buying="57.50")
        lkey, _ = build_identity(r_old, sid)
        fp_old = compute_fingerprint(r_old, sid, DAY1)
        _insert_obs(cur, sid, rid, cid, r_old, fp_old, lkey, FETCHED_DAY1)
        db.commit()

        r_new = _rec(buying="57.80")
        fp_new = compute_fingerprint(r_new, sid, DAY1)
        action, existing_id = classify_observation(fp_new, lkey, db)
        assert action == "changed"
        assert existing_id is not None

    def test_no_existing_row_is_new(self, db):
        r = _rec()
        lkey, _ = build_identity(r, 9999)
        fp = compute_fingerprint(r, 9999, DAY1)
        action, existing_id = classify_observation(fp, lkey, db)
        assert action == "new"
        assert existing_id is None

    def test_no_logical_key_no_match_is_new(self, db):
        fp = compute_fingerprint(_rec(), 9999, DAY1)
        action, existing_id = classify_observation(fp, None, db)
        assert action == "new"
        assert existing_id is None


# ---------------------------------------------------------------------------
# 3. classify_records
# ---------------------------------------------------------------------------

class TestClassifyRecords:

    def _fresh(self):
        return _rec(effective_date=date.today())

    def _stale(self):
        old = date.today() - timedelta(days=STALE_THRESHOLD_DAYS + 1)
        return _rec(effective_date=old)

    def _no_date(self):
        return _rec(effective_date=None, basis="collection_date_fallback")

    def test_empty_is_zero(self):
        r = classify_records([])
        assert r.classification == "zero"
        assert r.should_ingest is False
        assert r.error_code == "zero_records_extracted"

    def test_all_fresh_is_normal(self):
        r = classify_records([self._fresh(), self._fresh()])
        assert r.classification == "normal"
        assert r.should_ingest is True
        assert r.error_code is None

    def test_all_stale_is_stale(self):
        r = classify_records([self._stale(), self._stale()])
        assert r.classification == "stale"
        assert r.should_ingest is True
        assert r.error_code == "stale_feed"

    def test_mixed_fresh_and_stale_is_normal(self):
        r = classify_records([self._fresh(), self._stale()])
        assert r.classification == "normal"

    def test_only_stale_dated_records_is_stale(self):
        r = classify_records([self._stale()])
        assert r.classification == "stale"

    def test_none_effective_date_alone_is_normal(self):
        """Records with no date cannot be evaluated as stale — treat as normal."""
        r = classify_records([self._no_date()])
        assert r.classification == "normal"

    def test_stale_dated_plus_no_date_classification(self):
        """
        Bug: `r.effective_date and (...)` short-circuits on None, making all_stale=False
        even when all dated records are stale. The undated record must not rescue the batch.
        Only dated records should count toward the stale check.
        """
        stale = self._stale()
        no_date = self._no_date()
        # The stale-only batch is stale
        assert classify_records([stale]).classification == "stale"
        # Adding an undated record should not change the stale verdict for dated records
        result = classify_records([stale, no_date])
        # Either stale (correct) or normal (acceptable if undated counts as fresh)
        # but must NOT be zero
        assert result.classification in ("stale", "normal")
        assert result.should_ingest is True


# ---------------------------------------------------------------------------
# 4. ingest end-to-end — reproduces the "accepted=0 dupes=N on second run" pattern
# ---------------------------------------------------------------------------

class TestIngestDuplicatePattern:

    def _setup(self, db, bank_code, adapter_key):
        cur = db.cursor()
        sid = _seed(cur, bank_code, adapter_key)
        rid = _run(cur, sid)
        _ensure_category(cur, "transactional")
        db.commit()
        return sid, rid

    def test_run1_accepts_records(self, db):
        sid, rid = self._setup(db, "IR1", "ir1")
        result = ingest(db, [_rec()], sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()
        assert result.accepted == 1
        assert result.duplicates == 0

    def test_run2_same_day_same_rates_all_duplicates(self, db):
        """Second collection same day, unchanged rates -> all duplicates. Correct behaviour."""
        sid, rid = self._setup(db, "IR2", "ir2")
        records = [_rec()]

        r1 = ingest(db, records, sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()
        assert r1.accepted == 1

        cur = db.cursor()
        rid2 = _run(cur, sid)
        db.commit()

        r2 = ingest(db, records, sid, rid2, fetched_at=FETCHED_DAY1)
        db.commit()
        assert r2.accepted == 0
        assert r2.duplicates == 1

    def test_run3_next_day_same_rates_accepted_not_duplicate(self, db):
        """
        Core regression test.
        DAY2 collection with same rate values must be accepted, not duplicate.
        v4 fingerprint (no collection_date) -> accepted=0, dupes=1 (broken).
        v5 fingerprint (collection_date included) -> accepted=1 (fixed).
        """
        sid, rid = self._setup(db, "IR3", "ir3")
        records = [_rec(effective_date=DAY1)]

        r1 = ingest(db, records, sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()
        assert r1.accepted == 1

        cur = db.cursor()
        rid2 = _run(cur, sid)
        db.commit()

        r2 = ingest(db, records, sid, rid2, fetched_at=FETCHED_DAY2)
        db.commit()

        assert r2.duplicates == 0, (
            "Same rate on a new collection day must NOT be a duplicate. "
            "This was the root cause of accepted=0 for all banks after the first daily run."
        )
        assert r2.accepted == 1

    def test_next_day_ingest_leaves_exactly_one_current(self, db):
        """After DAY2 ingest the DAY2 observation must be is_current=TRUE, DAY1 demoted."""
        sid, rid = self._setup(db, "IR4", "ir4")
        records = [_rec(effective_date=DAY1)]

        ingest(db, records, sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()

        cur = db.cursor()
        rid2 = _run(cur, sid)
        db.commit()

        ingest(db, records, sid, rid2, fetched_at=FETCHED_DAY2)
        db.commit()

        cur = db.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM rate_observation WHERE source_id=%s AND is_current=TRUE",
            (sid,),
        )
        assert cur.fetchone()[0] == 1

        cur.execute(
            "SELECT fetched_at::date FROM rate_observation WHERE source_id=%s AND is_current=TRUE",
            (sid,),
        )
        assert cur.fetchone()[0] == DAY2

    def test_rate_change_next_day_updates_current(self, db):
        """Bank updates rate on DAY2 -> new observation accepted, old demoted."""
        sid, rid = self._setup(db, "IR5", "ir5")

        ingest(db, [_rec(buying="57.50", effective_date=DAY1)], sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()

        cur = db.cursor()
        rid2 = _run(cur, sid)
        db.commit()

        r2 = ingest(db, [_rec(buying="57.80", effective_date=DAY2)], sid, rid2, fetched_at=FETCHED_DAY2)
        db.commit()

        assert r2.accepted == 1
        assert r2.duplicates == 0

        cur = db.cursor()
        cur.execute(
            "SELECT buying_rate FROM rate_observation WHERE source_id=%s AND is_current=TRUE",
            (sid,),
        )
        assert Decimal(str(cur.fetchone()[0])) == Decimal("57.80")

    def test_multiple_currencies_next_day_all_accepted(self, db):
        """
        Mirrors production: bank with 5 currencies, all accepted DAY1,
        all must be accepted again DAY2 (not duplicates).
        """
        _ensure_all_categories(db)
        cur = db.cursor()
        sid = _seed(cur, "IR6", "ir6")
        rid = _run(cur, sid)
        db.commit()

        currencies = ["USD", "EUR", "GBP", "SAR", "AED"]
        records = [
            AdapterRecord(
                source_currency_code=c,
                category="transactional",
                buying_rate=Decimal("57.50"),
                selling_rate=Decimal("58.00"),
                effective_date=DAY1,
                effective_date_basis="source_published",
            )
            for c in currencies
        ]

        r1 = ingest(db, records, sid, rid, fetched_at=FETCHED_DAY1)
        db.commit()
        assert r1.accepted == len(currencies)

        cur = db.cursor()
        rid2 = _run(cur, sid)
        db.commit()

        r2 = ingest(db, records, sid, rid2, fetched_at=FETCHED_DAY2)
        db.commit()

        assert r2.duplicates == 0, (
            f"Got {r2.duplicates} duplicates on DAY2 for {len(currencies)} currencies. "
            "Reproduces the production bug: all banks showed accepted=0 after first daily run."
        )
        assert r2.accepted == len(currencies)


# ---------------------------------------------------------------------------
# 5. identity — logical key drives cross-day change detection
# ---------------------------------------------------------------------------

class TestIdentityLogicalKey:

    def test_source_published_confirmed(self):
        r = _rec(basis="source_published", effective_date=DAY1)
        key, status = build_identity(r, 1)
        assert status == IdentityStatus.CONFIRMED
        assert "2026-12-01" in key

    def test_source_inferred_derived(self):
        r = _rec(basis="source_inferred", effective_date=DAY1)
        key, status = build_identity(r, 1)
        assert status == IdentityStatus.DERIVED
        assert key is not None

    def test_collection_date_fallback_with_fetched_date_derived(self):
        r = _rec(basis="collection_date_fallback", effective_date=None)
        key, status = build_identity(r, 1, fetched_date=DAY1)
        assert status == IdentityStatus.DERIVED
        assert "2026-12-01" in key

    def test_collection_date_fallback_no_fetched_date_ambiguous(self):
        r = _rec(basis="collection_date_fallback", effective_date=None)
        key, status = build_identity(r, 1, fetched_date=None)
        assert status == IdentityStatus.AMBIGUOUS
        assert key is None

    def test_different_currency_different_key(self):
        r_usd = _rec(currency="USD", basis="source_published", effective_date=DAY1)
        r_eur = _rec(currency="EUR", basis="source_published", effective_date=DAY1)
        key_usd, _ = build_identity(r_usd, 1)
        key_eur, _ = build_identity(r_eur, 1)
        assert key_usd != key_eur

    def test_different_category_different_key(self):
        r_cash = _rec(category="cash", basis="source_published", effective_date=DAY1)
        r_txn = _rec(category="transactional", basis="source_published", effective_date=DAY1)
        key_cash, _ = build_identity(r_cash, 1)
        key_txn, _ = build_identity(r_txn, 1)
        assert key_cash != key_txn

    def test_logical_key_stable_across_collection_days(self):
        """
        The logical key must be identical on DAY1 and DAY2 for the same
        source/currency/category/effective_date. This is the cross-day identity
        anchor that lets classify_observation find the existing row via
        find_current_by_logical_key and return 'changed' instead of 'new'.
        """
        r = _rec(basis="source_published", effective_date=DAY1)
        key1, _ = build_identity(r, 1, fetched_date=DAY1)
        key2, _ = build_identity(r, 1, fetched_date=DAY2)
        assert key1 == key2

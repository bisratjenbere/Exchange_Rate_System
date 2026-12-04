import os
import psycopg2

DB_DSN = os.environ.get(
    "TEST_DB_DSN",
    os.environ.get(
        "DATABASE_URL",
        "postgresql://test:test@localhost:5432/exchange_rate_test"
    )
)

def get_conn():
    return psycopg2.connect(DB_DSN)

def apply_migrations(conn):
    import glob
    all_migrations = sorted(f for f in glob.glob("db/migrations/*.sql") if "_rollback" not in f)
    seed_files = sorted(glob.glob("db/seeds/*.sql"))

    with conn.cursor() as cur:
        # Run all migrations first (they add columns/tables), then seed data.
        for path in all_migrations + seed_files:
            with open(path) as f:
                cur.execute(f.read())
        # Advance sequences so new inserts don't collide with seeded explicit IDs
        cur.execute("""
            SELECT setval(pg_get_serial_sequence('bank', 'id'),
                          COALESCE((SELECT MAX(id) FROM bank), 1));
            SELECT setval(pg_get_serial_sequence('rate_source', 'id'),
                          COALESCE((SELECT MAX(id) FROM rate_source), 1));
        """)
    conn.commit()

def reset_schema(conn):
    with conn.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    conn.commit()

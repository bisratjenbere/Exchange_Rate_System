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
    # Order: schema migrations first (001 creates tables), then seed data,
    # then remaining migrations (004_fix_af_sources needs seeded rows).
    all_migrations = sorted(glob.glob("db/migrations/*.sql"))
    seed_files = sorted(glob.glob("db/seeds/*.sql"))

    # Split migrations: run 001 first, then seed, then the rest
    first = [f for f in all_migrations if "001_" in f]
    rest = [f for f in all_migrations if "001_" not in f]

    with conn.cursor() as cur:
        for path in first + seed_files + rest:
            with open(path) as f:
                cur.execute(f.read())
        # After seeding with explicit IDs, advance sequences so new inserts don't collide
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

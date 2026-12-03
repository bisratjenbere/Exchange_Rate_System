#!/usr/bin/env python3
"""
One-off fix: reopen rate_observation rows that were incorrectly closed
with valid_until = valid_from + 1 day (future-dated effective_date bug).

Run this on Render shell:
  python scripts/fix_future_closed_rows.py
"""
import os
import psycopg2

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL not set")

conn = psycopg2.connect(DATABASE_URL)
cur = conn.cursor()

# 1. Reopen rows closed with valid_until = tomorrow (written today with future effective_date)
cur.execute("""
    UPDATE rate_observation
    SET valid_until = NULL
    WHERE valid_from <= CURRENT_DATE
      AND valid_until = CURRENT_DATE + 1
    RETURNING id, currency_code, category
""")
reopened = cur.fetchall()
print(f"Reopened {len(reopened)} future-closed rows:")
for r in reopened:
    print(f"  id={r[0]} {r[1]} {r[2]}")

conn.commit()
conn.close()
print("Done.")

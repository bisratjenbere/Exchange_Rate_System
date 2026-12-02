#!/usr/bin/env python3
"""
Check which migrations have been applied to the database.

Usage:
    python scripts/check_migration_status.py [DATABASE_URL]
    
If DATABASE_URL is not provided, uses DATABASE_URL environment variable.
"""

import os
import sys
import psycopg2

def check_migrations(dsn=None):
    if dsn is None:
        dsn = os.environ.get('DATABASE_URL')
        if not dsn:
            print("ERROR: DATABASE_URL not provided and not in environment", file=sys.stderr)
            sys.exit(1)
    
    if dsn.startswith('postgres://'):
        dsn = dsn.replace('postgres://', 'postgresql://', 1)
    
    # List of all migrations in order
    all_migrations = [
        '001_initial_schema.sql',
        '002_add_failure_tracking.sql',
        '003_fallback_provenance_and_dedup_metrics.sql',
        '004_enforce_single_current_observation.sql',
        '005_consolidate_addis_bank_into_adib.sql',
        '006_recompute_fingerprints.sql',
        '007_add_collection_control.sql',
        '008_fingerprint_v4_remove_collection_date.sql',
    ]
    
    try:
        conn = psycopg2.connect(dsn)
        with conn.cursor() as cur:
            # Check if schema_migrations table exists
            cur.execute("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables 
                    WHERE table_schema = 'public' 
                    AND table_name = 'schema_migrations'
                )
            """)
            table_exists = cur.fetchone()[0]
            
            if not table_exists:
                print("❌ schema_migrations table does not exist!")
                print("   Run: python -m db.init_db")
                return
            
            # Get applied migrations
            cur.execute("SELECT version, applied_at FROM schema_migrations ORDER BY applied_at")
            applied = {row[0]: row[1] for row in cur.fetchall()}
            
            print("=" * 70)
            print("MIGRATION STATUS")
            print("=" * 70)
            print()
            
            pending_count = 0
            applied_count = 0
            
            for migration in all_migrations:
                if migration in applied:
                    applied_at = applied[migration]
                    print(f"✅ {migration}")
                    print(f"   Applied: {applied_at}")
                    applied_count += 1
                else:
                    print(f"❌ {migration}")
                    print(f"   Status: PENDING")
                    pending_count += 1
                print()
            
            print("=" * 70)
            print(f"Applied: {applied_count}/{len(all_migrations)}")
            print(f"Pending: {pending_count}/{len(all_migrations)}")
            print("=" * 70)
            
            if pending_count > 0:
                print()
                print("⚠️  You have pending migrations!")
                print("   Run: python -m db.init_db")
                print()
                return False
            else:
                print()
                print("✅ All migrations applied!")
                print()
                return True
                
    except psycopg2.Error as e:
        print(f"❌ Database error: {e}", file=sys.stderr)
        return False
    finally:
        if 'conn' in locals():
            conn.close()

if __name__ == '__main__':
    dsn = sys.argv[1] if len(sys.argv) > 1 else None
    success = check_migrations(dsn)
    sys.exit(0 if success else 1)

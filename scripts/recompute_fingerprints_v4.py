#!/usr/bin/env python3
"""
Recompute fingerprints to v4 (without collection_date).

This script updates all existing rate_observation records to use the new
fingerprint calculation that excludes collection_date, allowing proper
duplicate detection when banks show the same rate across multiple days.

Usage:
    python scripts/recompute_fingerprints_v4.py

The script will:
1. Fetch all observations with non-null fingerprints
2. Recompute fingerprint using v4 logic (no collection_date)
3. Update snapshot_fingerprint in batches
4. Log progress and any errors
"""

import os
import sys
import logging
from datetime import datetime

# Add parent directory to path to import project modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2
from domain.records import AdapterRecord
from pipeline.fingerprint import compute_fingerprint, FINGERPRINT_VERSION

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def recompute_fingerprints(conn):
    """Recompute all fingerprints using v4 logic."""
    
    # Fetch all observations that need recomputation
    with conn.cursor() as cur:
        cur.execute("""
            SELECT 
                ro.id,
                ro.source_id,
                ro.source_currency_code,
                ro.quote_currency_code,
                rc.name as category_name,
                ro.buying_rate,
                ro.selling_rate,
                ro.effective_date,
                ro.effective_date_basis,
                ro.source_publication_key,
                ro.unit_multiplier,
                ro.source_record_key,
                DATE(ro.created_at) as collection_date
            FROM rate_observation ro
            LEFT JOIN rate_category rc ON ro.category_id = rc.id
            WHERE ro.snapshot_fingerprint IS NOT NULL
            ORDER BY ro.id
        """)
        
        rows = cur.fetchall()
        total = len(rows)
        logger.info(f"Found {total} observations to recompute")
        
        # Recompute in batches
        batch_size = 1000
        updated = 0
        errors = 0
        
        for i in range(0, total, batch_size):
            batch = rows[i:i+batch_size]
            updates = []
            
            for row in batch:
                (obs_id, source_id, src_curr, quote_curr, category_name,
                 buying, selling, eff_date, eff_basis, src_pub_key,
                 unit_mult, src_rec_key, coll_date) = row
                
                try:
                    # Reconstruct the AdapterRecord
                    record = AdapterRecord(
                        source_currency_code=src_curr,
                        quote_currency_code=quote_curr,
                        category=category_name or "UNKNOWN",
                        buying_rate=buying,
                        selling_rate=selling,
                        effective_date=eff_date,
                        effective_date_basis=eff_basis or "unknown",
                        source_publication_key=src_pub_key,
                        unit_multiplier=unit_mult,
                        source_record_key=src_rec_key,
                    )
                    
                    # Compute new fingerprint (without collection_date in hash)
                    new_fingerprint = compute_fingerprint(record, source_id, coll_date)
                    updates.append((new_fingerprint, obs_id))
                    
                except Exception as e:
                    logger.error(f"Error recomputing fingerprint for observation {obs_id}: {e}")
                    errors += 1
            
            # Batch update
            if updates:
                try:
                    cur.executemany(
                        "UPDATE rate_observation SET snapshot_fingerprint = %s WHERE id = %s",
                        updates
                    )
                    conn.commit()
                    updated += len(updates)
                    logger.info(f"Progress: {updated}/{total} observations updated")
                except Exception as e:
                    logger.error(f"Error updating batch: {e}")
                    conn.rollback()
                    errors += len(updates)
        
        logger.info(f"Recomputation complete: {updated} updated, {errors} errors")
        
        # Verify fingerprint version
        cur.execute("""
            SELECT COUNT(*) 
            FROM rate_observation 
            WHERE snapshot_fingerprint IS NOT NULL
        """)
        final_count = cur.fetchone()[0]
        logger.info(f"Final count: {final_count} observations with fingerprints")
        logger.info(f"Current FINGERPRINT_VERSION: {FINGERPRINT_VERSION}")

def main():
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        logger.error("DATABASE_URL environment variable not set")
        sys.exit(1)
    
    logger.info("Connecting to database...")
    conn = psycopg2.connect(database_url)
    
    try:
        logger.info("Starting fingerprint recomputation to v4...")
        recompute_fingerprints(conn)
        logger.info("Done!")
    finally:
        conn.close()

if __name__ == "__main__":
    main()

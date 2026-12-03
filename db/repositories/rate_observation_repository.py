from typing import Optional, Dict, Any
from datetime import date
from db.repositories.base_repository import BaseRepository


class RateObservationRepository(BaseRepository):

    def get_active_observation(
        self, source_id: int, currency_code: str, category: str
    ) -> Optional[Dict[str, Any]]:
        row = self._fetch_one("""
            SELECT id, buying_rate, selling_rate, valid_from, is_fallback
            FROM rate_observation
            WHERE source_id = %s
              AND currency_code = %s
              AND category = %s
              AND valid_until IS NULL
            LIMIT 1
        """, (source_id, currency_code, category))
        if row is None:
            return None
        return dict(zip(
            ['id', 'buying_rate', 'selling_rate', 'valid_from', 'is_fallback'], row
        ))

    def expire_stale_fallback_current(self, source_id: int, fallback_ttl_days: int) -> int:
        return self._execute("""
            UPDATE rate_observation
            SET valid_until = CURRENT_DATE
            WHERE source_id = %s
              AND is_fallback = TRUE
              AND valid_until IS NULL
              AND valid_from < CURRENT_DATE - %s
        """, (source_id, fallback_ttl_days))

    def has_fresh_observation_today(self, source_id: int) -> bool:
        # Always return False — never skip a scrape, catch mid-day updates
        return False

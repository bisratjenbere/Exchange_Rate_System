"""
Smoke tests for pipeline/ingest.py structure.
"""

import inspect
import pytest
from pipeline.ingest import ingest, IngestResult


class TestIngestResultStructure:
    def test_ingest_result_fields(self):
        result = IngestResult()
        assert hasattr(result, 'accepted')
        assert hasattr(result, 'rejected')
        assert hasattr(result, 'duplicates')
        assert hasattr(result, 'errors')
        assert result.accepted == 0
        assert result.rejected == 0
        assert result.duplicates == 0
        assert isinstance(result.errors, list)

    def test_ingest_function_signature(self):
        params = list(inspect.signature(ingest).parameters.keys())
        assert 'conn' in params
        assert 'records' in params
        assert 'source_id' in params
        assert 'run_id' in params

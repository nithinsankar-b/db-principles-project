"""
tests/test_preprocessing.py
============================
Unit tests for QueryPreprocessor.

All tests run without a live database connection; DB-level methods are
exercised through mocking where required.
"""

import pytest
from unittest.mock import MagicMock, patch
from preprocessing import QueryPreprocessor, DB_NAME, DB_HOST, DB_PORT


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_preprocessor(**kwargs):
    """Return a QueryPreprocessor instance with optional overrides."""
    return QueryPreprocessor(**kwargs)


# ---------------------------------------------------------------------------
# format_query
# ---------------------------------------------------------------------------

class TestFormatQuery:
    def test_strips_trailing_semicolon(self):
        pp = make_preprocessor()
        assert pp.format_query("SELECT 1;") == "SELECT 1"

    def test_strips_whitespace(self):
        pp = make_preprocessor()
        assert pp.format_query("  SELECT 1  ") == "SELECT 1"

    def test_no_change_when_clean(self):
        pp = make_preprocessor()
        q = "SELECT * FROM orders"
        assert pp.format_query(q) == q


# ---------------------------------------------------------------------------
# Default connection parameters (sourced from preprocessing constants)
# ---------------------------------------------------------------------------

class TestDefaultParams:
    def test_defaults_match_module_constants(self):
        pp = make_preprocessor()
        assert pp.conn_params["database"] == DB_NAME
        assert pp.conn_params["host"] == DB_HOST
        assert pp.conn_params["port"] == DB_PORT

    def test_custom_params_override_defaults(self):
        pp = make_preprocessor(database="mydb", user="alice", password="secret")
        assert pp.conn_params["database"] == "mydb"
        assert pp.conn_params["user"] == "alice"


# ---------------------------------------------------------------------------
# disconnect
# ---------------------------------------------------------------------------

class TestDisconnect:
    def test_disconnect_closes_connection(self):
        pp = make_preprocessor()
        mock_conn = MagicMock()
        pp.conn = mock_conn
        pp.disconnect()
        mock_conn.close.assert_called_once()
        assert pp.conn is None

    def test_disconnect_when_not_connected_is_safe(self):
        """Calling disconnect() with no active connection must not raise."""
        pp = make_preprocessor()
        pp.conn = None
        pp.disconnect()  # should not raise


# ---------------------------------------------------------------------------
# get_table_stats — fallback path
# ---------------------------------------------------------------------------

class TestGetTableStats:
    def _make_connected(self):
        pp = make_preprocessor()
        pp.conn = MagicMock()
        return pp

    def test_returns_pg_class_values_when_valid(self):
        pp = self._make_connected()
        cur = MagicMock()
        pp.conn.cursor.return_value = cur
        # pg_class returns reltuples=25000, relpages=361
        cur.fetchone.return_value = (25000.0, 361.0)
        t, b = pp.get_table_stats("customer")
        assert t == 25000.0
        assert b == 361.0

    def test_falls_back_when_reltuples_negative(self):
        pp = self._make_connected()
        cur = MagicMock()
        pp.conn.cursor.return_value = cur
        # pg_class returns invalid values → trigger fallback
        cur.fetchone.side_effect = [
            (-1.0, 0.0),   # pg_class result
            (25,),         # COUNT(*) fallback
            (1,),          # pg_relation_size fallback
        ]
        t, b = pp.get_table_stats("nation")
        assert t == 25.0
        assert b == 1.0

    def test_returns_zeros_when_not_connected(self):
        pp = make_preprocessor()
        pp.conn = None
        assert pp.get_table_stats("orders") == (0, 0)

    def test_returns_zeros_on_db_error(self):
        pp = self._make_connected()
        pp.conn.cursor.side_effect = Exception("DB down")
        assert pp.get_table_stats("lineitem") == (0, 0)

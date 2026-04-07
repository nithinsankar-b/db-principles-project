"""
tests/test_annotation.py
=========================
Unit tests for QueryAnnotator.

All database interactions are mocked so the test suite runs fully offline.
Tests cover:
  - annotate_query return structure (dict with 'steps' and 'query')
  - Scan and join node annotation text
  - Node-detail map population
  - Bypass detection for filter constraints
"""

import pytest
from unittest.mock import MagicMock
from annotation import QueryAnnotator


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def pre():
    """Mock QueryPreprocessor preconfigured for offline testing."""
    mock = MagicMock()
    mock.get_pg_settings.return_value = {
        "seq_page_cost": 1.0,
        "random_page_cost": 4.0,
        "cpu_tuple_cost": 0.01,
        "cpu_index_tuple_cost": 0.005,
        "cpu_operator_cost": 0.0025,
        "work_mem": 4096.0 * 1024,
        "parallel_setup_cost": 1000.0,
        "parallel_tuple_cost": 0.1,
        "min_parallel_table_scan_size": 8388608.0,
    }
    mock.get_table_stats.return_value = (15000.0, 361.0)
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value = cur
    mock.get_connection.return_value = conn
    return mock, conn, cur


def _make_annotator(pre_tuple, **kwargs):
    pre, conn, cur = pre_tuple
    return QueryAnnotator(pre, **kwargs), cur


def _seq_scan_plan(relation="customer", cost=511.0, rows=15000):
    return [{"Plan": {
        "Node Type": "Seq Scan",
        "Total Cost": cost,
        "Startup Cost": 0.0,
        "Plan Rows": rows,
        "Plan Width": 24,
        "Relation Name": relation,
    }}]


# ---------------------------------------------------------------------------
# Return-type contract
# ---------------------------------------------------------------------------

class TestAnnotateQueryReturnType:
    def test_returns_dict_with_required_keys(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan()]
        result, qep, node_map = a.annotate_query("SELECT * FROM customer")

        assert isinstance(result, dict), f"annotate_query must return a dict, got {type(result)}: {result}"
        assert "steps" in result, f"Result missing 'steps' key. Full result: {result}"
        assert "query" in result
        assert len(result["steps"]) > 0

    def test_qep_equals_plan(self, pre):
        a, cur = _make_annotator(pre)
        plan = _seq_scan_plan()
        cur.fetchone.side_effect = lambda: [plan]
        _, qep, _ = a.annotate_query("SELECT * FROM customer")
        assert qep == plan

    def test_node_map_is_dict(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan()]
        _, _, node_map = a.annotate_query("SELECT * FROM customer")
        assert isinstance(node_map, dict)


# ---------------------------------------------------------------------------
# Seq Scan annotation content
# ---------------------------------------------------------------------------

class TestSeqScanAnnotation:
    def test_step_by_step_describes_seq_scan(self, pre):
        """step_by_step describes a Seq Scan as a 'full sequential scan'."""
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan()]
        result, _, _ = a.annotate_query("SELECT * FROM customer")
        assert "steps" in result, f"Result missing 'steps' key: {result}"
        steps = result["steps"]
        assert len(steps) > 0
        comb = steps[0]["logic"] + steps[0]["mechanism"] + steps[0]["math"]
        assert ("full sequential scan" in comb.lower()) or ("sequential" in comb.lower())

    def test_step_by_step_mentions_relation(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan(relation="orders")]
        result, _, _ = a.annotate_query("SELECT * FROM orders")
        assert any("orders" in s["title"] or "orders" in s["logic"] for s in result["steps"])

    def test_step_by_step_shows_formula(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan()]
        result, _, _ = a.annotate_query("SELECT * FROM customer")
        assert any("seq_page_cost" in s["math"] for s in result["steps"])

    def test_node_map_populated_for_scan(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_seq_scan_plan()]
        _, _, node_map = a.annotate_query("SELECT * FROM customer")
        assert len(node_map) >= 1


# ---------------------------------------------------------------------------
# Hash Join annotation content
# ---------------------------------------------------------------------------

def _hash_join_plan():
    return [{"Plan": {
        "Node Type": "Hash Join",
        "Total Cost": 600.0,
        "Startup Cost": 0.0,
        "Plan Rows": 15000,
        "Plan Width": 48,
        "Plans": [
            {
                "Node Type": "Seq Scan",
                "Relation Name": "customer",
                "Total Cost": 511.0,
                "Startup Cost": 0.0,
                "Plan Rows": 15000,
                "Plan Width": 24,
            },
            {
                "Node Type": "Hash",
                "Total Cost": 80.0,
                "Startup Cost": 0.0,
                "Plan Rows": 3000,
                "Plan Width": 8,
                "Plans": [{
                    "Node Type": "Seq Scan",
                    "Relation Name": "orders",
                    "Total Cost": 80.0,
                    "Startup Cost": 0.0,
                    "Plan Rows": 3000,
                    "Plan Width": 8,
                }],
            },
        ],
    }}]


class TestHashJoinAnnotation:
    def test_step_mentions_hash_join(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_hash_join_plan()]
        result, _, _ = a.annotate_query(
            "SELECT * FROM customer C, orders O WHERE C.c_custkey = O.o_custkey"
        )
        assert any("Hash Join" in s["title"] for s in result["steps"])

    def test_node_map_has_multiple_entries(self, pre):
        a, cur = _make_annotator(pre)
        cur.fetchone.side_effect = lambda: [_hash_join_plan()]
        _, _, node_map = a.annotate_query(
            "SELECT * FROM customer C, orders O WHERE C.c_custkey = O.o_custkey"
        )
        assert len(node_map) >= 2


# ---------------------------------------------------------------------------
# get_alternative_plan
# ---------------------------------------------------------------------------

class TestGetAlternativePlan:
    def test_returns_plan_on_success(self, pre):
        a, cur = _make_annotator(pre)
        alt = [{"Plan": {"Node Type": "Index Scan", "Total Cost": 50.0}}]
        cur.fetchone.side_effect = lambda: [alt]
        ok, result = a.get_alternative_plan("SELECT 1", ["enable_seqscan"])
        assert ok is True

    def test_returns_false_on_error(self, pre):
        a, cur = _make_annotator(pre)
        cur.execute.side_effect = Exception("connection lost")
        ok, err = a.get_alternative_plan("SELECT 1", ["enable_seqscan"])
        assert ok is False


# ---------------------------------------------------------------------------
# Bypass detection
# ---------------------------------------------------------------------------

class TestBypassDetection:
    def test_no_bypass_when_all_filters(self, pre):
        a, _ = _make_annotator(pre, scan_filter="All", join_filter="All")
        node = {"Node Type": "Seq Scan", "Plans": []}
        assert a._detect_bypass(node) is False

    def test_bypass_when_wrong_scan_type(self, pre):
        a, _ = _make_annotator(pre, scan_filter="Index Scan", join_filter="All")
        node = {"Node Type": "Seq Scan", "Plans": []}
        assert a._detect_bypass(node) is True

    def test_bypass_when_wrong_join_type(self, pre):
        a, _ = _make_annotator(pre, scan_filter="All", join_filter="Hash Join")
        node = {"Node Type": "Nested Loop", "Plans": []}
        assert a._detect_bypass(node) is True

    def test_no_bypass_for_non_scan_non_join_node(self, pre):
        a, _ = _make_annotator(pre, scan_filter="Index Scan", join_filter="Hash Join")
        node = {"Node Type": "Aggregate", "Plans": []}
        assert a._detect_bypass(node) is False
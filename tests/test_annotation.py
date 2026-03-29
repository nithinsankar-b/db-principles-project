import pytest
from unittest.mock import MagicMock, patch
from annotation import QueryAnnotator

@pytest.fixture
def mock_db_conn():
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur

def test_get_qep_success(mock_db_conn):
    """Confirm that the annotator correctly retrieves and parses a valid JSON Query Execution Plan."""
    conn, cur = mock_db_conn
    sample_plan = [{"Plan": {"Node Type": "Seq Scan", "Total Cost": 100.0}}]
    cur.fetchone.return_value = [sample_plan]
    
    annotator = QueryAnnotator(conn)
    success, plan = annotator.get_qep("SELECT * FROM test")
    
    assert success is True
    assert plan == sample_plan
    cur.execute.assert_called_with("EXPLAIN (FORMAT JSON) SELECT * FROM test")

def test_get_qep_failure(mock_db_conn):
    """Verify that database errors during EXPLAIN are gracefully handled and the transaction is rolled back."""
    conn, cur = mock_db_conn
    cur.execute.side_effect = Exception("DB Error")
    
    annotator = QueryAnnotator(conn)
    success, error = annotator.get_qep("SELECT * FROM test")
    
    assert success is False
    assert "DB Error" in error
    conn.rollback.assert_called_once()

def test_annotate_query_with_mock_data(mock_db_conn):
    """Check if the multi-view annotation correctly separates Step-by-Step flow from AQP analysis."""
    conn, cur = mock_db_conn
    sample_plan = [{
        "Plan": {
            "Node Type": "Seq Scan",
            "Total Cost": 50.0,
            "Relation Name": "customer"
        }
    }]
    cur.fetchone.return_value = [sample_plan]
    
    annotator = QueryAnnotator(conn)
    result, qep, node_details_map = annotator.annotate_query("SELECT * FROM customer")
    
    assert isinstance(result, dict)
    assert "Step 1: Seq Scan" in result["step_by_step"]
    assert "Sequential scan" in result["step_by_step"]
    assert "customer" in result["step_by_step"]
    assert qep == sample_plan

    # New format checks
    assert isinstance(node_details_map, dict)
    assert len(node_details_map) == 1
    details_text = next(iter(node_details_map.values()))
    assert "Step 1: Seq Scan" in details_text
    assert "Relation: customer" in details_text
    assert "Total Cost: 50.0" in details_text

def test_annotate_query_with_join_aqp(mock_db_conn):
    """Verify that Join operations correctly generate multi-alternative AQP insights with master header."""
    conn, cur = mock_db_conn
    
    main_plan = [{
        "Plan": {
            "Node Type": "Hash Join",
            "Total Cost": 100.0,
            "Relation Name": "orders",
            "Plans": [
                {"Node Type": "Seq Scan", "Relation Name": "customer", "Total Cost": 10.0},
                {"Node Type": "Seq Scan", "Relation Name": "orders", "Total Cost": 20.0}
            ]
        }
    }]
    
    alt_scan_plan = [{"Plan": {"Node Type": "Index Scan", "Total Cost": 150.0, "Index Name": "idx"}}]
    alt_merge_plan = [{"Plan": {"Node Type": "Merge Join", "Total Cost": 300.0, "Relation Name": "orders"}}]
    alt_nl_plan = [{"Plan": {"Node Type": "Nested Loop", "Total Cost": 500.0, "Relation Name": "orders"}}]
    
    # Returns: [main_qep, aqp_scan_cust, aqp_scan_ord, aqp_join_merge, aqp_join_nl]
    cur.fetchone.side_effect = [[main_plan], [alt_scan_plan], [alt_scan_plan], [alt_merge_plan], [alt_nl_plan]]
    
    annotator = QueryAnnotator(conn)
    result, qep, node_details_map = annotator.annotate_query(
        "SELECT * FROM customer C, orders O WHERE C.id = O.cid"
    )
    
    assert "Step 3: Hash Join" in result["step_by_step"]
    assert "--- Cost & Alternative Query Plan (AQP) Analysis ---" in result["aqp_analysis"]
    assert "Step 3 Join on orders comparison:" in result["aqp_analysis"]
    assert "Alternative: Merge Join (Cost: 300.00)" in result["aqp_analysis"]
    assert "3.0x more efficient" in result["aqp_analysis"]
    assert "Step 1 Scan on customer comparison:" in result["aqp_analysis"]

    # New format checks
    assert isinstance(node_details_map, dict)
    assert len(node_details_map) == 3

    joined_details = "\n\n".join(node_details_map.values())
    assert "Step 3: Hash Join" in joined_details
    assert "--- Explanation ---" in joined_details
    assert "--- AQP Comparison ---" in joined_details
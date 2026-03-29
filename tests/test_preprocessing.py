import pytest
from preprocessing import QueryPreprocessor

def test_format_query():
    """Verify that query formatting correctly removes trailing semicolons and extra whitespace."""
    preprocessor = QueryPreprocessor()
    
    # Test trailing semicolon removal
    assert preprocessor.format_query("SELECT * FROM table;") == "SELECT * FROM table"
    
    # Test leading/trailing whitespace removal
    assert preprocessor.format_query("  SELECT * FROM table  ") == "SELECT * FROM table"
    
    # Test no semicolon
    assert preprocessor.format_query("SELECT * FROM table") == "SELECT * FROM table"

def test_connection_params_default():
    """Ensure that the default database connection parameters are correctly initialized from config."""
    preprocessor = QueryPreprocessor()
    assert preprocessor.conn_params["host"] is not None
    assert "database" in preprocessor.conn_params

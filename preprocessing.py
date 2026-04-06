"""
preprocessing.py
================
Database connectivity and query execution layer for the PostgreSQL
Query Comprehension Engine.

Handles connection management, query formatting, raw data retrieval,
EXPLAIN plan execution, and table/cost-parameter statistics fetching.
"""

import psycopg2

# ---------------------------------------------------------------------------
# Default connection parameters (edit these to match your local setup)
# ---------------------------------------------------------------------------
DB_NAME = "TPC-H"
DB_USER = "postgres"
DB_PASS = "postgres"
DB_HOST = "localhost"
DB_PORT = "5432"


class QueryPreprocessor:
    """Manages a persistent psycopg2 connection and exposes helper methods
    used by both the annotator and the application logic layer."""

    def __init__(
        self,
        host: str = DB_HOST,
        port: str = DB_PORT,
        database: str = DB_NAME,
        user: str = DB_USER,
        password: str = DB_PASS,
    ):
        self.conn_params = {
            "host": host,
            "port": port,
            "database": database,
            "user": user,
            "password": password,
        }
        self.conn = None

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> tuple[bool, str]:
        """Open a connection to PostgreSQL. Returns (success, message)."""
        print(f"[DB] Connecting to {self.conn_params['database']} as {self.conn_params['user']}...")
        try:
            self.conn = psycopg2.connect(**self.conn_params)
            print("[DB] Connected successfully.")
            return True, "Connected successfully."
        except Exception as exc:
            print(f"[DB] Connection failed: {exc}")
            return False, f"Connection failed: {exc}"

    def disconnect(self) -> None:
        """Close the active connection, if any."""
        if self.conn:
            print("[DB] Disconnecting from database.")
            self.conn.close()
            self.conn = None

    def get_connection(self):
        """Return the raw psycopg2 connection object."""
        return self.conn

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    def format_query(self, query: str) -> str:
        """Strip whitespace and trailing semicolons from a SQL string."""
        q = query.strip()
        if q.endswith(";"):
            q = q[:-1]
        return q

    def get_actual_results(self, query: str) -> tuple[bool, object]:
        """Execute *query* and return (True, (columns, rows)) or (False, error_str)."""
        if not self.conn:
            return False, "Not connected to database."
        try:
            cur = self.conn.cursor()
            # Safety for large datasets like TPC-H: append LIMIT 100 if no LIMIT is present
            q_lim = query
            if "limit" not in query.lower():
                q_lim += " LIMIT 100"
            
            print(f"[DB] Executing real query to fetch data (capped at 100 rows for safety)...")
            cur.execute(q_lim)
            columns = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
            cur.close()
            return True, (columns, rows)
        except Exception as exc:
            print(f"[DB] Execution error: {exc}")
            return False, str(exc)

    def get_execution_stats(self, query: str) -> tuple[bool, object]:
        """Run EXPLAIN ANALYZE (JSON) and return (True, plan) or (False, error_str)."""
        if not self.conn:
            return False, "Not connected."
        try:
            cur = self.conn.cursor()
            print("[DB] Running EXPLAIN ANALYZE for statistics...")
            cur.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}")
            stats = cur.fetchone()[0]
            cur.close()
            return True, stats
        except Exception as exc:
            print(f"[DB] Analysis error: {exc}")
            return False, str(exc)

    # ------------------------------------------------------------------
    # PostgreSQL statistics helpers
    # ------------------------------------------------------------------

    def get_pg_settings(self) -> dict:
        """Fetch PostgreSQL cost parameters (seq_page_cost, cpu_tuple_cost, etc.)
        from pg_settings and return them as a float-valued dictionary."""
        if not self.conn:
            return {}
        try:
            cur = self.conn.cursor()
            params = [
                "cpu_tuple_cost",
                "cpu_index_tuple_cost",
                "cpu_operator_cost",
                "seq_page_cost",
                "random_page_cost",
                "parallel_setup_cost",
                "parallel_tuple_cost",
                "min_parallel_table_scan_size",
                "work_mem",
            ]
            results = {}
            for p in params:
                cur.execute(f"SELECT setting FROM pg_settings WHERE name = '{p}'")
                res = cur.fetchone()
                results[p] = float(res[0]) if res else 0.01
            cur.close()
            return results
        except Exception as exc:
            print(f"[DB] Error fetching pg_settings: {exc}")
            return {}

    def get_column_correlation(self, table_name: str, column_name: str) -> float:
        """Fetch the 'correlation' statistic for *column_name* in *table_name* 
        from pg_stats. Returns 1.0 (perfect clustering) if not found, 
        representing the default PK/serial behavior.
        """
        if not self.conn:
            return 1.0
        try:
            cur = self.conn.cursor()
            # Clean identifiers for the SQL query
            clean_table = table_name.replace('"', "").split(".")[-1]
            clean_column = column_name.replace('"', "").split(".")[-1]
            
            cur.execute(
                f"SELECT correlation FROM pg_stats "
                f"WHERE tablename = '{clean_table}' AND attname = '{clean_column}'"
            )
            res = cur.fetchone()
            cur.close()
            # Correlation can be None for very small tables or those not yet analyzed
            return float(res[0]) if res and res[0] is not None else 1.0
        except Exception as exc:
            print(f"[DB] Error fetching correlation for {table_name}.{column_name}: {exc}")
            return 1.0

    def get_index_info(self, index_name: str) -> tuple[str, str]:
        """Fetch index type (B-Tree, etc.) and column definition for *index_name*.
        Returns (index_type, column_list_str) or ('B-Tree', 'unknown keys').
        """
        if not self.conn:
            return "B-Tree", "unknown keys"
        try:
            cur = self.conn.cursor()
            clean = index_name.replace('"', "").split(".")[-1]
            # Fetch index definition from pg_indexes
            cur.execute(
                f"SELECT indexdef FROM pg_indexes WHERE indexname = '{clean}'"
            )
            res = cur.fetchone()
            cur.close()
            if res:
                # Example indexdef: 'CREATE UNIQUE INDEX customer_pkey ON public.customer USING btree (c_custkey)'
                idef = res[0]
                # Extract type after USING
                itype = "B-Tree"
                if "USING btree" in idef.lower(): itype = "B-Tree"
                elif "USING hash" in idef.lower(): itype = "Hash"
                elif "USING gist" in idef.lower(): itype = "GiST"
                elif "USING gin" in idef.lower(): itype = "GIN"
                
                # Extract columns between parentheses
                import re
                match = re.search(r"\((.*)\)$", idef)
                icol = match.group(1) if match else "unknown keys"
                return itype, icol
            return "B-Tree", "unknown keys"
        except Exception as exc:
            print(f"[DB] Error fetching index info for {index_name}: {exc}")
            return "B-Tree", "unknown keys"

    def get_table_stats(self, table_name: str) -> tuple[float, float]:
        """Return (reltuples, relpages) for *table_name* from pg_class.

        If pg_class holds stale/invalid values (reltuples ≤ 0 or relpages ≤ 0),
        falls back to a live COUNT(*) and pg_relation_size() query so that even
        tiny or freshly-created tables report sensible block/tuple counts.
        """
        if not self.conn:
            return (0, 0)
        try:
            cur = self.conn.cursor()
            clean = table_name.replace('"', "").split(".")[-1]
            cur.execute(
                f"SELECT reltuples, relpages FROM pg_class WHERE relname = '{clean}'"
            )
            res = cur.fetchone()
            if res:
                t_r, b_r = float(res[0]), float(res[1])
                # pg_class stores -1 for unanalyzed tables and 0 for newly-created ones.
                if t_r <= 0 or b_r <= 0:
                    cur.execute(f'SELECT COUNT(*) FROM "{clean}"')
                    t_r = float(cur.fetchone()[0])
                    cur.execute(
                        f"SELECT CEIL(pg_relation_size('{clean}'::regclass) / 8192.0)"
                    )
                    b_r = float(cur.fetchone()[0])
            else:
                t_r, b_r = 0, 0
            cur.close()
            return t_r, b_r
        except Exception as exc:
            print(f"[DB] Error fetching stats for {table_name}: {exc}")
            return (0, 0)

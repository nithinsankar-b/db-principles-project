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
            print("[DB] Executing real query to fetch data...")
            cur.execute(query)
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

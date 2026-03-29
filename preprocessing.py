import psycopg2
import config

class QueryPreprocessor:
    def __init__(self, host=config.DB_HOST, port=config.DB_PORT, database=config.DB_NAME, user=config.DB_USER, password=config.DB_PASS):
        self.conn_params = {
            "host": host,
            "port": port,
            "database": database,
            "user": user,
            "password": password
        }
        self.conn = None

    def connect(self):
        print(f"[DB] Connecting to {self.conn_params['database']} as {self.conn_params['user']}...")
        try:
            self.conn = psycopg2.connect(**self.conn_params)
            print("[DB] Connected successfully.")
            return True, "Connected successfully."
        except Exception as e:
            print(f"[DB] Connection failed: {e}")
            return False, f"Connection failed: {e}"

    def disconnect(self):
        if self.conn:
            print("[DB] Disconnecting from database.")
            self.conn.close()

    def get_actual_results(self, query):
        if not self.conn:
            return False, "Not connected to database."
        try:
            cur = self.conn.cursor()
            print(f"[DB] Executing real query to fetch data...")
            cur.execute(query)
            columns = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
            cur.close()
            return True, (columns, rows)
        except Exception as e:
            print(f"[DB] Execution error: {e}")
            return False, str(e)

    def get_execution_stats(self, query):
        if not self.conn:
            return False, "Not connected."
        try:
            cur = self.conn.cursor()
            print("[DB] Running EXPLAIN ANALYZE for statistics...")
            cur.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}")
            stats = cur.fetchone()[0]
            cur.close()
            return True, stats
        except Exception as e:
            print(f"[DB] Analysis error: {e}")
            return False, str(e)

    def get_connection(self):
        return self.conn

    def format_query(self, query):
        """Clean up the query string by removing trailing spaces and semi-colons."""
        q = query.strip()
        if q.endswith(';'):
            q = q[:-1]
        return q

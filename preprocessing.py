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
        try:
            self.conn = psycopg2.connect(**self.conn_params)
            return True, "Connected successfully."
        except Exception as e:
            return False, f"Connection failed: {e}"

    def disconnect(self):
        if self.conn:
            self.conn.close()

    def get_connection(self):
        return self.conn

    def format_query(self, query):
        """Clean up the query string by removing trailing spaces and semi-colons."""
        q = query.strip()
        if q.endswith(';'):
            q = q[:-1]
        return q

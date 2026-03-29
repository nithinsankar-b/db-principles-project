import json

def category_match(node_type, category):
    """Helper to check if a Node Type falls into a particular categorical group."""
    if category == 'Scan':
        return 'Scan' in node_type
    if category == 'Join':
        return 'Join' in node_type or node_type == 'Nested Loop'
    return False

class QueryAnnotator:
    def __init__(self, db_conn):
        self.conn = db_conn

    def get_qep(self, query):
        if not self.conn:
            return False, "Not connected to the database"
        
        try:
            cur = self.conn.cursor()
            cur.execute(f"EXPLAIN (FORMAT JSON) {query}")
            plan = cur.fetchone()[0]
            cur.close()
            return True, plan
        except Exception as e:
            if self.conn:
                self.conn.rollback()
            return False, str(e)

    def get_alternative_plan(self, query, disable_flags):
        """Run EXPLAIN with specific configurations disabled to find alternative costs."""
        if not self.conn:
            return False, "Not connected"
        try:
            cur = self.conn.cursor()
            
            # Disable specific operators
            for flag in disable_flags:
                cur.execute(f"SET {flag} = off;")
            
            cur.execute(f"EXPLAIN (FORMAT JSON) {query}")
            plan = cur.fetchone()[0]
            
            # Reset configurations back to on
            for flag in disable_flags:
                cur.execute(f"SET {flag} = on;")
            
            cur.close()
            return True, plan
        except Exception as e:
            if self.conn:
                self.conn.rollback()
            return False, str(e)
            
    def extract_nodes(self, plan_tree, node_type_category):
        nodes = []
        def traverse(node):
            if category_match(node['Node Type'], node_type_category):
                nodes.append(node)
            if 'Plans' in node:
                for child in node['Plans']:
                    traverse(child)
        traverse(plan_tree[0]['Plan'])
        return nodes

    def annotate_query(self, query):
        success, qep = self.get_qep(query)
        if not success:
            return f"Error getting QEP: {qep}", None

        annotations = []
        root_node = qep[0]['Plan']
        
        scans = self.extract_nodes(qep, 'Scan')
        joins = self.extract_nodes(qep, 'Join')

        cost_original = root_node['Total Cost']
        
        # Scans Analysis
        scan_types = {node['Node Type'] for node in scans}
        if "Seq Scan" in scan_types:
             annotations.append("Tables are read using sequential scan.\\nThis is likely because no index is created on the queried columns or it is cheaper to scan sequentially than use index access for large portions of table.")
        if "Index Scan" in scan_types or "Index Only Scan" in scan_types:
             annotations.append("Index scan is used to look up rows rapidly based on index conditions.")
        if "Bitmap Heap Scan" in scan_types:
             annotations.append("Tables are read using a Bitmap Heap Scan combined with Bitmap Index Scan to filter multiple blocks before fetching them.")
        
        # Joins Analysis
        join_types = {node['Node Type'] for node in joins}
        for jtype in join_types:
            if jtype == "Hash Join":
                alt_nl_success, alt_plan_nl = self.get_alternative_plan(query, ['enable_hashjoin', 'enable_mergejoin'])
                alt_mj_success, alt_plan_mj = self.get_alternative_plan(query, ['enable_hashjoin', 'enable_nestloop'])
                
                nl_str, mj_str = "", ""
                
                if alt_nl_success:
                    cost_nl = alt_plan_nl[0]['Plan']['Total Cost']
                    if cost_nl > cost_original:
                        nl_str = f"NL joins increase the estimated cost by {(cost_nl/cost_original):.2f} times"
                if alt_mj_success:
                    cost_mj = alt_plan_mj[0]['Plan']['Total Cost']
                    if cost_mj > cost_original:
                        mj_str = f"merge join increases the estimated cost by {(cost_mj/cost_original):.2f} times"
                        
                reasons = [r for r in [nl_str, mj_str] if r]
                res_str = " and ".join(reasons) if reasons else "it provides the most optimal execution cost"
                
                annotations.append(f"This join is implemented using hash join operator as {res_str}.")
            
            elif jtype == "Nested Loop":
                alt_hj_success, alt_plan_hj = self.get_alternative_plan(query, ['enable_nestloop', 'enable_mergejoin'])
                alt_mj_success, alt_plan_mj = self.get_alternative_plan(query, ['enable_nestloop', 'enable_hashjoin'])
                
                hj_str, mj_str = "", ""
                
                if alt_hj_success:
                    cost_hj = alt_plan_hj[0]['Plan']['Total Cost']
                    if cost_hj > cost_original:
                        hj_str = f"hash join increases the estimated cost by {(cost_hj/cost_original):.2f} times"
                if alt_mj_success:
                    cost_mj = alt_plan_mj[0]['Plan']['Total Cost']
                    if cost_mj > cost_original:
                        mj_str = f"merge join increases the estimated cost by {(cost_mj/cost_original):.2f} times"
                        
                reasons = [r for r in [hj_str, mj_str] if r]
                res_str = " and ".join(reasons) if reasons else "it provides the most optimal execution cost for nested rows loops"
                
                annotations.append(f"This join is implemented using nested loop operator as {res_str}.")
                
            elif jtype == "Merge Join":
                alt_hj_success, alt_plan_hj = self.get_alternative_plan(query, ['enable_mergejoin', 'enable_nestloop'])
                alt_nl_success, alt_plan_nl = self.get_alternative_plan(query, ['enable_mergejoin', 'enable_hashjoin'])
                
                hj_str, nl_str = "", ""
                
                if alt_hj_success:
                    cost_hj = alt_plan_hj[0]['Plan']['Total Cost']
                    if cost_hj > cost_original:
                        hj_str = f"hash join increases the estimated cost by {(cost_hj/cost_original):.2f} times"
                if alt_nl_success:
                    cost_nl = alt_plan_nl[0]['Plan']['Total Cost']
                    if cost_nl > cost_original:
                        nl_str = f"NL joins increase the estimated cost by {(cost_nl/cost_original):.2f} times"
                        
                reasons = [r for r in [hj_str, nl_str] if r]
                res_str = " and ".join(reasons) if reasons else "it provides the most optimal execution cost for sorted relations"
                
                annotations.append(f"This join is implemented using merge join operator as {res_str}.")

        final_annotation = query + "\\n\\n/*\\n==== Query Execution Annotations ====\\n" + "\\n".join(annotations) + "\\n=======================================\\n*/"
        
        return final_annotation, qep

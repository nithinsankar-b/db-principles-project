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
        print(f"\n[Annotator] Starting annotation for query: {query[:50]}...")
        success, qep = self.get_qep(query)
        if not success:
            print(f"[Annotator] Error: Failed to get QEP. {qep}")
            return f"Error getting QEP: {qep}", None

        print("[Annotator] QEP retrieved successfully. Analyzing nodes...")
        annotations = []
        root_node = qep[0]['Plan']
        
        scans = self.extract_nodes(qep, 'Scan')
        joins = self.extract_nodes(qep, 'Join')
        print(f"[Annotator] Found {len(scans)} scan nodes and {len(joins)} join nodes.")

        cost_original = root_node['Total Cost']
        print(f"[Annotator] Base plan cost: {cost_original:.2f}")
        
        # Scans Analysis
        scan_types = {node['Node Type'] for node in scans}
        print(f"[Annotator] Scan types present: {scan_types}")
        if "Seq Scan" in scan_types:
             annotations.append("SCAN OPERATION:\n   - Tables are read using a Sequential Scan.\n   - Reason: Likely due to missing indexes or high data volume rendering a full scan more efficient.")
        if "Index Scan" in scan_types or "Index Only Scan" in scan_types:
             annotations.append("SCAN OPERATION:\n   - Index Scan is utilized for high-speed row retrieval based on index conditions.")
        if "Bitmap Heap Scan" in scan_types:
             annotations.append("SCAN OPERATION:\n   - Bitmap Heap Scan is employed, pre-filtering blocks via Index Scan for optimized fetching.")
        
        # Joins Analysis
        join_types = {node['Node Type'] for node in joins}
        print(f"[Annotator] Join types present: {join_types}")
        for jtype in join_types:
            if jtype == "Hash Join":
                print("[Annotator] Analyzing alternatives for Hash Join...")
                alt_nl_success, alt_plan_nl = self.get_alternative_plan(query, ['enable_hashjoin', 'enable_mergejoin'])
                alt_mj_success, alt_plan_mj = self.get_alternative_plan(query, ['enable_hashjoin', 'enable_nestloop'])
                
                reasons = []
                if alt_nl_success:
                    cost_nl = alt_plan_nl[0]['Plan']['Total Cost']
                    print(f"  - Alt (Nested Loop) cost: {cost_nl:.2f}")
                    if cost_nl > cost_original:
                        reasons.append(f"Nested Loop cost is {(cost_nl/cost_original):.2f}x higher")
                if alt_mj_success:
                    cost_mj = alt_plan_mj[0]['Plan']['Total Cost']
                    print(f"  - Alt (Merge Join) cost: {cost_mj:.2f}")
                    if cost_mj > cost_original:
                        reasons.append(f"Merge Join cost is {(cost_mj/cost_original):.2f}x higher")
                        
                res_str = "\n     * " + "\n     * ".join(reasons) if reasons else "\n     * It provides the most optimal execution cost."
                annotations.append(f"JOIN OPERATION:\n   - Method: Hash Join\n   - Reason: {res_str}")
            
            elif jtype == "Nested Loop":
                print("[Annotator] Analyzing alternatives for Nested Loop...")
                alt_hj_success, alt_plan_hj = self.get_alternative_plan(query, ['enable_nestloop', 'enable_mergejoin'])
                alt_mj_success, alt_plan_mj = self.get_alternative_plan(query, ['enable_nestloop', 'enable_hashjoin'])
                
                reasons = []
                if alt_hj_success:
                    cost_hj = alt_plan_hj[0]['Plan']['Total Cost']
                    print(f"  - Alt (Hash Join) cost: {cost_hj:.2f}")
                    if cost_hj > cost_original:
                        reasons.append(f"Hash Join cost is {(cost_hj/cost_original):.2f}x higher")
                if alt_mj_success:
                    cost_mj = alt_plan_mj[0]['Plan']['Total Cost']
                    print(f"  - Alt (Merge Join) cost: {cost_mj:.2f}")
                    if cost_mj > cost_original:
                        reasons.append(f"Merge Join cost is {(cost_mj/cost_original):.2f}x higher")
                        
                res_str = "\n     * " + "\n     * ".join(reasons) if reasons else "\n     * It provides the most optimal execution cost for these datasets."
                annotations.append(f"JOIN OPERATION:\n   - Method: Nested Loop\n   - Reason: {res_str}")
                
            elif jtype == "Merge Join":
                print("[Annotator] Analyzing alternatives for Merge Join...")
                alt_hj_success, alt_plan_hj = self.get_alternative_plan(query, ['enable_mergejoin', 'enable_nestloop'])
                alt_nl_success, alt_plan_nl = self.get_alternative_plan(query, ['enable_mergejoin', 'enable_hashjoin'])
                
                reasons = []
                if alt_hj_success:
                    cost_hj = alt_plan_hj[0]['Plan']['Total Cost']
                    print(f"  - Alt (Hash Join) cost: {cost_hj:.2f}")
                    if cost_hj > cost_original:
                        reasons.append(f"Hash Join cost is {(cost_hj/cost_original):.2f}x higher")
                if alt_nl_success:
                    cost_nl = alt_plan_nl[0]['Plan']['Total Cost']
                    print(f"  - Alt (Nested Loop) cost: {cost_nl:.2f}")
                    if cost_nl > cost_original:
                        reasons.append(f"Nested Loop cost is {(cost_nl/cost_original):.2f}x higher")
                        
                res_str = "\n     * " + "\n     * ".join(reasons) if reasons else "\n     * It provides the most optimal execution cost for sorted relations."
                annotations.append(f"JOIN OPERATION:\n   - Method: Merge Join\n   - Reason: {res_str}")

        print("[Annotator] Annotation complete.")
        header = "/*\n" + "="*40 + "\n   QUERY EXECUTION ANNOTATIONS\n" + "="*40 + "\n"
        footer = "\n" + "="*40 + "\n*/"
        final_annotation = query + "\n\n" + header + "\n\n".join(annotations) + footer
        
        return final_annotation, qep

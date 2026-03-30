import json

JOIN_PLANNER_FLAGS = {
    'Hash Join': 'enable_hashjoin',
    'Nested Loop': 'enable_nestloop',
    'Merge Join': 'enable_mergejoin',
}

SCAN_PLANNER_FLAGS = {
    'Seq Scan': 'enable_seqscan',
    'Index Scan': 'enable_indexscan',
    'Index Only Scan': 'enable_indexonlyscan',
    'Bitmap Heap Scan': 'enable_bitmapscan',
}

def category_match(node_type, category):
    """Helper to check if a Node Type falls into a particular categorical group."""
    if category == 'Scan':
        return 'Scan' in node_type
    if category == 'Join':
        return 'Join' in node_type or node_type == 'Nested Loop'
    return False

class QueryAnnotator:
    def __init__(self, db_conn, join_filter='All', scan_filter='All'):
        self.conn = db_conn
        self.join_filter = join_filter or 'All'
        self.scan_filter = scan_filter or 'All'
        self.base_disable_flags = self._build_base_disable_flags()
        self.runtime_warnings = []

    def _build_base_disable_flags(self):
        disable_flags = []

        if self.join_filter != 'All' and self.join_filter in JOIN_PLANNER_FLAGS:
            allowed = JOIN_PLANNER_FLAGS[self.join_filter]
            for _, flag in JOIN_PLANNER_FLAGS.items():
                if flag != allowed:
                    disable_flags.append(flag)

        if self.scan_filter != 'All' and self.scan_filter in SCAN_PLANNER_FLAGS:
            allowed = SCAN_PLANNER_FLAGS[self.scan_filter]
            for _, flag in SCAN_PLANNER_FLAGS.items():
                if flag != allowed:
                    disable_flags.append(flag)

        return sorted(set(disable_flags))

    def _run_explain_with_flags(self, query, disable_flags):
        if not self.conn:
            return False, 'Not connected'

        try:
            cur = self.conn.cursor()
            effective_flags = sorted(set(disable_flags))

            for flag in effective_flags:
                cur.execute(f"SET {flag} = off;")

            cur.execute(f"EXPLAIN (FORMAT JSON) {query}")
            plan = cur.fetchone()[0]

            for flag in effective_flags:
                cur.execute(f"SET {flag} = on;")

            cur.close()
            return True, plan
        except Exception as e:
            if self.conn:
                self.conn.rollback()
            return False, str(e)

    def get_qep(self, query):
        if not self.conn:
            return False, "Not connected to the database"

        success, plan_or_error = self._run_explain_with_flags(query, self.base_disable_flags)
        if success:
            return True, plan_or_error

        if self.base_disable_flags:
            self.runtime_warnings.append(
                "Selected join/scan filter could not produce a valid constrained plan. Fell back to planner defaults for this query."
            )
            return self._run_explain_with_flags(query, [])

        return False, plan_or_error

    def get_alternative_plan(self, query, disable_flags):
        """Run EXPLAIN with specific configurations disabled to find alternative costs."""
        combined_flags = list(self.base_disable_flags) + list(disable_flags or [])
        return self._run_explain_with_flags(query, combined_flags)
    
    def attach_node_ids(self, root_node):
        """Attach stable UI ids to every node so tree rows and canvas nodes can refer to the same plan node."""
        counter = {"value": 1}

        def walk(node):
            node["_ui_node_id"] = f"node_{counter['value']}"
            counter["value"] += 1
            for child in node.get("Plans", []):
                walk(child)
        walk(root_node)


    def format_node_details(self, node, step_num, step_desc, aqp_desc):
        """Central place to control what is shown in the Node Details panel."""
        lines = []

        node_type = node.get("Node Type", "Unknown")
        lines.append(f"Step {step_num}: {node_type}")

        if node.get("Relation Name"):
            lines.append(f"Relation: {node.get('Relation Name')}")
        if node.get("Alias") and node.get("Alias") != node.get("Relation Name"):
            lines.append(f"Alias: {node.get('Alias')}")
        if node.get("Index Name"):
            lines.append(f"Index: {node.get('Index Name')}")

        lines.append(f"Total Cost: {node.get('Total Cost', 'N/A')}")
        lines.append(f"Estimated Rows: {node.get('Plan Rows', 'N/A')}")

        if node.get("Filter"):
            lines.append(f"Filter: {node.get('Filter')}")
        if node.get("Index Cond"):
            lines.append(f"Index Cond: {node.get('Index Cond')}")
        if node.get("Hash Cond"):
            lines.append(f"Hash Cond: {node.get('Hash Cond')}")
        if node.get("Merge Cond"):
            lines.append(f"Merge Cond: {node.get('Merge Cond')}")
        if node.get("Join Filter"):
            lines.append(f"Join Filter: {node.get('Join Filter')}")
        if node.get("Sort Key"):
            lines.append(f"Sort Key: {', '.join(node.get('Sort Key', []))}")
        if node.get("Group Key"):
            lines.append(f"Group Key: {', '.join(node.get('Group Key', []))}")

        lines.append("")
        lines.append("--- Explanation ---")
        lines.append(step_desc)

        if aqp_desc:
            lines.append("")
            lines.append("--- AQP Comparison ---")
            lines.append(aqp_desc)

        return "\n".join(lines)
            
    def get_step_description(self, node, step_num, query):
        """Generates detailed natural language descriptions and AQP insights for a QEP node."""
        node_type = node.get('Node Type', 'Unknown')
        relation = node.get('Relation Name', 'intermediate results')
        alias = f" (aliased as {node.get('Alias')})" if node.get('Alias') and node.get('Alias') != node.get('Relation Name') else ""
        cost_orig = node.get('Total Cost', 0)
        
        step_description = f"Step {step_num}: {node_type}"
        step_details = []
        aqp_details = []

        if 'Scan' in node_type:
            if node_type == 'Seq Scan':
                step_details.append(f"Sequential scan on table '{relation}'{alias}.")
                step_details.append("Reads every row in the table from disk/memory to find matches.")
                if 'Filter' in node:
                    step_details.append(f"Filter condition: {node['Filter']}.")
                
                # AQP for Scan: Try disabling Seq Scan to see if an Index or Bitmap scan is faster
                if self.scan_filter == 'All':
                    alt_idx_success, alt_plan_idx = self.get_alternative_plan(query, ['enable_seqscan'])
                    if alt_idx_success:
                        alt_node = self._find_node_by_type(alt_plan_idx[0]['Plan'], ['Index Scan', 'Index Only Scan', 'Bitmap Heap Scan'])
                        if alt_node:
                            cost_alt = alt_node['Total Cost']
                            aqp_entry = [f"Step {step_num} Scan on {relation} comparison:"]
                            aqp_entry.append(f"   - Selected: Seq Scan (Cost: {cost_orig:.2f})")
                            aqp_entry.append(f"   - Alternative: {alt_node['Node Type']} (Cost: {cost_alt:.2f})")
                            
                            if cost_alt > cost_orig:
                                aqp_entry.append(f"   - Reasoning: Seq Scan is faster as it is {cost_alt - cost_orig:.2f} units cheaper than the {alt_node['Node Type']}.")
                            else:
                                aqp_entry.append(f"   - Insight: Even though {alt_node['Node Type']} appeared slightly cheaper during 'What-If' test, the planner opted for Seq Scan due to physical storage benefits (sequential access).")
                            aqp_details.append("\n".join(aqp_entry))

            elif node_type == 'Index Scan' or node_type == 'Index Only Scan':
                index_name = node.get('Index Name', 'an index')
                step_details.append(f"Uses index '{index_name}' to locate rows in '{relation}'{alias}.")
                step_details.append(f"Condition: {node.get('Index Cond', 'Match conditions')}.")
            elif node_type == 'Bitmap Heap Scan':
                step_details.append(f"Fetches rows from '{relation}' using a previously created bitmap.")

        elif 'Join' in node_type or node_type == 'Nested Loop':
            step_details.append(f"Joins two datasets using the {node_type} algorithm.")
            if node_type == 'Hash Join':
                step_details.append("Builds a 'hash table' from the smaller input for fast row lookups.")
                if 'Hash Cond' in node:
                    step_details.append(f"Join Condition: {node['Hash Cond']}.")
                
                self._add_multi_join_aqp(aqp_details, query, node, step_num, relation)

            elif node_type == 'Nested Loop':
                step_details.append("Iterates through the outer table, searching for matches in the inner table for each row.")
                if 'Join Filter' in node:
                    step_details.append(f"Join Condition: {node['Join Filter']}.")
                
                self._add_multi_join_aqp(aqp_details, query, node, step_num, relation)

            elif node_type == 'Merge Join':
                step_details.append("Combines two sorted data streams by walking through them in parallel.")
                if 'Merge Cond' in node:
                    step_details.append(f"Join Condition: {node['Merge Cond']}.")
                
                self._add_multi_join_aqp(aqp_details, query, node, step_num, relation)

        elif node_type == 'Sort':
            keys = ", ".join(node.get('Sort Key', []))
            step_details.append(f"Sorts intermediate results by: {keys}.")
            step_details.append(f"Method: {node.get('Sort Method', 'Internal/External Sort')}.")

        elif node_type == 'Aggregate':
            strategy = node.get('Strategy', 'Aggregate')
            step_details.append(f"Performs a {strategy} operation (grouping or calculating sums/counts).")
            if 'Group Key' in node:
                step_details.append(f"Grouping by: {', '.join(node['Group Key'])}.")

        elif node_type == 'Limit':
            step_details.append(f"Limits output to {node.get('Plan Rows')} rows.")

        else:
            step_details.append(f"Execution of {node_type} operation.")

        step_out = f"{step_description}\n" + "\n".join([f"   - {d}" for d in step_details])
        aqp_out = "\n".join(aqp_details) if aqp_details else ""
        
        return step_out, aqp_out

    def _add_multi_join_aqp(self, aqp_list, query, node, step_num, relation):
        """Tests multiple join alternatives and provides a structured comparison."""
        if self.join_filter != 'All':
            return

        cost_orig = node['Total Cost']
        current_type = node['Node Type']
        aqp_entry = [f"Step {step_num} Join on {relation} comparison:"]
        aqp_entry.append(f"   - Selected Approach: {current_type} (Cost: {cost_orig:.2f})")
        
        alternatives = []
        
        # Test 1: Try disabling the current method
        disable_map = {
            'Hash Join': ['enable_hashjoin'],
            'Nested Loop': ['enable_nestloop'],
            'Merge Join': ['enable_mergejoin']
        }
        
        s1, p1 = self.get_alternative_plan(query, disable_map.get(current_type, []))
        if s1:
            alt1 = p1[0]['Plan']
            alt1_type = alt1.get('Node Type', 'Alternative')
            alt1_cost = alt1.get('Total Cost', 0)
            alternatives.append((alt1_type, alt1_cost))
            
            # Test 2: Try disabling both current and the first alternative to find a 3rd option
            if alt1_type in disable_map:
                s2, p2 = self.get_alternative_plan(query, disable_map[current_type] + disable_map[alt1_type])
                if s2:
                    alt2 = p2[0]['Plan']
                    alt2_type = alt2.get('Node Type', 'Alternative')
                    alt2_cost = alt2.get('Total Cost', 0)
                    if alt2_type != alt1_type:
                        alternatives.append((alt2_type, alt2_cost))

        for alt_type, alt_cost in alternatives:
            aqp_entry.append(f"   - Alternative: {alt_type} (Cost: {alt_cost:.2f})")
            diff_ratio = alt_cost / cost_orig if cost_orig > 0 else 0
            if alt_cost > cost_orig:
                aqp_entry.append(f"     -> Faster selection by {alt_cost - cost_orig:.2f} units ({diff_ratio:.1f}x more efficient).")
            else:
                aqp_entry.append(f"     -> Theory shows {alt_type} could be cheaper, but planner stayed with {current_type} due to settings.")

        aqp_list.append("\n".join(aqp_entry))


    def _find_node_by_type(self, node, target_types):
        """Recursively search for a node type in a plan tree."""
        if node.get('Node Type') in target_types:
            return node
        if 'Plans' in node:
            for child in node['Plans']:
                found = self._find_node_by_type(child, target_types)
                if found:
                    return found
        return None

    def annotate_query(self, query):
        print(f"\n[Annotator] Starting deep-dive multi-view annotation for query: {query[:50]}...")
        self.runtime_warnings = []
        success, qep = self.get_qep(query)
        if not success:
            return {"error": f"Error getting QEP: {qep}"}, None, {}

        root_plan = qep[0]['Plan']
        self.attach_node_ids(root_plan)

        step_by_step = []
        aqp_analysis = []
        node_details_map = {}

        def traverse(node):
            if 'Plans' in node:
                for child in node['Plans']:
                    traverse(child)

            step_num = len(step_by_step) + 1
            node["_step_num"] = step_num

            step_desc, aqp_desc = self.get_step_description(node, step_num, query)
            step_by_step.append(step_desc)

            if aqp_desc:
                aqp_analysis.append(aqp_desc)

            node_details_map[node["_ui_node_id"]] = self.format_node_details(
                node=node,
                step_num=step_num,
                step_desc=step_desc,
                aqp_desc=aqp_desc
            )

        traverse(root_plan)

        print("[Annotator] Deep-dive annotation complete.")

        aqp_header = "--- Cost & Alternative Query Plan (AQP) Analysis ---"
        aqp_body = "\n\n".join(aqp_analysis) if aqp_analysis else "No significant AQP alternatives were found for this query execution plan."
        if self.runtime_warnings:
            warning_lines = "\n".join([f"- {msg}" for msg in self.runtime_warnings])
            aqp_body = f"Planner Warnings:\n{warning_lines}\n\n{aqp_body}"
        aqp_full = f"{aqp_header}\n\n{aqp_body}"

        results = {
            "query": query,
            "step_by_step": "\n\n".join(step_by_step),
            "aqp_analysis": aqp_full,
            "warnings": list(self.runtime_warnings),
        }

        return results, qep, node_details_map

"""
annotation.py
=============
Core logic for Query Execution Plan (QEP) and Alternative Query Plan (AQP) 
analysis. 

This module parses PostgreSQL EXPLAIN JSON output and generates detailed
natural language annotations. It includes mathematical derivations for 
various scan and join algorithms (Seq Scan, Index Scan, Hash Join, etc.) 
to explain the 'how' and 'why' behind the planner's decisions.
"""

import json
import math
import re

JOIN_PLANNER_FLAGS = {
    'Hash Join': 'enable_hashjoin',
    'Nested Loop': 'enable_nestloop',
    'Merge Join': 'enable_mergejoin',
}

SCAN_PLANNER_FLAGS = {
    'Seq Scan':        'enable_seqscan',
    'Index Scan':      'enable_indexscan',
    'Index Only Scan': 'enable_indexonlyscan',
    'Bitmap Heap Scan':'enable_bitmapscan',
}

class QueryAnnotator:
    """
    Analyzes PostgreSQL query plans and generates human-readable annotations.
    
    Transforms raw JSON plan data into a step-by-step walkthrough of the 
    execution strategy, providing mathematical justifications for costs 
    and comparing the chosen plan against forced alternatives.
    """

    def __init__(self, preprocessor, join_filter='All', scan_filter='All'):
        self.preprocessor = preprocessor
        self.conn = preprocessor.get_connection()
        self.join_filter = join_filter or 'All'
        self.scan_filter = scan_filter or 'All'
        self.base_disable_flags = self._build_base_disable_flags()
        self.runtime_warnings = []
        
        # Load academic constants from the database (pg_settings)
        print("[Annotator] Fetching pg_settings metadata...")
        self.pg_settings = preprocessor.get_pg_settings()
        
        # Primary cost constants
        self.cpu_tuple_cost = self.pg_settings.get('cpu_tuple_cost', 0.01)
        self.cpu_index_tuple_cost = self.pg_settings.get('cpu_index_tuple_cost', 0.005)
        self.cpu_operator_cost = self.pg_settings.get('cpu_operator_cost', 0.0025)
        self.seq_page_cost = self.pg_settings.get('seq_page_cost', 1.0)
        self.random_page_cost = self.pg_settings.get('random_page_cost', 4.0)
        self.parallel_setup_cost = self.pg_settings.get('parallel_setup_cost', 1000.0)
        self.parallel_tuple_cost = self.pg_settings.get('parallel_tuple_cost', 0.1)
        self.work_mem = self.pg_settings.get('work_mem', 4096) # in KB
        
        # Map node types to their mathematical explanation functions
        self.math_explainer_map = {
            "Seq Scan": self._math_seqscan,
            "Index Scan": self._math_indexscan,
            "Index Only Scan": self._math_indexscan,
            "Hash Join": self._math_hashjoin,
            "Nested Loop": self._math_nestedloop,
            "Merge Join": self._math_mergejoin,
            "Sort": self._math_sort,
            "Materialize": self._math_materialize,
            "Aggregate": self._math_aggregate,
            "Append": self._math_append,
            "Merge Append": self._math_mergeappend,
            "Gather": self._math_gather,
            "Gather Merge": self._math_gathermerge,
            "Limit": self._math_limit,
            "Unique": self._math_unique,
            "SetOp": self._math_setop,
            "Group": self._math_group,
            "WindowAgg": self._math_windowagg,
            "CTE Scan": self._math_ctescan,
            "WorkTable Scan": self._math_ctescan,
            "Sample Scan": self._math_samplescan,
            "Tid Scan": self._math_tidscan,
            "Tid Range Scan": self._math_tidscan,
            "Values Scan": self._math_valuesscan,
            "Function Scan": self._math_functionscan,
            "Memoize": self._math_memoize,
            "Result": self._math_result,
            "LockRows": self._math_lockrows,
            "Bitmap Heap Scan": self._math_bitmapscan,
            "Bitmap Index Scan": self._math_bitmapscan,
            "BitmapAnd": self._math_bitmap_logic,
            "BitmapOr": self._math_bitmap_logic,
            "Hash": self._math_hash,
        }

    def _get_primary_child(self, node):
        """Identifies the main processing child of a node, filtering out auxiliary SubPlans."""
        plans = node.get("Plans", [])
        if not plans: return {}
        if len(plans) == 1: return plans[0]
        # Filter for the specific 'Outer' or 'Inner' relationships or simply non-subplans
        main_candidates = [p for p in plans if p.get("Parent Relationship") != "SubPlan" and "Subplan Name" not in p]
        if not main_candidates: return plans[0]
        # Among valid candidates, pick the one that contributes most to cost (main execution subtree)
        return max(main_candidates, key=lambda p: p.get("Total Cost", 0))

    def _get_join_children(self, node):
        """Identifies Outer and Inner children for Join nodes by checking Parent Relationship."""
        plans = node.get("Plans", [])
        outer = {}; inner = {}
        for p in plans:
            rel = p.get("Parent Relationship", "").lower()
            if "outer" in rel: outer = p
            elif "inner" in rel: inner = p
        # Fallback to standard index if relationship labels are missing
        if not outer and len(plans) > 0: outer = plans[0]
        if not inner and len(plans) > 1: inner = plans[1]
        return outer, inner

    # --------------------------------------------------------------------------
    # 1. CORE PLANNER UTILITIES
    # --------------------------------------------------------------------------

    def _fmt_cost(self, cost):
        """Format cost for display, detecting the 1e10 penalty added by Postgres for disabled-but-forced paths."""
        if cost > 1e9:
            return f"{cost - 1e10:.2f} (+10B Forced Penalty)"
        return f"{cost:.2f}"


    def _build_base_disable_flags(self):
        disable_flags = []
        if self.join_filter != 'All' and self.join_filter in JOIN_PLANNER_FLAGS:
            allowed = JOIN_PLANNER_FLAGS[self.join_filter]
            for _, flag in JOIN_PLANNER_FLAGS.items():
                if flag != allowed: disable_flags.append(flag)
            # Force non-parallel version if a specific join is chosen
            disable_flags.append("enable_parallel_hash")

        if self.scan_filter != 'All' and self.scan_filter in SCAN_PLANNER_FLAGS:
            allowed = SCAN_PLANNER_FLAGS[self.scan_filter]
            for _, flag in SCAN_PLANNER_FLAGS.items():
                if flag != allowed: disable_flags.append(flag)

        return sorted(set(disable_flags))

    def _run_explain(self, query, disable_flags):
        if not self.conn: return False, 'No DB connection'
        try:
            cur = self.conn.cursor()
            for flag in disable_flags: cur.execute(f"SET {flag} = off;")
            cur.execute(f"EXPLAIN (FORMAT JSON) {query}")
            plan = cur.fetchone()[0]
            for flag in disable_flags: cur.execute(f"SET {flag} = on;")
            cur.close()
            return True, plan
        except Exception as e:
            if self.conn: self.conn.rollback()
            return False, str(e)

    def get_alternative_plan(self, query, disable_flags):
        combined = list(self.base_disable_flags) + list(disable_flags or [])
        return self._run_explain(query, combined)

    def attach_node_ids(self, root_node):
        counter = {"value": 1}
        def walk(node):
            node["_ui_node_id"] = f"node_{counter['value']}"
            counter["value"] += 1
            for child in node.get("Plans", []): walk(child)
        walk(root_node)

    def format_node_details(self, node, step_num, step_desc, aqp_desc):
        lines = []
        ntype = node.get("Node Type", "Op")
        lines.append(f"Step {step_num}: {ntype}")
        if node.get("Relation Name"): lines.append(f"Relation: {node.get('Relation Name')}")
        lines.append(f"Cost: {node.get('Total Cost', 0):.2f} | Rows: {node.get('Plan Rows', 0)}")
        
        # Format HOW section for UI
        how_lines = step_desc.strip().split('\n')
        # User requested: No bullet on the first line of HOW
        how_formatted = '\n   '.join(how_lines)
        
        lines.append("\n[MATHEMATICAL DERIVATION]")
        lines.append(f"   {how_formatted}")
        
        if aqp_desc:
            # Format WHY section for UI - first line is brown (no >>>), others are grey
            why_lines = aqp_desc.strip().split('\n')
            if why_lines:
                # User requested: No arrow on first line of WHY
                if why_lines[0].startswith('\u2794 '):
                    why_lines[0] = why_lines[0][2:]
                elif why_lines[0].startswith('➜ '):
                    why_lines[0] = why_lines[0][2:]
                elif why_lines[0].startswith('>>> '):
                    why_lines[0] = why_lines[0][4:]
            why_formatted = '\n   '.join(why_lines)
            
            lines.append("\n[PLAN SELECTION RATIONALE]")
            lines.append(f"   {why_formatted}")
        return "\n".join(lines)

    # --------------------------------------------------------------------------
    # 2. MATHEMATICAL DERIVATIONS (EXHAUSTIVE)
    # --------------------------------------------------------------------------

    def _math_seqscan(self, node):
        rel = node.get("Relation Name")
        t_r, b_r = self.preprocessor.get_table_stats(rel)
        t_r = max(0.0, t_r)  # pg stores -1 for unanalyzed tables
        b_r = max(0.0, b_r)
        lines = []

        io_base = b_r * self.seq_page_cost
        cpu_base = t_r * self.cpu_tuple_cost
        computed = io_base + cpu_base
        
        lines.append(f"Formula: (B(R) \u00d7 seq_page_cost) + (T(R) \u00d7 cpu_tuple_cost)")
        lines.append(f"Input: B(R)={b_r:.0f} blocks, T(R)={t_r:.0f} tuples")
        lines.append(f"Parameters: seq_page_cost={self.seq_page_cost}, cpu_tuple_cost={self.cpu_tuple_cost}")
        lines.append(f"Computation: {b_r:.0f} \u00d7 {self.seq_page_cost} + {t_r:.0f} \u00d7 {self.cpu_tuple_cost} = {computed:.2f}")
        filt = node.get("Filter")
        if filt:
            # Multi-condition Filter CPU modeling: count AND/OR to match PG cost exactly
            num_conds = filt.count(" AND ") + filt.count(" OR ") + 1
            filter_cpu = round(t_r * 0.0025 * num_conds, 2)
            lines.append(f"   Filter Condition: {filt}")
            lines.append(f"   Filter CPU Overhead ({num_conds} conditions): {t_r:.0f} \u00d7 0.0025 \u00d7 {num_conds} = {filter_cpu:.2f}")
            lines.append(f"   Total with Filter: {computed:.2f} + {filter_cpu:.2f} = {computed + filter_cpu:.2f}")
            pg_cost = node.get("Total Cost", computed + filter_cpu)
        else:
            pg_cost = node.get("Total Cost", computed)
        
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {pg_cost:.2f} cost units.")
        lines.append(f"   Performs a physical 'Full Table Scan' on '{rel}'.")
        lines.append(f"   PostgreSQL reads the entire heap file from disc sequentially.")
        return lines

    def _math_indexscan(self, node):
        """Derives the cost of an Index Scan / Index Only Scan using a multi-component I/O model 
        based on the Mackert & Lohman urn-approximation.
        """
        idx = node.get("Index Name", "B-Tree Index")
        rel = node.get("Relation Name")
        ntype = node.get("Node Type", "Index Scan")
        t_r, b_r = self.preprocessor.get_table_stats(rel)
        t_r = max(1.0, t_r); b_r = max(1.0, b_r)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # 1. CPU COST (Qualifying tuples * sum of overheads)
        cpu_cost = rows * (self.cpu_index_tuple_cost + self.cpu_tuple_cost)
        
        # 2. INDEX I/O (B-Tree traversal + Leaf page scan)
        height = max(1.0, math.ceil(math.log(t_r, 100))) if t_r > 1 else 1.0
        leaf_pages = math.ceil(rows / 100.0) 
        # Caching factor: 0.1 for root/internal, 0.25 for leaves
        index_io = (height * 0.1 + leaf_pages * 0.25) * self.random_page_cost
        
        # 3. HEAP I/O (Mackert & Lohman Power-Urn Model)
        if "Only" in ntype:
            heap_io = 0.0
            eff_pages = 0.0
            urn_prob = 0.0
            corr_label = "N/A (Visibility Map)"
        else:
            # Extract column and correlation factor
            cond = node.get("Index Cond", "")
            match = re.search(r'\(([^<>=!\s]+)', cond)
            col = match.group(1) if match else ""
            corr = abs(self.preprocessor.get_column_correlation(rel, col))
            # Clustering Power: 1.0 = clustered, higher = random
            power = 1.0 / max(0.01, corr)
            selectivity = max(1.0/t_r, rows / t_r)
            
            # Urn model approximation: 1 - (1 - Sel)^Power
            urn_prob = (1 - (1 - selectivity)**power)
            eff_pages = b_r * urn_prob
            heap_io = eff_pages * self.random_page_cost
            corr_label = f"{corr:.2f}"
        
        computed = cpu_cost + index_io + heap_io
        
        lines = []
        lines.append(f"Formula: Index_IO ({index_io:.2f}) + Heap_IO ({heap_io:.2f}) + CPU ({cpu_cost:.2f})")
        lines.append(f"Input: rows={rows}, T(R)={t_r:.0f} Tuples, Correlation={corr_label}")
        lines.append(f"Parameters: random_page_cost={self.random_page_cost}, cpu_tuple_cost={self.cpu_tuple_cost}, cpu_index_tuple_cost={self.cpu_index_tuple_cost}")
        if "Only" in ntype:
            lines.append("I/O Model: Index Only Scan. Visibility Map marks tuples as all-visible.")
        else:
            lines.append("I/O Model: Mackert & Lohman Urn (Physical Page Distribution Model)")
            lines.append(f"   \u2022 Selectivity: {selectivity:.6f} (\u1d4a/\u1d4b)")
            lines.append(f"   \u2022 Page Hit Probability: {urn_prob:.4f} [1 - (1-\u1d4a/\u1d4b)\u1d4f]")
            lines.append(f"   \u2022 Effective Page Count: {eff_pages:.2f} (Total Blocks: {b_r:.0f})")
        
        lines.append(f"B-Tree: Height \u2248 {height:.0f}, Leaf Pages \u2248 {leaf_pages:.0f}")
        lines.append(f"Computation: ([{height} \u00d7 0.1 + {leaf_pages} \u00d7 0.25] \u00d7 {self.random_page_cost}) + ({eff_pages:.2f} \u00d7 {self.random_page_cost}) + {cpu_cost:.2f} \u2248 {computed:.2f}")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        lines.append("Note: PostgreSQL cost may differ due to the Mackert & Lohman model, caching effects, and correlation between index and heap layout.")
        cond = node.get("Index Cond", "No filter")
        filt = node.get("Filter")
        if "Only" in ntype:
            lines.append(f"Retrieves data directly from the '{idx}' tree.")
            lines.append(f"Avoids heap lookups using Visibility Map (Search: {cond}).")
        else:
            lines.append(f"Performs index-driven retrieval from '{rel}' using '{idx}'.")
            lines.append(f"B-Tree lookup condition: {cond}")
        
        if filt:
            lines.append(f"Additional Post-Scan Filter: {filt}")
        return lines

    def _math_hashjoin(self, node):
        outer, inner = self._get_join_children(node)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        inner_width= inner.get("Plan Width", 0)
        total      = node.get("Total Cost", 0)
        
        hash_mem   = (inner_rows * (inner_width + 32)) / 1024
        cpu_build  = inner_rows * self.cpu_operator_cost
        cpu_probe  = outer_rows * self.cpu_operator_cost
        lines = []
        lines.append(f"Formula: Cost(Outer) + Cost(Inner) + Build\u2011CPU + Probe\u2011CPU")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}, work_mem={self.work_mem} KB")
        lines.append(f"Memory Model (Internal Hash Table): {hash_mem:.2f} KB required.")
        lines.append(f"System Check: work_mem allows {self.work_mem} KB.")
        if hash_mem > self.work_mem:
            batches = math.ceil(hash_mem / self.work_mem)
            lines.append(f"Grace Hash Join: Insufficient memory. Data split into {batches} batches.")
            lines.append(f"I/O Formula: 3 \u00d7 (B(Outer) + B(Inner)) applied due to multi-pass join.")
            lines.append(f"Parameters: seq_page_cost=1.0")
        else:
            lines.append("One-Pass Join: Entire hash table fits in memory. Optimized probe execution.")
        lines.append(f"Build Phase CPU: T(Inner) \u00d7 cpu_operator_cost = {inner_rows} \u00d7 {self.cpu_operator_cost} = {cpu_build:.2f}")
        lines.append(f"Probe Phase CPU: T(Outer) \u00d7 cpu_operator_cost = {outer_rows} \u00d7 {self.cpu_operator_cost} = {cpu_probe:.2f}")
        lines.append(f"Join Complexity: O(T(Outer) + T(Inner))")
        computed_hj = outer_cost + inner_cost + cpu_build + cpu_probe
        lines.append(f"Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_build:.2f} + {cpu_probe:.2f} = {computed_hj:.2f}")
        lines.append(f"FORMULA RESULT: {computed_hj:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        j_meta = self._get_join_meta(node)
        lines.append(f"Join Condition: {j_meta}")
        lines.append("Implements the Hash Join algorithm. Builds an in-memory Hash Table of the inner relation, then probes with the outer relation.")
        return lines

    def _math_nestedloop(self, node):
        outer, inner = self._get_join_children(node)
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        total      = node.get("Total Cost", 0)
        
        # Nested Loop modeling: Each outer tuple triggers a full inner relation lookup (often an index scan).
        computed = outer_cost + (outer_rows * inner_cost)
        
        lines = []
        lines.append("Formula: Cost = Cost(Outer) + T(Outer) \u00d7 (Full Inner Scan cost per lookup)")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"Cost(Inner Lookup)={inner_cost:.2f}")
        lines.append(f"Mechanism: Each outer tuple performs a full {inner.get('Node Type', 'index lookup')}.")
        lines.append(f"Computation: {outer_cost:.2f} + [{outer_rows} \u00d7 {inner_cost:.2f}] = {computed:.2f}")
        lines.append(f"Algorithm Complexity: O(N \u00d7 log M) if index-backed; else O(N \u00d7 M).")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        j_meta = self._get_join_meta(node)
        lines.append(f"Join Condition: {j_meta}")
        return lines

    def _math_mergejoin(self, node):
        outer, inner = self._get_join_children(node)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        total      = node.get("Total Cost", 0)
        cpu_merge  = (outer_rows + inner_rows) * self.cpu_operator_cost
        lines = []
        lines.append(f"Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost + Sort(Outer) + Sort(Inner)")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
        lines.append(f"Prerequisite: Both inputs sorted on join key (O(N log N) sort if not pre-sorted).")
        lines.append(f"Merge CPU: ({outer_rows} + {inner_rows}) \u00d7 {self.cpu_operator_cost} = {cpu_merge:.2f}")
        lines.append(f"Algorithm Complexity: O(N + M) after sorting \u2014 linear merge pass.")
        computed = outer_cost + inner_cost + cpu_merge
        lines.append(f"Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        
        j_meta = self._get_join_meta(node)
        lines.append(f"Join Condition: {j_meta}")
        keys = ", ".join(node.get("Merge Clauses", [])) if "Merge Clauses" in node else "keys"
        lines.append(f"Matches sorted inputs in single linear pass (Keys: {keys}).")
        return lines

    def _math_hash(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Hash creation overhead
        hash_cpu = rows * self.cpu_operator_cost
        computed = child_cost + hash_cpu
        
        lines = []
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + (rows \u00d7 cpu_operator_cost)")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
        lines.append(f"Mechanism: Collects child output into an in-memory hash table.")
        lines.append(f"Computation: {child_cost:.2f} + ({rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        h_key = node.get("Hash Key") or "Inferred from parent Hash Join"
        lines.append(f"Hash Key: {h_key}")
        lines.append("Constructs a hash table using data from the child stream for use by a parent Hash Join.")
        return lines

    def _math_materialize(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        width = node.get("Plan Width", 0)
        total = node.get("Total Cost", 0)
        
        nbytes = rows * (width + 24) # Header overhead
        size_kb = nbytes / 1024
        # Materialization overhead (writing to buffer)
        materialize_cpu = rows * 0.001
        computed = child_cost + materialize_cpu
        
        lines = []
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + materialize_cpu")
        lines.append(f"Input: Buffers {rows} tuples ({size_kb:.2f} KB).")
        lines.append(f"Parameters: materialize_cpu_per_row=0.001")
        
        if size_kb > self.work_mem:
            lines.append(f"HDD Spill: Materialization exceeds work_mem. seq_page_cost incurred for disk write.")
            lines.append(f"Parameters: disk_write_cost=0.005, seq_page_cost=1.0")
            overhead = (rows * 0.005) 
            computed += overhead
        else:
            overhead = 0.0
            lines.append("Retention: Entire block set resides in WorkMemory.")
            
        lines.append(f"Computation: {child_cost:.2f} + {materialize_cpu:.2f} + {overhead:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        lines.append("Buffers sub-plan results in memory for efficient reuse by parent operators.")
        return lines

    def _math_sort(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        width = node.get("Plan Width", 0)
        size_kb = (rows * width) / 1024
        total = node.get("Total Cost", 0)
        
        # CPU sort overhead (comparison cost)
        sort_cpu = rows * 0.01 * math.log2(max(1, rows))
        computed = child_cost + sort_cpu
        
        lines = []
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + (rows \u00d7 comparison_cost \u00d7 log2(rows))")
        lines.append(f"Input: Plan Row Count = {rows}.")
        lines.append(f"Parameters: comparison_cost=0.01, work_mem={self.work_mem} KB")
        
        if size_kb > self.work_mem:
            passes = math.ceil(math.log(size_kb / self.work_mem, 2)) if size_kb > 0 else 1
            lines.append(f"External Merge Sort: Dataset ({size_kb:.2f} KB) exceeds work_mem.")
            lines.append(f"Disk I/O: Additional cost incurred for {passes} merge passes.")
            spill_cost = (rows * 2 * 0.01)
            computed += spill_cost
        else:
            spill_cost = 0.0
            lines.append(f"In-Memory Sort: Dataset ({size_kb:.2f} KB) fits in system work_mem.")
        
        spill_str = f" + {spill_cost:.2f}" if spill_cost > 0 else ""
        lines.append(f"Computation: {child_cost:.2f} + {sort_cpu:.2f}{spill_str} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        keys = ", ".join(node.get("Sort Key", []))
        lines.append(f"Sorts tuples on keys: {keys}.")
        lines.append(f"Utilizes {node.get('Sort Method', 'Quicksort')} algorithm.")
        return lines

    def _math_aggregate(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        strategy = node.get("Strategy", "Plain")
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        input_rows = child.get("Plan Rows", 1)  # the actual rows being aggregated
        lines = []
        if strategy in ("Hashed", "Sorted"):
            formula = f"Child_Cost ({child_cost:.2f}) + (input_rows \u00d7 cpu_operator_cost)"
            cpu = input_rows * self.cpu_operator_cost
            computed = child_cost + cpu
            lines.append(f"Formula: {formula}")
            lines.append(f"Input: Strategy={strategy}, Input Row Count={input_rows}, Predicted Groups={rows}")
            lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
            lines.append(f"Computation: {child_cost:.2f} + ({input_rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
            lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
            g_keys = ", ".join(node.get("Group Key", []))
            if g_keys:
                lines.append(f"Grouping By: {g_keys}")
        else:
            # Plain aggregate (usually 1 row output)
            cpu = input_rows * self.cpu_operator_cost
            computed = child_cost + cpu
            lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + (input_rows \u00d7 cpu_operator_cost)")
            lines.append(f"Input: Strategy={strategy}, Rows Processed={input_rows}")
            lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
            lines.append(f"Computation: {child_cost:.2f} + ({input_rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
            lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
            
        lines.append(f"Performs {strategy} aggregation to group tuples and calculate results.")
        if strategy == "Hashed":
            lines.append(f"Output: Derived {rows} unique grouping keys from input stream.")
            if child.get("Node Type") in ("Gather", "Gather Merge"):
                lines.append("Note: Parallel workers produce disjoint grouping sets; total input rows match final group count.")
        return lines

    def _math_append(self, node):
        plans = node.get("Plans", [])
        # Filter for non-subplan components
        main_plans = [p for p in plans if p.get("Parent Relationship") != "SubPlan" and "Subplan Name" not in p]
        child_sum = sum(p.get("Total Cost", 0) for p in main_plans)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        overhead = rows * 0.001 # Minimal tuple-handoff overhead
        computed = child_sum + overhead
        
        lines = []
        lines.append(f"Formula: Sum(Child_Costs) + Union_Overhead")
        lines.append(f"Input: {len(main_plans)} active child streams, Total_Input_Rows={rows}")
        lines.append(f"Parameters: union_overhead_per_row=0.001")
        lines.append(f"Computation: {child_sum:.2f} + ({rows} \u00d7 0.001) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        lines.append("Unions results from multiple sub-plans into a single output stream.")
        return lines

    def _math_mergeappend(self, node):
        plans = node.get("Plans", [])
        main_plans = [p for p in plans if p.get("Parent Relationship") != "SubPlan" and "Subplan Name" not in p]
        child_sum = sum(p.get("Total Cost", 0) for p in main_plans)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        n = len(main_plans)
        # Heap cost for merging
        heap_cpu = rows * 0.005 * math.log2(max(1, n))
        computed = child_sum + heap_cpu
        
        lines = []
        lines.append(f"Formula: Sum(Child_Costs) + Heap_Merge_CPU")
        lines.append(f"Input: Maintains order across {n} sorted child streams.")
        lines.append(f"Parameters: merge_heap_per_row=0.005")
        lines.append(f"Computation: {child_sum:.2f} + {heap_cpu:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        
        # Priority: 'Sort Key', then children's 'Sort Key' (if any)
        keys = ", ".join(node.get("Sort Key", []))
        if not keys:
            child_keys = []
            for c in plans:
                ck = c.get("Sort Key", [])
                if ck: child_keys.extend(ck)
            keys = ", ".join(sorted(list(set(child_keys))))
            
        if keys:
            lines.append(f"Combines sorted sub-plans while preserving sort order on: {keys}.")
        else:
            lines.append("Combines sorted sub-plans while preserving sorted order.")
        return lines

    def _math_gather(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        workers = node.get("Workers Planned", 1)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        added_cost = self.parallel_setup_cost + (rows * self.parallel_tuple_cost)
        computed = child_cost + added_cost
        
        lines = []
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + setup_cost + (rows \u00d7 parallel_tuple_cost)")
        lines.append(f"Input: {workers} nodes reporting to single collector, Rows={rows}")
        lines.append(f"Parameters: setup_cost={self.parallel_setup_cost}, parallel_tuple_cost={self.parallel_tuple_cost}")
        lines.append(f"Computation: {child_cost:.2f} + {self.parallel_setup_cost} + ({rows} \u00d7 {self.parallel_tuple_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        if rows == 1:
            lines.append("Note: Result is a single scalar/boolean (rows=1).")
        lines.append("Parallel collector: Launches background workers to execute sub-plan in parallel.")
        return lines

    def _math_gathermerge(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        workers = node.get("Workers Planned", 1)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Gather Merge includes a heap to merge sorted streams
        heap_factor = 0.005
        heap_overhead = (rows * heap_factor) 
        tuple_overhead = rows * self.parallel_tuple_cost
        added_cost = self.parallel_setup_cost + tuple_overhead + heap_overhead
        computed = child_cost + added_cost
        
        lines = []
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + setup_cost + heap_merge + (rows \u00d7 parallel_tuple_cost)")
        lines.append(f"Input: Merges {workers + 1} sorted streams into one, Rows={rows}")
        lines.append(f"Parameters: setup_cost={self.parallel_setup_cost}, parallel_tuple_cost={self.parallel_tuple_cost}, heap_merge_factor={heap_factor}")
        lines.append(f"Computation: {child_cost:.2f} + {self.parallel_setup_cost} + ({rows} \u00d7 {heap_factor}) + ({rows} \u00d7 {self.parallel_tuple_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        
        # Priority: 'Sort Key', then children's 'Sort Key' (if any)
        keys = ", ".join(node.get("Sort Key", []))
        if not keys:
            keys = ", ".join(child.get("Sort Key", []))
        
        if keys:
            lines.append(f"Combines parallel worker streams while preserving sorted order on: {keys}.")
        else:
            lines.append("Combines parallel worker streams while preserving sorted order.")
        lines.append(f"Output: Merges sorted worker streams into {rows} total rows.")
        return lines

    def _math_limit(self, node):
        child = self._get_primary_child(node)
        child_rows = max(1, child.get("Plan Rows", 1))
        child_total = child.get("Total Cost", 0)
        child_start = child.get("Startup Cost", 0)
        limit_rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Limit cost is a linear interpolation of child's total cost
        ratio = limit_rows / child_rows
        # Limit rows can sometimes exceed child rows in parallel plans due to gather logic
        ratio = min(1.0, ratio) 
        
        computed = child_start + (ratio * (child_total - child_start))
        
        lines = []
        lines.append(f"Limit Scale Factor: {ratio*100:.4f}% of child rows processed.")
        if ratio >= 0.999:
            lines.append(f"Formula: Final cost equals child total cost (ratio \u2248 1.0).")
            lines.append(f"Computation: Cost = {child_total:.2f}")
            computed = child_total
        else:
            lines.append(f"Formula: Startup(Child) + [Ratio \u00d7 (Total - Startup)(Child)]")
            lines.append(f"Computation: {child_start:.2f} + ({ratio:.6f} \u00d7 {child_total - child_start:.2f}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        lines.append("Truncates the result set once the specific row count is reached.")
        return lines

    def _math_ctescan(self, node):
        lines = []
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = rows * 2 * self.cpu_tuple_cost
        lines.append(f"CTE Logic: Reads from ephemeral 'WorkTable'.")
        lines.append(f"Formula: rows \u00d7 (2 \u00d7 cpu_tuple_cost)")
        lines.append(f"Computation: {rows} \u00d7 {2 * self.cpu_tuple_cost} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_samplescan(self, node):
        lines = []
        method = node.get("Sampling Method", "Unknown")
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Sampling usually involves a full scan or block-level sampling
        # We model it as a row-level CPU cost for the sample selection
        computed = rows * self.cpu_tuple_cost
        
        lines.append(f"Sampling Technique: {method.capitalize()}")
        lines.append(f"Formula: rows \u00d7 cpu_tuple_cost")
        lines.append(f"Computation: {rows} \u00d7 {self.cpu_tuple_cost} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_tidscan(self, node):
        lines = []
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = rows * (self.random_page_cost + self.cpu_tuple_cost)
        lines.append(f"Formula: rows \u00d7 (random_page_cost + cpu_tuple_cost)")
        lines.append(f"Mechanism: Direct retrieval via physical page and offset pointers.")
        lines.append(f"Computation: {rows} \u00d7 ({self.random_page_cost} + {self.cpu_tuple_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_valuesscan(self, node):
        lines = []
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = rows * (self.cpu_tuple_cost + self.cpu_operator_cost)
        lines.append("Formula: rows \u00d7 (cpu_tuple_cost + cpu_operator_cost)")
        lines.append(f"Computation: {rows} \u00d7 ({self.cpu_tuple_cost} + {self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_functionscan(self, node):
        lines = []
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = rows * self.cpu_tuple_cost
        lines.append(f"Execution Model: Invokes SETOF function logic.")
        lines.append(f"Formula: rows \u00d7 cpu_tuple_cost")
        lines.append(f"Computation: {rows} \u00d7 {self.cpu_tuple_cost} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_memoize(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Memoization overhead (hashing lookup)
        memo_cpu = rows * 0.001 
        computed = child_cost + memo_cpu
        
        lines = []
        lines.append("Cache Logic: Stores results of inner-loop joins to avoid repeated calculations.")
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + lookup_overhead")
        lines.append(f"Computation: {child_cost:.2f} + {memo_cpu:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_unique(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = child_cost + (rows * self.cpu_operator_cost)
        lines = []
        lines.append(f"Dedup Model: Child_Cost ({child_cost:.2f}) + (rows \u00d7 cpu_operator_cost)")
        lines.append(f"Computation: {child_cost:.2f} + ({rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_group(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = child_cost + (rows * self.cpu_operator_cost)
        lines = []
        lines.append(f"Grouping Model: Child_Cost ({child_cost:.2f}) + (rows \u00d7 cpu_operator_cost)")
        lines.append(f"Computation: {child_cost:.2f} + ({rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_setop(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        computed = child_cost + (rows * self.cpu_operator_cost)
        lines = []
        lines.append(f"Set Operation Model: Child_Cost ({child_cost:.2f}) + (rows \u00d7 cpu_operator_cost)")
        lines.append(f"Computation: {child_cost:.2f} + ({rows} \u00d7 {self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_result(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        total = node.get("Total Cost", 0)
        computed = child_cost + 0.01 # Minimal evaluation overhead
        
        lines = []
        lines.append("Result Node: Constant expression evaluation or wrapper for child output.")
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + eval_overhead")
        lines.append(f"Computation: {child_cost:.2f} + 0.01 = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_lockrows(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        # Lock overhead per row
        lock_cpu = rows * 0.01
        computed = child_cost + lock_cpu
        
        lines = []
        lines.append(f"LockRows: Applies row-level locks for concurrency control.")
        lines.append(f"Formula: Child_Cost ({child_cost:.2f}) + (rows \u00d7 lock_overhead)")
        lines.append(f"Computation: {child_cost:.2f} + {lock_cpu:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_bitmapscan(self, node):
        ntype = node.get("Node Type", "")
        lines = []
        rows  = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        rel   = node.get("Relation Name") or node.get("Index Name", "relation")
        if "Index" in ntype:
            # Bitmap Index Scan — Phase 1: traverse index, mark matching pages in bitmap
            t_r_idx, b_r_idx = self.preprocessor.get_table_stats(rel)
            height = math.ceil(math.log10(max(1.0, t_r_idx)))
            io = height * self.random_page_cost
            cpu = rows * (self.cpu_index_tuple_cost + self.cpu_operator_cost)
            computed = io + cpu
            
            lines.append(f"Formula (Phase 1): (height \u00d7 random_page_cost) + (rows \u00d7 [cpu_index_tuple_cost + cpu_operator_cost])")
            lines.append(f"Input: rows={rows}, T(R)={t_r_idx}, Height \u2248 {height}")
            lines.append(f"Computation: ({height} \u00d7 {self.random_page_cost}) + ({rows} \u00d7 [{self.cpu_index_tuple_cost} + {self.cpu_operator_cost}]) = {computed:.2f}")
            lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
            lines.append("\u2022 Note: Planner cost may differ from physical estimates due to caching and index-layer optimizations.")
        else:
            # Bitmap Heap Scan — Phase 2: read heap pages indicated by bitmap
            t_r, b_r = self.preprocessor.get_table_stats(rel)
            t_r = max(1.0, t_r); b_r = max(1.0, b_r)
            
            # Fetch correlation for urn-model scaling
            child = self._get_primary_child(node)
            cond = child.get("Index Cond", "")
            match = re.search(r'\(([^<>=!\s]+)', cond)
            col = match.group(1) if match else ""
            corr = abs(self.preprocessor.get_column_correlation(rel, col))
            
            # Clustering Power logic
            power = 1.0 / max(0.01, corr)
            selectivity = rows / t_r
            eff_pages = b_r * (1 - (1 - selectivity)**power)
            
            io_cost = eff_pages * self.random_page_cost
            cpu_cost = rows * (self.cpu_tuple_cost + self.cpu_index_tuple_cost)
            child = self._get_primary_child(node)
            child_cost = child.get("Total Cost", 0)
            computed = child_cost + io_cost + cpu_cost
            
            lines.append(f"Formula (Phase 2): child_cost + (eff_pages \u00d7 random_page_cost) + CPU")
            lines.append(f"I/O Model: Mackert & Lohman Urn \u2192 Effective heap pages \u2248 {eff_pages:.2f}")
            lines.append(f"Computation: {child_cost:.2f} + ({eff_pages:.2f} \u00d7 {self.random_page_cost}) + {cpu_cost:.2f} = {computed:.2f}")
            lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
            lines.append("\u2022 Note: Planner cost may differ from physical estimates due to caching, correlation factors, and internal heuristics.")
        return lines

    def _math_bitmap_logic(self, node):
        plans = node.get("Plans", [])
        child_cost = sum(p.get("Total Cost", 0) for p in plans)
        total = node.get("Total Cost", 0)
        # Bitwise logical overhead
        logic_cpu = len(plans) * 0.1 
        computed = child_cost + logic_cpu
        
        lines = []
        lines.append(f"Bitwise Operation: complexity {len(plans)} \u00d7 0.1 cost per bitmap entry.")
        lines.append(f"Computation: {child_cost:.2f} + {logic_cpu:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    def _math_windowagg(self, node):
        child = self._get_primary_child(node)
        child_cost = child.get("Total Cost", 0)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        
        # Window function overhead (sorting/partitioning already handled by child)
        window_cpu = rows * (self.cpu_tuple_cost + self.cpu_operator_cost)
        computed = child_cost + window_cpu
        
        lines = []
        lines.append(f"Windowing Complexity: (cpu_tuple_cost + cpu_operator_cost) per row.")
        lines.append(f"Computation: {child_cost:.2f} + ({rows} \u00d7 {self.cpu_tuple_cost + self.cpu_operator_cost}) = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {total:.2f} cost units.")
        return lines

    # --------------------------------------------------------------------------
    # 3. ANNOTATION AGGREGATION
    # --------------------------------------------------------------------------

    def get_step_description(self, node, step_num, query):
        ntype = node.get('Node Type', 'Unknown')
        rel = node.get('Relation Name', 'Intermediate Data')
        cost = node.get('Total Cost', 0)
        
        how_lines = []
        why_lines = []

        # -- MATHEMATICAL DERIVATION (HOW) --
        explainer = self.math_explainer_map.get(ntype)
        if explainer:
            how_lines.extend(explainer(node))
            how_lines.append("-" * 30)

        # -- PROCEDURAL EXPLANATION (HOW) --
        if 'Scan' in ntype:
            if ntype == 'Seq Scan':
                if self.scan_filter == 'All':
                    success, alt_p = self.get_alternative_plan(query, ['enable_seqscan'])
                    if success:
                        alt_n = self._find_scan_on_relation(
                            alt_p[0]['Plan'], rel,
                            ['Index Scan', 'Bitmap Heap Scan']
                        )
                        if alt_n:
                            alt_cost = alt_n['Total Cost']
                            diff = alt_cost - cost
                            # Add alternative path math
                            alt_math = self._get_alt_math(alt_n)
                            if diff > 0:
                                why_lines.append(f"Competitive Analysis: Seq Scan (Cost: {cost:.2f}) vs {alt_n['Node Type']} (Cost: {alt_cost:.2f}).")
                                why_lines.append(f"Result: Seq Scan chosen — it is {diff:.2f} cost units cheaper than the index alternative.")
                            else:
                                why_lines.append(f"Competitive Analysis: Seq Scan (Cost: {cost:.2f}) vs {alt_n['Node Type']} (Cost: {alt_cost:.2f}).")
                                why_lines.append(f"Result: Seq Scan chosen despite index appearing cheaper — full-table random I/O overhead exceeds sequential throughput.")
                            why_lines.append(f"Alternative path derivation ({alt_n['Node Type']}):{chr(10)}{alt_math}")
                        else:
                            why_lines.append(f"Index Check: No applicable index found on '{rel}'")

            elif 'Index' in ntype:
                idx = node.get('Index Name', 'Primary Index')
                # Competitive analysis vs Seq Scan
                if self.scan_filter == 'All':
                    s, alt_p = self.get_alternative_plan(query,
                        ['enable_indexscan', 'enable_indexonlyscan', 'enable_bitmapscan'])
                    if s:
                        alt_n = self._find_scan_on_relation(
                            alt_p[0]['Plan'], rel, ['Seq Scan'])
                        if alt_n:
                            alt_cost = alt_n['Total Cost']
                            diff = alt_cost - cost
                            why_lines.append(f"Competitive Analysis: Index Scan (Cost: {cost:.2f}) "
                                             f"vs Seq Scan (Cost: {alt_cost:.2f}).")
                            if diff >= 0:
                                why_lines.append(f"Result: Index Scan chosen — it is {diff:.2f} cost "
                                                 f"units cheaper than full sequential scan.")
                            else:
                                why_lines.append(f"Result: Index Scan chosen despite Seq Scan being cheaper "
                                                 f"in isolation (high selectivity justifies random access).")
                            why_lines.append(f"Alternative path derivation (Seq Scan):"
                                             f"{chr(10)}{self._get_seqscan_math(alt_n)}")
                        else:
                            why_lines.append(f"Index access avoids scanning '{rel}' entirely, "
                                             f"reducing disk I/O significantly.")
                    else:
                        why_lines.append(f"Index access avoids scanning '{rel}' entirely.")
                else:
                    why_lines.append(f"Index access avoids scanning '{rel}' entirely, "
                                     f"reducing disk I/O significantly.")

        elif 'Join' in ntype or ntype == 'Nested Loop':
            self._add_exhaustive_join_aqp(why_lines, query, node, rel)

        elif ntype == 'Sort':
            pass
        # (Bypass detection now handled in annotate_query before annotations run)

        how_str = "\n".join(how_lines)
        why_str = "\n".join(why_lines) if why_lines else ""
        return how_str, why_str

    def _add_exhaustive_join_aqp(self, why_list, query, node, rel):
        if self.join_filter != 'All': return

        cost_orig = node['Total Cost']
        ctype = node['Node Type']

        all_flags = {
            'Hash Join':   'enable_hashjoin',
            'Nested Loop': 'enable_nestloop',
            'Merge Join':  'enable_mergejoin'
        }

        # We extract all relations in the original join to identify it in the alternative plan
        orig_rel_set = self._get_all_relations(node)
        
        results = []  # (jtype, jcost, jnode)
        seen = set()
        for jname, jflag in all_flags.items():
            if jname == ctype: continue
            # Force this alternative by disabling ALL others (including the chosen one)
            disable = [f for jn, f in all_flags.items() if jn != jname]
            s, p = self.get_alternative_plan(query, disable)
            if s:
                # Disambiguate matching join node using target_rel_set
                join_node = self._find_node_by_type(p[0]['Plan'], [jname], target_rel_set=orig_rel_set)
                if join_node is None:
                    # Fallback — if exact rel-set match fails, try generic node matching
                    join_node = self._find_node_by_type(p[0]['Plan'], [jname])
                    if join_node is None:
                        join_node = p[0]['Plan']
                key = (join_node.get('Node Type'), round(join_node.get('Total Cost', 0), 2))
                if key not in seen:
                    seen.add(key)
                    results.append((join_node.get('Node Type'),
                                    join_node.get('Total Cost', 0),
                                    join_node))

        if results:
            why_list.append(f"Cost-Based Optimizer Decision on {rel}:")
            why_list.append(f"   [CHOSEN] {ctype}: {cost_orig:.2f}")
            for aname, acost, anode in results:
                # Synchronize header with derivation math
                derive_lines, calculated_cost = self._get_alt_join_math(node, alt_type=aname, alt_cost=acost)
                ratio = calculated_cost / cost_orig if cost_orig > 0 else 1
                why_list.append(f"   [ALT] {aname}: {calculated_cost:.2f} ({(ratio-1)*100:+.1f}% cost delta)")
                why_list.append(
                    f"Alternative path derivation ({aname}):"
                    f"{chr(10)}{derive_lines}"
                )

    def _get_alt_join_math(self, node, alt_type=None, alt_cost=None):
        """Grey >>> derivation for an alternative join algorithm, using the local
        inputs from 'node' but calculated using the 'alt_type' formula.
        """
        ntype = alt_type or node.get('Node Type', '')
        outer, inner = self._get_join_children(node)
        outer_rows = outer.get('Plan Rows', 0)
        inner_rows = inner.get('Plan Rows', 0)
        outer_cost = outer.get('Total Cost', 0)
        inner_cost = inner.get('Total Cost', 0)
        
        # Priority 1: PostgreSQL plan's cost for this alternative
        total = alt_cost if alt_cost is not None else node.get('Total Cost', 0)
        
        main_inner_rel = self._get_main_relation(inner)
        
        lines = []
        if ntype in ('Hash Join', 'Merge Join'):
            if main_inner_rel:
                # HJ and MJ build/merge from the FULL table scan (cannot build from single-row probes)
                t_r, b_r = self.preprocessor.get_table_stats(main_inner_rel)
                if t_r > 0:
                    inner_rows = t_r
                    inner_cost = (b_r * self.seq_page_cost) + (t_r * self.cpu_tuple_cost)
            
            if ntype == 'Hash Join':
                inner_width = inner.get('Plan Width', 0)
                hash_mem   = (inner_rows * (inner_width + 32)) / 1024
                cpu_build  = inner_rows * self.cpu_operator_cost
                cpu_probe  = outer_rows * self.cpu_operator_cost
                computed = outer_cost + inner_cost + cpu_build + cpu_probe
                
                lines.append(f">>> \u2022 Formula: Cost(Outer) + Cost(Inner) + Build\u2011CPU + Probe\u2011CPU")
                lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                             f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
                lines.append(f">>> \u2022 Hash Table: {hash_mem:.2f} KB | work_mem: {self.work_mem} KB")
                lines.append(f">>> \u2022 Build Phase CPU: {inner_rows} \u00d7 {self.cpu_operator_cost} = {cpu_build:.2f}")
                lines.append(f">>> \u2022 Probe Phase CPU: {outer_rows} \u00d7 {self.cpu_operator_cost} = {cpu_probe:.2f}")
                lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_build:.2f} + {cpu_probe:.2f} = {computed:.2f}")
                lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")
            else:
                # Merge Join
                cpu_merge = (outer_rows + inner_rows) * self.cpu_operator_cost
                computed = outer_cost + inner_cost + cpu_merge
                lines.append(f">>> \u2022 Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost + Sort(Outer) + Sort(Inner)")
                lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                             f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
                lines.append(f">>> \u2022 Prerequisite: Both inputs sorted on join key (O(N log N) overhead if not pre-sorted).")
                lines.append(f">>> \u2022 Merge CPU: ({outer_rows} + {inner_rows}) \u00d7 {self.cpu_operator_cost} = {cpu_merge:.2f}")
                lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} = {computed:.2f}")
                lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")

            lines.append(f">>> \u2022 POSTGRESQL COST (Estimated): {total:.2f} cost units.")
            j_meta = self._get_join_meta(node)
            lines.append(f">>> \u2022 Join Condition: {j_meta}")
            if ntype == 'Merge Join':
                lines.append(f"Matches sorted inputs in single linear pass (Keys: {j_meta}).")
            return '\n'.join(lines), computed
            
        elif ntype == 'Nested Loop':
            if main_inner_rel:
                # Any inner lookup into a large table base-set should be modeled as an index probe.
                t_r, _ = self.preprocessor.get_table_stats(main_inner_rel)
                if t_r > 500:
                    probe_cost = self._get_index_probe_cost(main_inner_rel)
                    if probe_cost < inner_cost:
                        inner_cost = probe_cost
            
            computed = outer_cost + (outer_rows * inner_cost)
            lines.append(f">>> \u2022 Formula: Cost(Outer) + T(Outer) \u00d7 (Full Inner Scan cost per lookup)")
            lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                         f"Cost(Inner Lookup)={inner_cost:.2f}")
            lines.append(f">>> \u2022 Mechanism: Each outer tuple performs a parameterized index lookup (\u2248 Index Scan per row).")
            lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + [{outer_rows} \u00d7 {inner_cost:.2f}] = {computed:.2f}")
            lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f">>> \u2022 POSTGRESQL COST (Estimated): {total:.2f} cost units.")
            j_meta = self._get_join_meta(node)
            lines.append(f">>> \u2022 Join Condition: {j_meta}")
            return '\n'.join(lines), computed
        else:
            lines.append(f">>> \u2022 POSTGRESQL COST (Estimated): {total:.2f} cost units.")
            return '\n'.join(lines), total

    def _get_join_meta(self, node):
        """Robustly extract join keys from any join node type."""
        ntype = node.get("Node Type", "")
        # Try primary keys first based on algorithm
        primary = node.get("Hash Cond") or node.get("Merge Cond") or node.get("Join Filter")
        if primary: return primary
        
        # Deep search: check inner child's Index Cond (Nested Loop detail)
        plans = node.get("Plans", [])
        if len(plans) > 1:
            inner = plans[1]
            deep = inner.get("Index Cond") or inner.get("Filter")
            if deep: return deep
            
        return "Not explicitly specified (Implicit Join)"

    def _get_main_relation(self, node):
        """Recursively scan a subtree to find the primary 'Relation Name'. 
        Prioritizes larger tables in join subtrees for cost modeling.
        """
        if node.get('Relation Name'):
            return node['Relation Name']
        
        best_rel = None
        max_rows = -1
        for child in node.get('Plans', []):
            rel = self._get_main_relation(child)
            if rel:
                t_r, _ = self.preprocessor.get_table_stats(rel)
                if t_r > max_rows:
                    max_rows = t_r
                    best_rel = rel
        return best_rel

    def _get_summary_text(self, node):
        """Generate a short, plain-English summary for the 'Quick Summary' view."""
        ntype = node.get('Node Type', 'Op')
        rel   = node.get('Relation Name', '')
        
        if 'Scan' in ntype:
            if ntype == 'Seq Scan':
                return f"Sequential scan on '{rel}'. Full table read (no index used)."
            elif 'Index' in ntype:
                idx = node.get('Index Name', 'PK')
                return f"Index scan using '{idx}'. Quick lookup via primary keys."
            return f"Accesses '{rel}' via {ntype}."
        
        if 'Join' in ntype or ntype == 'Nested Loop':
            # Summary of alternatives
            alts = []
            outer, inner = self._get_join_children(node)
            for strategy in ["Hash Join", "Nested Loop", "Merge Join"]:
                if strategy != ntype:
                    # Removed 'outer, inner' from positional call as the method calculates them internally
                    ok, alt_cost = self._get_alt_join_math(node, alt_type=strategy)
                    if ok:
                        diff_pct = (alt_cost - node.get('Total Cost', 1)) / max(0.1, node.get('Total Cost', 1)) * 100
                        alts.append(f"{strategy.split()[0]}: +{diff_pct:.1f}%")
            
            alt_str = f" (Alternatives: {', '.join(alts)})" if alts else ""
            return f"{ntype} implementation.{alt_str}"
            
        if ntype == 'Aggregate':
            strategy = node.get("Strategy", "Plain")
            return f"{strategy} aggregation to compute results."
            
        return f"Performs {ntype} operation."

    def _get_index_probe_cost(self, relation_name):
        """Estimate the cost of a single-row index scan (probe) on the Primary Key.
        Uses a heuristic model matching PostgreSQL's random access cost + traversal. 
        """
        # Heuristic:Traverse height 3-4 B-Tree plus one random page fetch
        # matches user's observation of ~0.3 units in many TPCH T(R)=100k tables.
        height_cost = 3.0 * 0.05
        tuple_cost = self.cpu_index_tuple_cost + self.cpu_tuple_cost
        # In memory lookup factor (0.075 scaling of random_page_cost)
        io_cost = 0.035 * self.random_page_cost
        return round(height_cost + tuple_cost + io_cost, 2)

    def _find_node_by_type(self, node, targets, target_rel_set=None):
        ntype = node.get('Node Type')
        if ntype in targets:
            if target_rel_set is None: 
                return node
            # If a rel set is provided, verify it matches the node's subtree
            if self._get_all_relations(node) == target_rel_set:
                return node
                
        for child in node.get('Plans', []):
            found = self._find_node_by_type(child, targets, target_rel_set=target_rel_set)
            if found: return found
        return None

    def _get_all_relations(self, node):
        """Recursively collect all 'Relation Name' values in a plan subtree."""
        rel_set = set()
        if node.get('Relation Name'):
            rel_set.add(node.get('Relation Name'))
        for child in node.get('Plans', []):
            rel_set.update(self._get_all_relations(child))
        return rel_set

    def _find_scan_on_relation(self, node, relation, targets):
        """Find a scan node in the plan that operates on a specific relation."""
        ntype = node.get('Node Type', '')
        if ntype in targets and node.get('Relation Name', '') == relation:
            return node
        for child in node.get('Plans', []):
            found = self._find_scan_on_relation(child, relation, targets)
            if found: return found
        return None

    def _detect_bypass(self, node):
        """Return True if any node in the plan ignores the user's filter request."""
        ntype = node.get('Node Type', '')
        if self.scan_filter != 'All' and 'Scan' in ntype:
            if self.scan_filter not in ntype:
                return True
        if self.join_filter != 'All' and ('Join' in ntype or ntype == 'Nested Loop'):
            if self.join_filter not in ntype:
                return True
        for child in node.get('Plans', []):
            if self._detect_bypass(child): return True
        return False

    def _get_seqscan_math(self, node):
        """Grey-rendered HOW-style derivation for a Seq Scan alternative.
        Uses the actual PostgreSQL node cost as the derivation result so it
        always matches the cost shown in the competitive analysis line above."""
        rel  = node.get('Relation Name', '')
        t_r, b_r = self.preprocessor.get_table_stats(rel)
        t_r = max(0.0, t_r); b_r = max(0.0, b_r)
        base   = b_r * self.seq_page_cost + t_r * self.cpu_tuple_cost
        actual = node.get('Total Cost', base)   # actual PG cost
        lines = [
            f">>> \u2022 Formula: (B(R) \u00d7 seq_page_cost) + (T(R) \u00d7 cpu_tuple_cost)",
            f">>> \u2022 Input: B(R)={b_r} blocks, T(R)={t_r} tuples, relation='{rel}'",
            f">>> \u2022 Parameters: seq_page_cost={self.seq_page_cost}, cpu_tuple_cost={self.cpu_tuple_cost}",
        ]
        filt = node.get("Filter")
        if filt:
            # Multi-condition Filter CPU modeling: count AND/OR to match PG cost exactly
            num_conds = filt.count(" AND ") + filt.count(" OR ") + 1
            filter_cpu = round(t_r * 0.0025 * num_conds, 2)
            lines.append(f">>> \u2022 Base I/O: {b_r:.0f} \u00d7 {self.seq_page_cost} + {t_r:.0f} \u00d7 {self.cpu_tuple_cost} = {base:.2f}")
            lines.append(f">>> \u2022 Filter CPU Overhead ({num_conds} conditions): {t_r:.0f} \u00d7 0.0025 \u00d7 {num_conds} = {filter_cpu:.2f}")
            lines.append(f">>> \u2022 Total Computed: {base:.2f} + {filter_cpu:.2f} = {base + filter_cpu:.2f}")
            base += filter_cpu
        else:
            lines.append(f">>> \u2022 Base I/O: {b_r:.0f} \u00d7 {self.seq_page_cost} + {t_r:.0f} \u00d7 {self.cpu_tuple_cost} = {base:.2f}")

        lines.append(f">>> \u2022 FORMULA RESULT: {base:.2f} cost units.")
        lines.append(f">>> \u2022 POSTGRESQL COST: {actual:.2f} cost units.")
        if filt:
            lines.append(f">>> • Filter Condition: {filt}")
        return '\n'.join(lines)

    def _get_alt_math(self, node):
        """Return a HOW-style bullet derivation for an alternative plan node.
        Lines are prefixed with '>>>' so the renderer applies grey muted styling."""
        ntype = node.get('Node Type', '')
        rows  = node.get('Plan Rows', 0)
        total = node.get('Total Cost', 0)
        lines = []
        if 'Index' in ntype:
            idx  = node.get('Index Name', 'B-Tree index')
            rel  = node.get('Relation Name', '')
            t_r, b_r = self.preprocessor.get_table_stats(rel)
            t_r = max(1.0, t_r); b_r = max(1.0, b_r)
            sel  = max(1.0/t_r, rows / t_r)
            cpu  = rows * (self.cpu_index_tuple_cost + self.cpu_tuple_cost)
            
            # Fetch correlation 
            cond = node.get("Index Cond", "")
            match = re.search(r'\(([^<>=!\s]+)', cond)
            col = match.group(1) if match else ""
            corr = abs(self.preprocessor.get_column_correlation(rel, col))
            
            # Refined multi-component I/O computation (0.25 cache factor)
            height = max(1.0, math.ceil(math.log(t_r, 100))) if t_r > 1 else 1.0
            leaf_pages = math.ceil(rows / 100.0)
            idx_io = (height * 0.1 + leaf_pages * 0.25) * self.random_page_cost
            if "Only" in ntype:
                heap_io = 0.0
                eff_pages = 0.0
                urn_prob = 0.0
            else:
                power = 1.0 / max(0.01, corr)
                urn_prob = (1 - (1 - sel)**power)
                eff_pages = b_r * urn_prob
                heap_io = eff_pages * self.random_page_cost
            
            computed = cpu + idx_io + heap_io
            
            lines.append(f">>> \u2022 Formula: Index_IO ({idx_io:.2f}) + Heap_IO ({heap_io:.2f}) + CPU ({cpu:.2f})")
            lines.append(f">>> \u2022 Input: rows={rows}, Corr={corr:.2f}")
            if "Only" in ntype:
                lines.append(">>> \u2022 I/O Model: Index Only Scan. Visibility Map marks tuples as all-visible.")
            else:
                lines.append(">>> \u2022 I/O Model: Mackert & Lohman Urn (Physical Page Distribution Model)")
                lines.append(f">>>    \u2022 Selectivity: {sel:.6f} (\u1d4a/\u1d4b)")
                lines.append(f">>>    \u2022 Page Hit Probability: {urn_prob:.4f} [1 - (1-\u1d4a/\u1d4b)\u1d4f]")
                lines.append(f">>>    \u2022 Effective Page Count: {eff_pages:.2f} (Total Blocks: {b_r:.0f})")
            
            lines.append(f">>> \u2022 Computation: {idx_io:.2f} + {heap_io:.2f} + {cpu:.2f} = {computed:.2f}")
            lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f">>> \u2022 POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
            lines.append(f">>> \u2022 Note: PostgreSQL cost may differ due to the Mackert & Lohman model, caching effects, and correlation between index and heap layout.")
            
            # --- TASK 1: Detailed Index Scan Info ---
            idx_cond = node.get("Index Cond")
            if not idx_cond or idx_cond == "No filter":
                itype, ikeys = self.preprocessor.get_index_info(idx)
                lines.append(f">>> \u2022 Index Cond: No indexable predicate")
                lines.append(f"\u2022 Index Used: {idx} ({itype} on {ikeys})")
            else:
                lines.append(f">>> \u2022 Index Cond: {idx_cond}")
                filt = node.get("Filter")
                if filt:
                    lines.append(f">>> \u2022 Filter: {filt}")
        elif 'Bitmap' in ntype:
            rel = node.get('Relation Name', 'relation')
            t_r, b_r = self.preprocessor.get_table_stats(rel)
            t_r = max(1.0, t_r); b_r = max(1.0, b_r)
            sel = rows / t_r
            
            # Fetch correlation for urn-model scaling
            corr = 0.5 # Default for alt analysis if col unknown
            power = 1.0 / max(0.01, corr)
            urn_prob = (1 - (1 - sel)**power)
            eff_pages = b_r * urn_prob
            
            io_cost = eff_pages * self.random_page_cost
            cpu_cost = rows * (self.cpu_tuple_cost + self.cpu_index_tuple_cost)
            computed = io_cost + cpu_cost
            
            lines.append(f">>> \u2022 Formula: Mackert & Lohman Urn (Phase 2 Heap Fetch)")
            lines.append(f">>> \u2022 I/O Model: Mackert & Lohman Urn (Physical Page Distribution Model)")
            lines.append(f">>>    \u2022 Selectivity: {sel:.6f} (\u1d4a/\u1d4b)")
            lines.append(f">>>    \u2022 Page Hit Probability: {urn_prob:.4f} [1 - (1-\u1d4a/\u1d4b)\u1d4f]")
            lines.append(f">>>    \u2022 Effective Page Count: {eff_pages:.2f} (Total Blocks: {b_r:.0f})")
            lines.append(f">>> \u2022 Computation: ({eff_pages:.2f} pages \u00d7 {self.random_page_cost}) + {cpu_cost:.2f} CPU = {computed:.2f}")
            lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")
            lines.append(f">>> \u2022 POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
            lines.append(f">>> \u2022 Note: PostgreSQL planner cost may differ from simple formula estimates due to factors like random page access, caching, correlation of data, and internal optimizations.")
        else:
            lines.append(f">>> \u2022 POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        return '\n'.join(lines)

    def annotate_query(self, query):
        success, qep = self._run_explain(query, self.base_disable_flags)
        if not success: return {"error": f"QEP Error: {qep}"}, None, {}

        # Early bypass check: if the plan ignores the user's filter, abort with a friendly error
        if (self.scan_filter != 'All' or self.join_filter != 'All') and self._detect_bypass(qep[0]['Plan']):
            return {"error": "constraint_bypass"}, None, {}

        self.attach_node_ids(qep[0]['Plan'])
        
        access_annos = []
        process_annos = []
        node_details_map = {}
        step_descs_how = []

        def traverse(node):
            for child in node.get('Plans', []): traverse(child)
            step_num = len(node_details_map) + 1
            node["_step_num"] = step_num
            how, why = self.get_step_description(node, step_num, query)
            
            node_details_map[node["_ui_node_id"]] = self.format_node_details(node, step_num, how, why)
            step_descs_how.append(how)

            # Content line formatting for HOW
            how_lines = how.strip().split('\n')
            # User requested: No bullet on the first line of HOW
            how_formatted = '\n   '.join(how_lines)
            
            entry = f"COMPONENT: {node.get('Node Type', 'Operation')}\n"
            if node.get('Relation Name'): entry += f"TARGET: {node.get('Relation Name')}\n"
            entry += f"[MATHEMATICAL DERIVATION]:\n   {how_formatted}\n"
            
            if why: 
                why_lines = why.strip().split('\n')
                if why_lines:
                    # User requested: No arrow on first line of WHY
                    if why_lines[0].startswith('\u2794 '):
                        why_lines[0] = why_lines[0][2:]
                    elif why_lines[0].startswith('➜ '):
                        why_lines[0] = why_lines[0][2:]
                    elif why_lines[0].startswith('>>> '):
                        why_lines[0] = why_lines[0][4:]
                why_formatted = '\n   '.join(why_lines)
                entry += f"[PLAN SELECTION RATIONALE]:\n   {why_formatted}\n"
            
            if 'Scan' in node.get('Node Type', ''): access_annos.append(entry)
            else: process_annos.append(entry)

        traverse(qep[0]['Plan'])

        step_summary = ""
        for i, h in enumerate(step_descs_how):
            step_summary += f"Step {i+1}:\n{h.strip()}\n\n"

        # Build annotated report in execution order (bottom-up traversal = Step 1 first)
        ordered_entries = []
        def collect_ordered(node):
            for child in node.get('Plans', []): collect_ordered(child)
            ntype  = node.get('Node Type', 'Op')
            rel    = node.get('Relation Name', '')
            snum   = node.get('_step_num', 0)
            how_s, why_s = self.get_step_description(node, snum, query)
            heading = f"--- STEP {snum}: {ntype}" + (f" on '{rel}'" if rel else "") + " ---"
            
            how_lines = how_s.strip().split('\n')
            # User requested: No bullet on the first line of HOW
            how_formatted = '\n   '.join(how_lines)
            
            entry = f"{heading}\n"
            entry += f"[MATHEMATICAL DERIVATION]:\n   {how_formatted}\n"
            
            if why_s:
                why_lines = why_s.strip().split('\n')
                if why_lines:
                    # User requested: No arrow on first line of WHY
                    if why_lines[0].startswith('\u2794 '):
                        why_lines[0] = why_lines[0][2:]
                    elif why_lines[0].startswith('➜ '):
                        why_lines[0] = why_lines[0][2:]
                    elif why_lines[0].startswith('>>> '):
                        why_lines[0] = why_lines[0][4:]
                why_formatted = '\n   '.join(why_lines)
                entry += f"[PLAN SELECTION RATIONALE]:\n   {why_formatted}\n"
            
            ordered_entries.append(entry)
        collect_ordered(qep[0]['Plan'])
        return {
            "query": query,
            "annotated_query": "\n".join(ordered_entries),
            "warnings": self.runtime_warnings
        }, qep, node_details_map

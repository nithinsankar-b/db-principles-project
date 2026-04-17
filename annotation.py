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
            "Gather": self._math_gather,
            "Gather Merge": self._math_gathermerge,
            "Limit": self._math_limit,
            "Bitmap Heap Scan": self._math_bitmapscan,
            "Hash": self._math_hash,
            "Result": self._math_result,
            "WindowAgg": self._math_windowagg,
            "LockRows": self._math_lockrows,
            "BitmapAnd": self._math_bitmap_logic,
            "BitmapOr": self._math_bitmap_logic,
        }

        # Semantic SQL Logic (Plain English)
        self.sem_explainer_map = {
            "Seq Scan": self._sem_seqscan,
            "Index Scan": self._sem_indexscan,
            "Index Only Scan": self._sem_indexscan,
            "Hash Join": self._sem_hashjoin,
            "Nested Loop": self._sem_nestloop,
            "Merge Join": self._sem_mergejoin,
            "Aggregate": self._sem_aggregate,
            "Sort": self._sem_sort,
            "Limit": self._sem_limit,
            "Bitmap Heap Scan": self._sem_bitmapscan,
            "Hash": self._sem_hash,
            "Gather": self._sem_gather,
            "Gather Merge": self._sem_gathermerge,
            "Materialize": self._sem_materialize,
            "WindowAgg": self._sem_windowagg,
            "Incremental Sort": self._sem_incremental_sort,
        }

        self.stats_node_map = {}
        self.plan_root = None
        self.culprit_node_id = None

    def _clean_display_text(self, text):
        """Remove PostgreSQL explicit type casts from user-facing text."""
        if not isinstance(text, str):
            return text
        cleaned = re.sub(r"::[A-Za-z_][A-Za-z0-9_]*", "", text)
        # After cast removal, normalize quoted numeric literals: '1' -> 1, '0.5' -> 0.5
        cleaned = re.sub(r"'(\d+(?:\.\d+)?)'", r"\1", cleaned)
        return cleaned

    def _clean_sort_key_text(self, key):
        """Normalize noisy planner sort-key expressions for display."""
        if not isinstance(key, str):
            return key
        k = self._clean_display_text(key).strip()
        k = re.sub(r"\bsum\(\((.+?)\)\)", r"sum(\1)", k, flags=re.IGNORECASE)
        k = re.sub(r"^\((.+)\)\s+(ASC|DESC)$", r"\1 \2", k, flags=re.IGNORECASE)
        return k

    def _truncate_and_format_math(self, lines):
        """Keep derivations up to FORMULA RESULT and normalize bullets."""
        if isinstance(lines, str):
            lines = lines.splitlines()
        out = []
        skip_until_blank = False
        for raw in lines:
            line = self._clean_display_text(raw)
            stripped = line.strip()
            if not stripped:
                out.append("")
                skip_until_blank = False
                continue
            # Always keep explicit section headers and restart collection.
            if "derivation (" in stripped.lower() and stripped.endswith(":"):
                out.append(line)
                skip_until_blank = False
                continue
            if skip_until_blank:
                if stripped.startswith("Note:") or stripped.startswith(">>> • Note:"):
                    out.append(line if stripped.startswith(">>>") else f">>> • {stripped}")
                continue
            if "POSTGRESQL COST:" in stripped:
                skip_until_blank = True
                continue
            if stripped.startswith(">>>"):
                out.append(line)
            else:
                out.append(f">>> • {stripped}")
            if "FORMULA RESULT:" in stripped:
                skip_until_blank = True
        return out

    def _map_stats(self, qep_node, stats_node):
        """Pairs EXPLAIN ANALYZE runtime stats with base QEP nodes."""
        if not qep_node or not stats_node: return
        self.stats_node_map[qep_node.get("_ui_node_id")] = stats_node
        q_plans = qep_node.get("Plans", [])
        s_plans = stats_node.get("Plans", [])
        # Plans are expected in the same order
        for qp, sp in zip(q_plans, s_plans):
            self._map_stats(qp, sp)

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

    def _get_disable_flags_for_join(self, target_jname):
        """Returns flags to disable all join types EXCEPT target_jname."""
        disable = []
        for jname, flag in JOIN_PLANNER_FLAGS.items():
            if jname != target_jname:
                disable.append(flag)
        return disable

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
        def walk(node, parent_type=None, parent_rows=0):
            node["_ui_node_id"] = f"node_{counter['value']}"
            node["_parent_node_type"] = parent_type
            node["_parent_plan_rows"] = parent_rows
            counter["value"] += 1
            for child in node.get("Plans", []):
                walk(child, node.get("Node Type"), node.get("Plan Rows", 0))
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
        formula_total = computed
        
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
            formula_total = computed + filter_cpu
            lines.append(f"   Total with Filter: {computed:.2f} + {filter_cpu:.2f} = {formula_total:.2f}")
            pg_cost = node.get("Total Cost", formula_total)
        else:
            pg_cost = node.get("Total Cost", computed)
        
        lines.append(f"FORMULA RESULT: {formula_total:.2f} cost units.")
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
        if abs(computed - total) > 0.5:
            lines.append("Note: Formula result can differ from PostgreSQL cost due to planner caching assumptions and internal calibration of index/heap page access.")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        lines.append("Note: PostgreSQL may assign lower effective cost to upper B-Tree levels (often cached), so naive random_page_cost scaling can overestimate index traversal cost.")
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
        buckets = node.get("Hash Buckets")
        batches = node.get("Hash Batches")
        peak_mem = node.get("Peak Memory Usage")
        if buckets is not None or batches is not None or peak_mem is not None:
            lines.append(f"Hash Runtime Stats: Buckets={buckets if buckets is not None else 'N/A'}, Batches={batches if batches is not None else 'N/A'}, Peak Memory={peak_mem if peak_mem is not None else 'N/A'}")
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
        sort_outer = self._estimate_sort_cost(outer)
        sort_inner = self._estimate_sort_cost(inner)
        lines = []
        lines.append(f"Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost + Sort(Outer) + Sort(Inner)")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
        lines.append(f"Prerequisite: Both inputs sorted on join key (O(N log N) sort if not pre-sorted).")
        lines.append(f"Merge CPU: ({outer_rows} + {inner_rows}) \u00d7 {self.cpu_operator_cost} = {cpu_merge:.2f}")
        lines.append(f"Algorithm Complexity: O(N + M) after sorting \u2014 linear merge pass.")
        lines.append(f"Sort(Outer) estimate: {sort_outer:.2f} | Sort(Inner) estimate: {sort_inner:.2f}")
        computed = outer_cost + inner_cost + cpu_merge + sort_outer + sort_inner
        lines.append(f"Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} + {sort_outer:.2f} + {sort_inner:.2f} = {computed:.2f}")
        lines.append(f"FORMULA RESULT: {computed:.2f} cost units.")
        lines.append(f"POSTGRESQL COST: {self._fmt_cost(total)} cost units.")
        
        j_meta = self._get_join_meta(node)
        lines.append(f"Join Condition: {j_meta}")
        keys = ", ".join(node.get("Merge Clauses", [])) if "Merge Clauses" in node else "keys"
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
        buckets = node.get("Hash Buckets")
        batches = node.get("Hash Batches")
        peak_mem = node.get("Peak Memory Usage")
        if buckets is not None or batches is not None or peak_mem is not None:
            lines.append(f"Hash Runtime Stats: Buckets={buckets if buckets is not None else 'N/A'}, Batches={batches if batches is not None else 'N/A'}, Peak Memory={peak_mem if peak_mem is not None else 'N/A'}")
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
    # 3. SEMANTIC EXPLAINERS (Logic-First)
    # --------------------------------------------------------------------------

    def _sem_seqscan(self, node):
        rel = node.get('Relation Name', 'table')
        filt = node.get('Filter')
        t_rows, t_blks = self.preprocessor.get_table_stats(rel)
        
        logic = f"Performs a full sequential scan on the '{rel}' table "
        if t_rows > 0: logic += f"(\u2248{t_rows:,.0f} rows, {t_blks:,.0f} blocks)."
        else: logic += "(empty or unknown size)."
        
        if filt:
            mechanism = f"Each table block is read sequentially from disk into memory. Predicate pushdown is applied at scan time, so rows are filtered early using: {filt}."
        else: 
            logic += "\nNo filter condition is applied, so all rows are read."
            mechanism = "Each table block is read sequentially from disk into memory. Rows are streamed to the next step without using any index. Sequential access minimizes expensive random I/O when most of the table is read."
        
        return logic, mechanism

    def _sem_indexscan(self, node):
        idx = node.get('Index Name', 'index')
        rel = node.get('Relation Name', 'table')
        cond = node.get('Index Cond', 'matching rows')
        est_rows = node.get("Plan Rows", 0)
        t_rows, _ = self.preprocessor.get_table_stats(rel)
        full_fraction = (est_rows / max(1, t_rows)) if t_rows else 0.0
        
        logic = f"Uses the index '{idx}' to precisely locate rows in '{rel}' matching the condition ({cond})."
        if full_fraction >= 0.6:
            mechanism = f"The planner traverses the b-tree structure of '{idx}' even for a large fraction of rows, likely to preserve key order for downstream operators (for example grouped aggregation on the index key) or because physical clustering keeps index-driven access efficient."
        else:
            mechanism = f"The planner traverses the b-tree structure of '{idx}' to retrieve only those row pointers that meet the criteria. This avoids scanning the entire table and is optimal when only a small fraction of data is needed."
        if cond and cond != "matching rows":
            mechanism += " Predicate pushdown is applied directly in index access, reducing downstream tuple volume early."
        if "Only" in node.get('Node Type', ''):
            mechanism += " This is an 'Index Only Scan', retrieving data directly from the index blocks, completely avoiding random access to the heap (main table)."
        
        return logic, mechanism

    def _sem_hashjoin(self, node):
        outer, inner = self._get_join_children(node)
        i_rel = self._get_main_relation(inner) or "the inner source"
        o_rel = self._get_main_relation(outer) or "the outer source"
        cond = self._get_join_meta(node)
        
        logic = f"Joins '{o_rel}' and '{i_rel}' using a memory-based hash join on {cond}."
        mechanism = "The engine builds an in-memory hash table from the inner input, then probes it with outer rows. This is typically fast for equi-joins, but performance depends on work_mem: if the hash table spills to disk batches, the expected in-memory advantage drops sharply."
        return logic, mechanism

    def _sem_nestloop(self, node):
        outer, inner = self._get_join_children(node)
        i_rel = self._get_main_relation(inner) or "the inner source"
        o_rel = self._get_main_relation(outer) or "the outer source"
        logic = f"Joins '{o_rel}' and '{i_rel}' using a one-by-one lookup (Nested Loop)."
        mechanism = f"For every qualifying row found in the outer source ('{o_rel}'), it performs a targeted lookup into the inner source ('{i_rel}') to satisfy the join condition."
        return logic, mechanism

    def _sem_mergejoin(self, node):
        cond = self._get_join_meta(node)
        logic = f"Joins pre-sorted data streams using a linear merge algorithm on {cond}."
        mechanism = "Simultaneously walks through two sorted inputs, identifying matches in a single pass. This is extremely efficient if data is already sorted by index or previous steps."
        return logic, mechanism

    def _sem_aggregate(self, node):
        strat = node.get('Strategy', 'Plain')
        keys = node.get('Group Key')
        partial_mode = str(node.get("Partial Mode", "")).strip()
        outputs = node.get("Output", []) if isinstance(node.get("Output", []), list) else []
        agg_calls = []
        for out in outputs:
            if not isinstance(out, str):
                continue
            for m in re.finditer(r"\b(sum|count|avg|min|max|string_agg|array_agg)\s*\([^)]+\)", out, flags=re.IGNORECASE):
                agg_calls.append(m.group(0))
        agg_text = ", ".join(sorted(set(agg_calls))) if agg_calls else "aggregate expressions"
        if partial_mode == "Partial":
            logic = f"Performs a Partial Aggregate (Parallel) using {strat} strategy to calculate intermediate summaries for {agg_text}."
        elif partial_mode == "Finalize":
            logic = f"Performs a Finalize Aggregate (Global) using {strat} strategy to combine worker partials into final summaries for {agg_text}."
        else:
            logic = f"Performs a {strat} aggregation to compute {agg_text}."
        child = self._get_primary_child(node)
        child_type = child.get("Node Type", "")
        if keys:
            if strat == "Sorted":
                mechanism = f"Uses GroupAggregate-style streaming on sorted input ({', '.join(keys)}). The executor completes one group at a time and keeps minimal state in memory before moving to the next key."
            else:
                mechanism = f"Data is bucketed using key groups: {', '.join(keys)}. Accumulators are updated for each row processed."
        else:
            mechanism = "The entire dataset is summarized into a single result row."
        return logic, mechanism

    def _sem_sort(self, node):
        keys = [self._clean_sort_key_text(k) for k in node.get('Sort Key', ['requested columns'])]
        logic = f"Sorts the incoming data stream by: {', '.join(keys)}."
        key_text = ", ".join(keys).lower()
        sort_method = str(node.get("Sort Method", "")).lower()
        is_top_n = ("top-n" in sort_method) or ("top n" in sort_method) or ("topn" in sort_method)
        # In many EXPLAIN (without ANALYZE) outputs, Sort Method is absent.
        # If parent is LIMIT, planner often uses bounded/top-N sort behavior.
        if not is_top_n and node.get("_parent_node_type") == "Limit":
            is_top_n = True
        if "extract(year" in key_text or "date_part('year'" in key_text:
            if is_top_n:
                mechanism = "The engine uses a bounded Top-N heap on the year expression, which is efficient when only the highest-ranked subset is required."
            else:
                mechanism = "The engine performs a full in-memory Quicksort on the year expression so downstream grouped aggregation can consume year buckets without re-sorting."
        else:
            if is_top_n:
                mechanism = "The engine uses a bounded Top-N heap, which avoids fully sorting all input rows when only a limited prefix is needed."
            else:
                mechanism = "The engine performs a full in-memory Quicksort to satisfy required ordering for downstream operators."
        return logic, mechanism

    def _sem_limit(self, node):
        rows = node.get('Plan Rows', 0)
        logic = f"Truncates the result set to the first {rows} rows found."
        mechanism = "The execution engine pulls rows from the child node and immediately stops processing once the limit threshold is reached."
        return logic, mechanism

    def _sem_bitmapscan(self, node):
        rel = node.get('Relation Name', 'table')
        logic = f"Performs a tiered Bitmap Scan to efficiently filter rows from '{rel}'."
        mechanism = "First, it uses one or more indexes to create a memory bitmask of relevant pages. It then reads only those pages from disk in sorted order to reduce random I/O overhead."
        return logic, mechanism

    def _sem_hash(self, node):
        h_key = node.get("Hash Key") or self._get_hash_key(node)
        logic = f"Builds a hash table for the join key ({h_key}) from the child relation."
        mechanism = f"Rows from the child stream are ingested, and the join key is hashed into an in-memory hash table. This allows for O(1) average-time lookups during a parent Hash Join, effectively bypassing the need for repeated full scans (nested loops). This is highly efficient when the join key has high cardinality and the table fits in work_mem."
        return logic, mechanism

    def _sem_materialize(self, node):
        logic = "Caches the output of the sub-operation in memory (materialization)."
        mechanism = "Ensures that expensive sub-trees only execute once per parent iteration by storing their result in a temporary buffer."
        return logic, mechanism

    def _sem_windowagg(self, node):
        funcs = ", ".join(node.get("Window Functions", [])) if node.get("Window Functions") else "window functions"
        keys = ", ".join(node.get("Sort Key", []) or node.get("Partition Key", []) or ["partition/order keys"])
        logic = f"Computes {funcs} over row windows without collapsing rows."
        mechanism = f"Input is processed in partition/order sequence ({keys}). The executor maintains per-partition window frames so values are computed across neighboring rows while preserving one output row per input row."
        return logic, mechanism

    def _sem_incremental_sort(self, node):
        presorted = ", ".join(node.get("Presorted Key", [])) or "a prefix of the required sort keys"
        full_keys = ", ".join(node.get("Sort Key", [])) or "the full sort key list"
        logic = "Performs Incremental Sort by extending an already ordered input."
        mechanism = f"Because input is already ordered on {presorted}, PostgreSQL avoids a full re-sort and only sorts within each prefix group to satisfy {full_keys}, reducing CPU and memory compared with full sort."
        return logic, mechanism

    def _sem_gather(self, node):
        workers = node.get("Workers Planned", 1)
        logic = f"Collects results from {workers} parallel worker processes."
        mechanism = "Acts as a synchronization point, funneling parallel computation streams into a single thread for further processing or delivery."
        return logic, mechanism

    def _sem_gathermerge(self, node):
        workers = node.get("Workers Planned", 1)
        keys = ", ".join(node.get("Sort Key", [])) or "the required ordering keys"
        worker_label = "worker" if workers == 1 else "workers"
        total_streams = workers + 1
        logic = f"Collects and merges sorted output from {workers} parallel {worker_label} plus the leader process."
        mechanism = f"Each worker (and often the leader) emits rows already sorted on {keys}; Gather Merge performs an ordered {total_streams}-way merge into one stream, preserving order without a full re-sort."
        if workers == 1:
            mechanism += " With only one worker, merge overhead exists but parallel merge benefits are limited."
        return logic, mechanism

    # --------------------------------------------------------------------------
    # 4. ANNOTATION AGGREGATION
    # --------------------------------------------------------------------------

    def get_step_description(self, node, step_num, query):
        ntype = node.get('Node Type', 'Unknown')
        rel = node.get('Relation Name', '')
        u_id = node.get('_ui_node_id')
        
        # 1. Logic & Mechanism (Semantic Explainer)
        logic_s, mech_s = "This operation processes the data stream.", "No specific physical mechanism described."
        sem_ex = self.sem_explainer_map.get(ntype)
        if sem_ex:
            logic_s, mech_s = sem_ex(node)

        # 2. Metrics (Estimated vs Actual)
        est_rows = node.get('Plan Rows', 0)
        metrics_s = f"PostgreSQL cost: {node.get('Total Cost', 0):.2f} | Planner estimated rows: {est_rows:,}"
        
        stats_node = self.stats_node_map.get(u_id)
        if stats_node:
            act_rows = stats_node.get('Actual Rows', 0)
            loops = stats_node.get('Actual Loops', 1)
            total_act = act_rows * loops
            diff = ((total_act - est_rows) / max(1, est_rows)) * 100
            metrics_s += f" | Actual execution rows: {total_act:,} ({(diff):+.1f}% error)"
            if node.get("Parent Relationship") == "Inner" and loops > 1:
                metrics_s += " | Inner-side stats in Nested Loop are per-loop; low/zero per-loop rows can still yield output across many probes."
            if abs(diff) >= 1000:
                metrics_s += " | Cardinality estimate is critically inaccurate and likely affects downstream operator choices."
            elif abs(diff) >= 100:
                metrics_s += " | Significant cardinality mismatch; downstream costs may be skewed."
            if (("Join" in ntype) or ntype == "Nested Loop") and total_act == 0:
                metrics_s += " | Join produced 0 rows: downstream operators will also process 0 rows, which can make upper nodes appear fast due to no input."
            if self._is_limit_early_completion(node, total_act):
                metrics_s += " | Early completion: downstream LIMIT likely stopped execution before full child cardinality was consumed."
            if ntype == "Index Only Scan":
                heap_fetches = stats_node.get("Heap Fetches")
                if heap_fetches is not None:
                    metrics_s += f" | Heap Fetches: {heap_fetches}"
                    if heap_fetches > 0:
                        metrics_s += " (non-zero suggests visibility map is incomplete; VACUUM may improve true index-only behavior)."
            if self.culprit_node_id and u_id == self.culprit_node_id:
                metrics_s += " | 🚩 Root-cause estimate divergence starts here (first major cardinality break)."

        # 3. Rationale vs Math Derivation
        rat_lines = []
        math_lines = []
        if self.scan_filter != "All" and "Scan" in ntype and self.scan_filter in ntype:
            rat_lines.append(f"This {ntype} was chosen because you selected '{self.scan_filter}' in the planner filter.")
        if self.join_filter != "All" and (("Join" in ntype) or ntype == "Nested Loop") and self.join_filter in ntype:
            rat_lines.append(f"This {ntype} was chosen because you selected '{self.join_filter}' in the planner filter.")

        if 'Scan' in ntype:
            # Rationale Summary for Scans
            # Math Derivation for chosen scan (shown first)
            math_ex = self.math_explainer_map.get(ntype)
            if math_ex:
                math_lines.extend(math_ex(node))

            if ntype == 'Seq Scan' and self.scan_filter == 'All':
                success, alt_p = self.get_alternative_plan(query, ['enable_seqscan'])
                if success:
                    alt_n = self._find_scan_on_relation(alt_p[0]['Plan'], rel, ['Index Scan', 'Bitmap Heap Scan'])
                    if alt_n:
                        c_orig = node.get('Total Cost', 0)
                        c_alt = alt_n.get('Total Cost', 0)
                        if c_orig <= c_alt:
                            rat_lines.append(f"The planner considered an {alt_n['Node Type']} on the primary key, and Seq Scan ({c_orig:.2f} units) is cheaper than the alternative ({c_alt:.2f} units).")
                            rat_lines.append("Since a large fraction of the table is read, sequential access handles the volume more efficiently than random index lookups.")
                        else:
                            rat_lines.append(f"The alternative {alt_n['Node Type']} appears cheaper for this node ({c_alt:.2f} vs {c_orig:.2f}), but PostgreSQL can still prefer Seq Scan due to plan-level effects such as parallel heap scanning and downstream ordering/cost interactions.")
                        math_lines.append(f"Alternative path derivation ({alt_n['Node Type']}):")
                        math_lines.extend(self._get_alt_math(alt_n).splitlines())
                        math_lines.append("")
            elif 'Index' in ntype and self.scan_filter == 'All':
                s, alt_p = self.get_alternative_plan(query, ['enable_indexscan', 'enable_indexonlyscan', 'enable_bitmapscan'])
                if s:
                    alt_n = self._find_scan_on_relation(alt_p[0]['Plan'], rel, ['Seq Scan'])
                    if alt_n:
                        c_orig = node.get('Total Cost', 0)
                        c_alt = alt_n.get('Total Cost', 0)
                        delta = c_alt - c_orig
                        rel_gap = abs(delta) / max(1e-9, c_orig)
                        if rel_gap <= 0.05:
                            rat_lines.append(f"Index access is only marginally cheaper than Seq Scan on '{rel}' (Δ={delta:.2f} units), so this is a near-tie rather than a strong planner preference.")
                        elif delta > 1.0:
                            rat_lines.append(f"Index access avoids scanning the entire '{rel}' table, saving an estimated {delta:.2f} cost units (Seq Scan: {c_alt:.2f} units).")
                        else:
                            rat_lines.append(f"Even though Seq Scan is cheaper by {abs(delta):.2f} cost units, the planner may still prefer index access here to retain useful ordering for downstream operators or due to correlation-sensitive cost assumptions.")
                        math_lines.append("Alternative path derivation (Seq Scan):")
                        math_lines.extend(self._get_seqscan_math(alt_n).splitlines())
                        math_lines.append("")
                if stats_node:
                    act_rows = stats_node.get('Actual Rows', 0) * stats_node.get('Actual Loops', 1)
                    est_rows_local = max(1, node.get('Plan Rows', 1))
                    ratio = act_rows / est_rows_local
                    if ratio >= 10:
                        rat_lines.append(f"Observed runtime cardinality is {ratio:.1f}x higher than estimated; index-driven access may be suboptimal at actual data volume.")

        elif 'Join' in ntype or ntype == 'Nested Loop':
            self._add_exhaustive_join_aqp(rat_lines, math_lines, query, node, rel)

        else:
            # Generic Math for other node types
            math_ex = self.math_explainer_map.get(ntype)
            if math_ex:
                math_lines.extend(math_ex(node))
            if ntype == "Aggregate" and stats_node:
                act_rows = stats_node.get('Actual Rows', 0) * stats_node.get('Actual Loops', 1)
                est_rows_local = max(1, node.get('Plan Rows', 1))
                err_pct = ((act_rows - est_rows_local) / est_rows_local) * 100
                if abs(err_pct) >= 50:
                    rat_lines.append("Group cardinality estimate diverges strongly from runtime output; this usually reflects upstream row-estimation drift propagating into aggregate group-count prediction.")
            if ntype == "Limit":
                rat_lines.append("Limit reduces overall plan cost because execution can terminate early once enough rows are produced, so upstream expensive operators may not run to completion.")

        if not rat_lines:
            # High-quality fallback rationale if dynamic AQP analysis is unavailable
            if 'Scan' in ntype:
                if ntype == 'Seq Scan':
                    rel_name = node.get('Relation Name', rel)
                    idx_scan_alts = ['Index Scan', 'Index Only Scan', 'Bitmap Heap Scan']
                    alt_found = False
                    if rel_name:
                        for alt_type in idx_scan_alts:
                            alt = self._find_scan_on_relation(node, rel_name, [alt_type])
                            if alt is not None:
                                alt_found = True
                                break
                    if alt_found:
                        rat_lines.append("Seq Scan is chosen because, for the estimated row volume, sequential heap access is cheaper than index-driven random access.")
                    else:
                        rat_lines.append("Seq Scan is chosen because no usable index path is available for this predicate, so a full table pass is required.")
                else:
                    rat_lines.append(f"{ntype} is chosen because it best matches the expected selectivity and access path for this relation.")
            elif 'Join' in ntype or ntype == 'Nested Loop':
                rat_lines.append(f"{ntype} was selected as the most cost-effective algorithm to satisfy the join condition given the estimated dataset sizes and available memory.")
            else:
                rat_lines.append(f"{ntype} is a standard planner choice for this operation's cost-efficiency profile.")

        logic_s = self._clean_display_text(logic_s)
        mech_s = self._clean_display_text(mech_s)
        rat_lines = [self._clean_display_text(x) for x in rat_lines]
        math_lines = self._truncate_and_format_math(math_lines)
        return logic_s, mech_s, "\n".join(rat_lines).lstrip(), metrics_s, "\n".join(math_lines)

    def _add_exhaustive_join_aqp(self, rat_list, math_list, query, node, rel):
        if self.join_filter != 'All': return
        ctype = node.get('Node Type')
        cost_orig = node.get('Total Cost', 0)
        rel = rel or "Intermediate Data"
        join_types = ["Hash Join", "Nested Loop", "Merge Join"]
        results = []
        for jname in join_types:
            if jname == ctype:
                continue
            alt_cost = None
            disable = self._get_disable_flags_for_join(jname)
            ok, alt_plan = self.get_alternative_plan(query, disable)
            if ok:
                matched = self._find_corresponding_join_node(alt_plan[0]["Plan"], node, jname)
                if matched:
                    alt_cost = matched.get("Total Cost", None)
            if alt_cost is None:
                alt_cost = self._estimate_join_cost_local(node, jname)
            results.append((jname, alt_cost))
            derive_lines, _ = self._get_alt_join_math(node, alt_type=jname, alt_cost=alt_cost)
            math_list.append(f"Alternative path derivation ({jname}):")
            math_list.append(derive_lines)
            math_list.append("")

        if results:
            cheaper_alts = [acost for _, acost in results if acost < cost_orig]
            if cheaper_alts:
                rat_list.append(
                    f"{ctype} is the executed join in this plan node, but at least one alternative has a lower node-local estimate; this indicates choice sensitivity to global plan effects (startup/ordering/parallel interactions) rather than a simple local minimum."
                )
            else:
                rat_list.append(
                    f"{ctype} was chosen over other potential strategies because its estimated cost of {cost_orig:,.2f} is lower for this join node under the planner's model."
                )
            
            # Helper for complexity/notes
            def get_notes(name):
                outer, inner = self._get_join_children(node)
                tiny_join = max(outer.get("Plan Rows", 0), inner.get("Plan Rows", 0)) <= 100
                if name == 'Nested Loop': return "it performs repeated inner lookups and scales poorly as either side grows"
                if name == 'Hash Join': return "it adds hash-build overhead that is unnecessary when one side is tiny" if tiny_join else "it is efficient for medium/large equi-joins when the build side fits memory"
                if name == 'Merge Join': return "it uses linear O(n+m) merging but requires heavy pre-sorting overhead"
                return "it has a less favorable cost-efficiency profile"

            for aname, acost in results:
                ratio = (acost / cost_orig) if cost_orig > 0 else 1
                delta_pct = (ratio - 1) * 100
                note = get_notes(aname)
                if abs(delta_pct) <= 2.0:
                    rat_list.append(f"{aname} is effectively cost-equivalent at {acost:,.2f} (Δ {delta_pct:+.1f}%), so the planner decision is a near-tie.")
                elif delta_pct > 0:
                    rat_list.append(f"{aname} was calculated at {acost:,.2f} (approximately {delta_pct:.1f}% more expensive) because {note}.")
                else:
                    rat_list.append(f"{aname} computes lower at {acost:,.2f} (approximately {abs(delta_pct):.1f}% lower), so this join is sensitive to estimation assumptions rather than a clear algorithmic win for {ctype}.")

            if ctype == "Nested Loop":
                _, inner = self._get_join_children(node)
                if inner.get("Node Type", "").startswith("Index") and inner.get("Plan Rows", 0) <= 10:
                    rat_list.append("Nested Loop is favored here mainly because the inner index path is estimated to return very few rows per outer tuple, making repeated probes appear cheap in the planner model.")
                    rat_list.append("This can become an optimizer trap: if the per-probe index cost is underestimated, repeated probes are underpriced and Nested Loop is favored over potentially better hash-based alternatives.")
            
            rat_list.append(f"\nOverall, {ctype} is the most suitable strategy for this specific join instance, not a generic rule reused across steps.")
        
        # Current join math
        derive_lines, _ = self._get_alt_join_math(node)
        math_list.insert(0, f"Current Join Derivation ({ctype}):")
        math_list.insert(1, derive_lines)
        math_list.insert(2, "")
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
                sort_outer = self._estimate_sort_cost(outer)
                sort_inner = self._estimate_sort_cost(inner)
                computed = outer_cost + inner_cost + cpu_merge + sort_outer + sort_inner
                lines.append(f">>> \u2022 Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost + Sort(Outer) + Sort(Inner)")
                lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                             f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
                lines.append(f">>> \u2022 Prerequisite: Both inputs sorted on join key (O(N log N) overhead if not pre-sorted).")
                lines.append(f">>> \u2022 Merge CPU: ({outer_rows} + {inner_rows}) \u00d7 {self.cpu_operator_cost} = {cpu_merge:.2f}")
                lines.append(f">>> \u2022 Sort(Outer): {sort_outer:.2f} | Sort(Inner): {sort_inner:.2f}")
                lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} + {sort_outer:.2f} + {sort_inner:.2f} = {computed:.2f}")
                lines.append(f">>> \u2022 FORMULA RESULT: {computed:.2f} cost units.")

            lines.append(f">>> \u2022 POSTGRESQL COST (Estimated): {total:.2f} cost units.")
            j_meta = self._get_join_meta(node)
            lines.append(f">>> \u2022 Join Condition: {j_meta}")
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

    def _estimate_sort_cost(self, child_node):
        rows = max(1, child_node.get("Plan Rows", 0))
        width = max(1, child_node.get("Plan Width", 1))
        if rows <= 1:
            return 0.0
        size_kb = (rows * width) / 1024
        sort_cpu = rows * 0.01 * math.log2(rows)
        spill = (rows * 2 * 0.01) if size_kb > self.work_mem else 0.0
        return sort_cpu + spill

    def _estimate_join_cost_local(self, node, join_type):
        outer, inner = self._get_join_children(node)
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        if join_type == "Hash Join":
            return outer_cost + inner_cost + ((outer_rows + inner_rows) * self.cpu_operator_cost)
        if join_type == "Nested Loop":
            return outer_cost + (outer_rows * inner_cost)
        if join_type == "Merge Join":
            return outer_cost + inner_cost + ((outer_rows + inner_rows) * self.cpu_operator_cost) + self._estimate_sort_cost(outer) + self._estimate_sort_cost(inner)
        return node.get("Total Cost", 0)

    def _get_hash_key(self, hash_node):
        child = self._get_primary_child(hash_node)
        for source in (hash_node, child):
            cond = source.get("Hash Cond") or source.get("Merge Cond") or source.get("Join Filter")
            if cond:
                return cond
        rel = self._get_main_relation(child) or self._get_main_relation(hash_node)
        if not rel:
            return "join key"
        key_map = {
            "region": "r_regionkey",
            "nation": "n_nationkey",
            "part": "p_partkey",
            "customer": "c_custkey",
            "orders": "o_orderkey",
            "supplier": "s_suppkey",
            "partsupp": "ps_partkey",
            "lineitem": "l_orderkey",
        }
        return key_map.get(rel.lower(), f"{rel[0].lower()}_{rel.lower()}key")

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

    def _norm_expr(self, expr):
        if not isinstance(expr, str):
            return ""
        cleaned = self._clean_display_text(expr).lower()
        return re.sub(r"\s+", "", cleaned)

    def _find_corresponding_join_node(self, root, current_node, join_type):
        target_rel_set = self._get_all_relations(current_node)
        target_join_meta = self._norm_expr(self._get_join_meta(current_node))
        candidates = []
        stack = [root]
        while stack:
            n = stack.pop()
            if n.get("Node Type") == join_type and self._get_all_relations(n) == target_rel_set:
                candidates.append(n)
            stack.extend(n.get("Plans", []))
        if not candidates:
            return self._find_node_by_type(root, [join_type], target_rel_set=target_rel_set)
        for cand in candidates:
            if self._norm_expr(self._get_join_meta(cand)) == target_join_meta:
                return cand
        return candidates[0]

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

    def annotate_query(self, query, stats_json=None):
        success, qep = self._run_explain(query, self.base_disable_flags)
        if not success: return {"error": f"QEP Error: {qep}"}, None, {}

        self.attach_node_ids(qep[0]['Plan'])
        self.plan_root = qep[0]['Plan']
        # Enforce strict user-selected planner filters. If Postgres bypasses
        # a requested scan/join method, fail fast instead of silently falling back.
        if (self.scan_filter != "All" or self.join_filter != "All") and self._detect_bypass(qep[0]['Plan']):
            return {"error": "constraint_bypass"}, None, {}

        # If stats available, map them for [METRICS] section (IDs must be attached first!)
        self.stats_node_map = {}
        if stats_json and isinstance(stats_json, list) and len(stats_json) > 0:
            self._map_stats(qep[0]['Plan'], stats_json[0].get('Plan', {}))
        self.culprit_node_id = self._find_first_major_divergence_node(qep[0]['Plan'])
        
        node_details_map = {}
        ordered_steps = []
        counter = {"val": 1}

        def collect(node):
            for child in node.get('Plans', []): collect(child)
            
            snum = counter["val"]
            counter["val"] += 1
            node["_step_num"] = snum
            ntype = node.get('Node Type', 'Op')
            rel = node.get('Relation Name', '')
            if not rel and ('Join' in ntype or ntype == 'Nested Loop'):
                rel = self._clean_display_text(self._get_join_meta(node))
                if rel == "N/A": rel = ""

            log_s, mec_s, rat_s, met_s, mat_s = self.get_step_description(node, snum, query)
            
            # Legacy detail string for single-node inspection (Graphical view tooltips)
            node_details_map[node["_ui_node_id"]] = (
                f"--- STEP {snum}: {ntype} " + (f"on '{rel}'" if rel else "") + " ---\n"
                f"[ LOGIC ]\n{log_s}\n\n"
                f"[ MECHANISM ]\n{mec_s}\n\n"
                f"[ PLANNER RATIONALE ]\n{rat_s}\n\n"
                f"[ METRICS ]\n{met_s}\n\n"
                f"[ MATHEMATICAL DERIVATION ]\n{mat_s}"
            )
            
            ordered_steps.append({
                "title": f"--- STEP {snum}: {ntype} " + (f"on '{rel}'" if rel else "") + " ---",
                "logic": log_s,
                "mechanism": mec_s,
                "rationale": rat_s,
                "metrics": met_s,
                "math": mat_s
            })

        collect(qep[0]['Plan'])
        summary_lines = self._build_plan_summary(qep[0]['Plan'], query, ordered_steps)
        recommendations = self._build_recommendations(qep[0]['Plan'])
        
        return {
            "query": query,
            "summary": summary_lines,
            "steps": ordered_steps,
            "recommendations": recommendations,
            "warnings": self.runtime_warnings
        }, qep, node_details_map

    def _build_recommendations(self, root):
        nodes = []
        self._collect_nodes(root, nodes)
        recs = []
        total_cost = max(1.0, root.get("Total Cost", 0.0))

        for n in nodes:
            uid = n.get("_ui_node_id")
            ntype = n.get("Node Type", "")
            step = n.get("_step_num", "?")
            stats = self.stats_node_map.get(uid)
            if not stats:
                continue
            est = max(1, n.get("Plan Rows", 0))
            act = stats.get("Actual Rows", 0) * stats.get("Actual Loops", 1)
            ratio = act / est
            node_cost = n.get("Total Cost", 0.0)

            # 1) Cardinality drift
            if (ratio > 10.0 or ratio < 0.1) and node_cost >= 0.2 * total_cost:
                rel = n.get("Relation Name") or self._get_main_relation(n) or "relevant tables"
                recs.append(f"🚩 Critical Issue: Step {step} has major cardinality drift ({ratio:.2f}x). Planner estimates are unreliable here and likely distort downstream choices.")
                recs.append(f"🛠 Fix: Run ANALYZE {rel}; to refresh statistics and stabilize join/access decisions.")

            # 2) Nested Loop flip risk
            if ntype == "Nested Loop":
                outer, inner = self._get_join_children(n)
                loops = max(1, stats.get("Actual Loops", 1))
                inner_per_loop = (self.stats_node_map.get(inner.get("_ui_node_id"), {}).get("Actual Rows", 0))
                alt_hash = self._estimate_join_cost_local(n, "Hash Join")
                chosen = max(1e-9, n.get("Total Cost", 1.0))
                if inner_per_loop > 50 and alt_hash <= 1.5 * chosen:
                    recs.append(f"🚩 Critical Issue: Step {step} Nested Loop executes high inner probe volume ({inner_per_loop:.0f} rows/loop), risking N×lookup amplification.")
                    recs.append("🛠 Fix: Update statistics (ANALYZE) and consider raising work_mem so a Hash Join path remains competitive.")

            # 3) Hash spillage
            if ntype in ("Hash", "Hash Join"):
                batches = stats.get("Hash Batches", n.get("Hash Batches", 1))
                peak_mem = stats.get("Peak Memory Usage", n.get("Peak Memory Usage", 0))
                if isinstance(batches, (int, float)) and batches and batches > 1:
                    recs.append(f"🚩 Critical Issue: Step {step} spilled hash processing to {int(batches)} batches (disk spill risk).")
                    if isinstance(peak_mem, (int, float)) and peak_mem > 0:
                        target = int(peak_mem * 1.2)
                        recs.append(f"🛠 Fix: Increase work_mem to at least {target}kB to reduce batch spill overhead.")
                    else:
                        recs.append("🛠 Fix: Increase work_mem to reduce hash batch spill overhead.")

            # 4) Missing index opportunity
            if ntype == "Seq Scan":
                rel = n.get("Relation Name", "")
                t_rows, _ = self.preprocessor.get_table_stats(rel) if rel else (0, 0)
                filt = str(n.get("Filter", ""))
                simple_pred = any(op in filt for op in [" = ", " < ", " > ", " BETWEEN "])
                if t_rows > 10000 and simple_pred:
                    recs.append(f"🔍 Missing Index Opportunity: Step {step} scans '{rel}' sequentially with filter {self._clean_display_text(filt)}.")
                    recs.append(f"🛠 Fix: Consider a B-Tree index on the filtered column(s) in {rel} to avoid full-table scans.")

            # 5) Index-only health
            if ntype == "Index Only Scan":
                hf = stats.get("Heap Fetches")
                if isinstance(hf, (int, float)) and act > 0 and hf > 0.1 * act and node_cost >= 0.2 * total_cost:
                    rel = n.get("Relation Name") or "target table"
                    recs.append(f"🚩 Critical Issue: Step {step} Index-Only Scan performs high heap fetches ({int(hf)}), reducing index-only benefits.")
                    recs.append(f"🛠 Fix: Run VACUUM {rel}; to improve visibility map coverage.")

            # 6) SubPlan N+1
            if n.get("Parent Relationship") == "SubPlan" or n.get("Subplan Name"):
                parent_rows = n.get("_parent_plan_rows", 0)
                if parent_rows > 1000:
                    recs.append(f"🚩 Critical Issue: Step {step} SubPlan may trigger N+1 behavior (parent rows ≈ {int(parent_rows):,}).")
                    recs.append("🛠 Fix: Rewrite correlated subquery as JOIN/CTE to execute set-wise instead of per-row.")

            # 7) Disk sort
            if ntype == "Sort":
                sm = str(stats.get("Sort Method", n.get("Sort Method", ""))).lower()
                if "external" in sm:
                    recs.append(f"🚩 Critical Issue: Step {step} uses external merge sort (disk spill).")
                    recs.append("🛠 Fix: Increase work_mem or add an index matching ORDER BY to avoid disk sorting.")

        # Preserve authored order so each issue/fix pair stays adjacent.
        out = list(recs)
        limit = 12
        limited = out[:limit]
        if limited and len(out) > limit:
            issue_prefixes = ("🚩 Critical Issue", "🔍 Missing Index Opportunity")
            if limited[-1].startswith(issue_prefixes):
                next_item = out[limit]
                if next_item.startswith("🛠 Fix"):
                    limited.append(next_item)
        return limited

    def _find_first_major_divergence_node(self, root, threshold_pct=500.0):
        """Return first node id in execution order with major estimate divergence."""
        culprit = {"id": None}
        def walk(node):
            for ch in node.get("Plans", []):
                walk(ch)
            if culprit["id"] is not None:
                return
            uid = node.get("_ui_node_id")
            if not uid:
                return
            s = self.stats_node_map.get(uid)
            if not s:
                return
            est = max(1, node.get("Plan Rows", 0))
            act_total = s.get("Actual Rows", 0) * s.get("Actual Loops", 1)
            diff = abs(((act_total - est) / est) * 100)
            if diff >= threshold_pct:
                culprit["id"] = uid
        walk(root)
        return culprit["id"]

    def _collect_nodes(self, node, acc):
        acc.append(node)
        for ch in node.get("Plans", []):
            self._collect_nodes(ch, acc)

    def _build_plan_summary(self, root, query, ordered_steps=None):
        nodes = []
        self._collect_nodes(root, nodes)
        rel_nodes = [n for n in nodes if n.get("Relation Name")]
        rels = sorted(set(n.get("Relation Name") for n in rel_nodes))
        table_desc = []
        for r in rels:
            t_r, _ = self.preprocessor.get_table_stats(r)
            table_desc.append(f"{r} ({int(max(0, t_r)):,} rows)")

        scan_nodes = [n for n in nodes if "Scan" in n.get("Node Type", "") and n.get("Relation Name")]
        scan_lines = []
        seen_rel = set()
        for sn in scan_nodes:
            rel = sn.get("Relation Name")
            if not rel or rel in seen_rel:
                continue
            seen_rel.add(rel)
            chosen_type = sn.get("Node Type", "Scan")
            forced_scan = (self.scan_filter != "All" and self.scan_filter in chosen_type)
            chosen_cost = sn.get("Total Cost", 0.0)
            alt_types = ["Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan"]
            valid_alts = []
            for alt_t in alt_types:
                if alt_t == chosen_type:
                    continue
                disable = []
                if chosen_type in SCAN_PLANNER_FLAGS:
                    disable.append(SCAN_PLANNER_FLAGS[chosen_type])
                ok, alt_plan = self.get_alternative_plan(query, disable)
                if not ok:
                    continue
                alt_node = self._find_scan_on_relation(alt_plan[0]["Plan"], rel, [alt_t])
                if alt_node:
                    c = alt_node.get("Total Cost", None)
                    if c is not None and c > 0:
                        valid_alts.append((alt_t, c))
            
            if forced_scan:
                scan_lines.append(
                    f"{chosen_type} on {rel} (forced via planner filter: '{self.scan_filter}')")
            elif valid_alts and chosen_cost > 0:
                valid_alts.sort(key=lambda x: x[1])
                strs = []
                for alt_name, alt_cost in valid_alts:
                    ratio = alt_cost / chosen_cost
                    if ratio > 1.05:
                        strs.append(f"∼{ratio:.1f}x cheaper than {alt_name}")
                    elif ratio >= 0.95:
                        strs.append(f"tied with {alt_name}")
                    else:
                        strs.append(f"chosen over {alt_name} for whole-plan efficiency")
                
                if len(strs) == 1: joined_strs = strs[0]
                elif len(strs) == 2: joined_strs = f"{strs[0]} and {strs[1]}"
                else: joined_strs = ", ".join(strs[:-1]) + f", and {strs[-1]}"
                
                scan_lines.append(f"{chosen_type} on {rel} — {joined_strs}")
            else:
                if chosen_type == "Seq Scan":
                    scan_lines.append(
                        f"{chosen_type} on {rel} — full table scan, no usable index")
                else:
                    scan_lines.append(f"{chosen_type} on {rel}")

        join_nodes = [n for n in nodes if ("Join" in n.get("Node Type", "")) or n.get("Node Type") == "Nested Loop"]
        join_lines = []
        for jn in join_nodes:
            jtype = jn.get("Node Type", "Join")
            forced_join = (self.join_filter != "All" and self.join_filter in jtype)
            jkey = self._clean_display_text(self._get_join_meta(jn))
            jcost = jn.get("Total Cost", 0.0)
            valid_alts = []
            for alt_j in ["Hash Join", "Nested Loop", "Merge Join"]:
                if alt_j == jtype:
                    continue
                disable = self._get_disable_flags_for_join(alt_j)
                ok, alt_plan = self.get_alternative_plan(query, disable)
                if not ok:
                    continue
                matched = self._find_corresponding_join_node(alt_plan[0]["Plan"], jn, alt_j)
                if matched:
                    c = matched.get("Total Cost", None)
                    if c is not None and c > 0:
                        valid_alts.append((alt_j, c))
            
            if forced_join:
                join_lines.append(
                    f"{jtype} on {jkey} (forced via planner filter: '{self.join_filter}')")
            elif valid_alts and jcost > 0:
                valid_alts.sort(key=lambda x: x[1])
                strs = []
                for alt_name, alt_cost in valid_alts:
                    ratio = alt_cost / jcost
                    if ratio > 1.05:
                        strs.append(f"∼{ratio:.1f}x cheaper than {alt_name}")
                    elif ratio >= 0.95:
                        strs.append(f"tied with {alt_name}")
                    else:
                        strs.append(f"chosen over {alt_name} for whole-plan efficiency")
                
                if len(strs) == 1: joined_strs = strs[0]
                elif len(strs) == 2: joined_strs = f"{strs[0]} and {strs[1]}"
                else: joined_strs = ", ".join(strs[:-1]) + f", and {strs[-1]}"
                
                join_lines.append(f"{jtype} on {jkey} — {joined_strs}")
            else:
                if jtype == "Nested Loop":
                    join_lines.append(f"{jtype} on {jkey} — default nested loop, likely small outer table")
                elif jtype == "Hash Join":
                    join_lines.append(f"{jtype} on {jkey} — default hash join, typically for large tables")
                elif jtype == "Merge Join":
                    join_lines.append(f"{jtype} on {jkey} — default merge join, matching keys sorted")
                else:
                    join_lines.append(f"{jtype} on {jkey}")

        filters = []
        for n in nodes:
            for k in ("Filter", "Index Cond"):
                if n.get(k):
                    filters.append(self._clean_display_text(str(n.get(k))))
        filter_desc = "None" if not filters else "; ".join(sorted(set(filters))[:2])

        flow_titles = []
        if ordered_steps:
            for step in ordered_steps:
                m = re.search(r'STEP \d+:\s+(.*)\s+---', step["title"])
                if m:
                    t = m.group(1).strip()
                    if t not in ("Hash", "Materialize", "Result", "Sort", "Aggregate", "Limit", "Gather", "Gather Merge"):
                        flow_titles.append(t)
            flow = " → ".join(flow_titles)
        else:
            flow = ""

        if rels:
            from_clause = ", ".join(rels)
            join_clause = join_lines[0].split(" on ", 1)[1].split(" (", 1)[0] if join_lines else "1=1"
            where_parts = []
            if join_clause and join_clause != "N/A":
                where_parts.append(join_clause)
            if filter_desc != "None":
                where_parts.append(filter_desc)
            where_sql = " AND ".join(where_parts) if where_parts else "TRUE"
            query_sketch = f"SELECT * FROM {from_clause} WHERE {where_sql};"
        else:
            query_sketch = "SELECT ...;"
        result = [f"Tables: {', '.join(table_desc) if table_desc else 'N/A'}"]
        for s in (scan_lines if scan_lines else ["N/A"]):
            result.append(f"Access: {s}")
        for j in (join_lines if join_lines else ["N/A"]):
            result.append(f"Join: {j}")
        result.append(f"Filters: {filter_desc}")
        result.append(f"Query Sketch: {query_sketch}")
        result.append(f"Execution Flow: {flow}")
        return result

    def _find_first_node_type(self, node, target):
        if not node:
            return None
        if node.get("Node Type") == target:
            return node
        for ch in node.get("Plans", []):
            found = self._find_first_node_type(ch, target)
            if found:
                return found
        return None

    def _is_limit_early_completion(self, node, actual_total_rows):
        if not self.plan_root:
            return False
        limit_node = self._find_first_node_type(self.plan_root, "Limit")
        if not limit_node:
            return False
        limit_rows = limit_node.get("Plan Rows", 0)
        if limit_rows <= 0:
            return False
        # Heuristic: child-like nodes showing rows close to LIMIT with large negative error.
        return actual_total_rows > 0 and abs(actual_total_rows - limit_rows) <= max(2, int(limit_rows * 0.05))

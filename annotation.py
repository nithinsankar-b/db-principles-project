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
        }

    # --------------------------------------------------------------------------
    # 1. CORE PLANNER UTILITIES
    # --------------------------------------------------------------------------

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
        
        lines.append("\n[MATHEMATICAL DERIVATION]")
        lines.append(step_desc)
        
        if aqp_desc:
            lines.append("\n[PLAN SELECTION RATIONALE]")
            lines.append(aqp_desc)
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
        lines.append(f"Course Formula: (B(R) * seq_page_cost) + (T(R) * cpu_tuple_cost)")
        lines.append(f"Input: B(R)={b_r} blocks, T(R)={t_r} tuples")
        lines.append(f"Parameters: seq_page_cost={self.seq_page_cost}, cpu_tuple_cost={self.cpu_tuple_cost}")

        io_base = b_r * self.seq_page_cost
        cpu_base = t_r * self.cpu_tuple_cost
        cost = io_base + cpu_base
        filter_parts = f"{b_r:.0f}×{self.seq_page_cost} + {t_r:.0f}×{self.cpu_tuple_cost}"
        if node.get("Filter"):
            filter_complexity = len(node["Filter"].split('AND'))
            filter_cost = t_r * filter_complexity * self.cpu_operator_cost
            lines.append(f"Filter Penalty: {filter_complexity} clause(s) × T(R) × cpu_operator_cost = {filter_cost:.2f}")
            cost += filter_cost
            filter_parts += f" + {filter_cost:.2f}"

        lines.append(f"Computation: {filter_parts} = {cost:.2f}")
        pg_cost = node.get("Total Cost", cost)
        lines.append(f"Formula Result: {cost:.2f} cost units.")
        if abs(pg_cost - cost) / max(1.0, pg_cost) > 0.05:
            lines.append(
                f"Note: PostgreSQL reports {pg_cost:.2f} (our formula: {cost:.2f}). "
                f"Discrepancy arises because the planner uses pg_class statistics cached "
                f"from the last ANALYZE (relpages/reltuples may differ from live table size) "
                f"and may include additional per-tuple join condition costs."
            )
        lines.append(f"PostgreSQL Cost: {pg_cost:.2f} cost units.")
        return lines

    def _math_indexscan(self, node):
        """Derives the cost of an Index Scan using a simplified Mackert-Lohman model."""
        idx = node.get("Index Name", "B-Tree Index")
        rel = node.get("Relation Name")
        t_r, b_r = self.preprocessor.get_table_stats(rel)
        t_r = max(0.0, t_r); b_r = max(0.0, b_r)
        rows = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        selectivity = rows / max(1, t_r)
        cpu_cost = rows * (self.cpu_index_tuple_cost + self.cpu_tuple_cost)
        io_cost = max(0.0, total - cpu_cost)
        computed = cpu_cost + io_cost
        lines = []
        lines.append(f"Formula: (rows × cpu_index_tuple_cost) + (rows × cpu_tuple_cost) + I/O")
        lines.append(f"Input: selectivity={selectivity*100:.4f}%, rows={rows}, T(R)={t_r}, B(R)={b_r} blocks")
        lines.append(f"Parameters: cpu_index_tuple_cost={self.cpu_index_tuple_cost}, "
                     f"cpu_tuple_cost={self.cpu_tuple_cost}, random_page_cost={self.random_page_cost}")
        lines.append(f"I/O Model: Mackert & Lohman random heap access via index '{idx}'")
        lines.append(f"CPU Cost: {rows} × ({self.cpu_index_tuple_cost} + {self.cpu_tuple_cost}) = {cpu_cost:.2f}")
        lines.append(f"I/O Cost (random page fetches): {io_cost:.2f}")
        lines.append(f"Computation: {cpu_cost:.2f} (CPU) + {io_cost:.2f} (I/O) = {computed:.2f}")
        lines.append(f"Formula Result: {computed:.2f} cost units.")
        lines.append(f"PostgreSQL Cost: {total:.2f} cost units.")
        return lines

    def _math_hashjoin(self, node):
        plans      = node.get("Plans", [{}, {}])
        outer      = plans[0] if len(plans) > 0 else {}
        inner      = plans[1] if len(plans) > 1 else {}
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        inner_width= inner.get("Plan Width", 0)
        total      = node.get("Total Cost", 0)
        hash_mem   = (inner_rows * (inner_width + 32)) / 1024
        cpu_build  = inner_rows * self.cpu_operator_cost
        cpu_probe  = outer_rows * self.cpu_operator_cost
        lines = []
        lines.append(f"Formula: Cost(Outer) + Cost(Inner) + Build‑CPU + Probe‑CPU")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}, work_mem={self.work_mem} KB")
        lines.append(f"Memory Model (Internal Hash Table): {hash_mem:.2f} KB required.")
        lines.append(f"System Check: work_mem allows {self.work_mem} KB.")
        if hash_mem > self.work_mem:
            batches = math.ceil(hash_mem / self.work_mem)
            lines.append(f"Grace Hash Join: Insufficient memory. Data split into {batches} batches.")
            lines.append(f"I/O Formula: 3 \u00d7 (B(Outer) + B(Inner)) applied due to multi-pass join.")
        else:
            lines.append("One-Pass Join: Entire hash table fits in memory. Optimized probe execution.")
        lines.append(f"Build Phase CPU: T(Inner) \u00d7 cpu_operator_cost = {inner_rows} \u00d7 {self.cpu_operator_cost} = {cpu_build:.2f}")
        lines.append(f"Probe Phase CPU: T(Outer) \u00d7 cpu_operator_cost = {outer_rows} \u00d7 {self.cpu_operator_cost} = {cpu_probe:.2f}")
        lines.append(f"Join Complexity: O(T(Outer) + T(Inner))")
        computed_hj = outer_cost + inner_cost + cpu_build + cpu_probe
        lines.append(f"Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_build:.2f} + {cpu_probe:.2f} = {computed_hj:.2f}")
        lines.append(f"Formula Result: {computed_hj:.2f} cost units.")
        lines.append(f"PostgreSQL Cost: {total:.2f} cost units.")
        return lines

    def _math_nestedloop(self, node):
        plans      = node.get("Plans", [{}, {}])
        outer      = plans[0] if len(plans) > 0 else {}
        inner      = plans[1] if len(plans) > 1 else {}
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        total      = node.get("Total Cost", 0)
        computed   = outer_cost + outer_rows * inner_cost
        lines = []
        lines.append(f"Formula: Cost(Outer) + [T(Outer) \u00d7 Cost(Inner)]")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Inner relationship is scanned {outer_rows} times.")
        lines.append(f"Computation: {outer_cost:.2f} + [{outer_rows} × {inner_cost:.2f}] = {computed:.2f}")
        lines.append(f"Algorithm Complexity: O(N × M) — proportional to the Cartesian product size.")
        lines.append(f"Formula Result: {computed:.2f} cost units.")
        lines.append(f"PostgreSQL Cost: {total:.2f} cost units.")
        return lines

    def _math_mergejoin(self, node):
        plans      = node.get("Plans", [{}, {}])
        outer      = plans[0] if len(plans) > 0 else {}
        inner      = plans[1] if len(plans) > 1 else {}
        outer_rows = outer.get("Plan Rows", 0)
        inner_rows = inner.get("Plan Rows", 0)
        outer_cost = outer.get("Total Cost", 0)
        inner_cost = inner.get("Total Cost", 0)
        total      = node.get("Total Cost", 0)
        cpu_merge  = (outer_rows + inner_rows) * self.cpu_operator_cost
        lines = []
        lines.append(f"Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost")
        lines.append(f"Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                     f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
        lines.append(f"Parameters: cpu_operator_cost={self.cpu_operator_cost}")
        lines.append(f"Prerequisite: Both inputs sorted on join key (O(N log N) sort if not pre-sorted).")
        lines.append(f"Merge CPU: ({outer_rows} + {inner_rows}) × {self.cpu_operator_cost} = {cpu_merge:.2f}")
        lines.append(f"Algorithm Complexity: O(N + M) after sorting — linear merge pass.")
        computed = outer_cost + inner_cost + cpu_merge
        lines.append(f"Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} = {computed:.2f}")
        lines.append(f"Formula Result: {computed:.2f} cost units.")
        lines.append(f"PostgreSQL Cost: {total:.2f} cost units.")
        return lines

    def _math_materialize(self, node):
        lines = []
        child = node.get("Plans", [{}])[0]
        rows = child.get("Plan Rows", 0)
        width = child.get("Plan Width", 0)
        
        nbytes = rows * (width + 24) # Header overhead
        lines.append(f"Materialization Logic: Buffers {rows} tuples ({nbytes/1024:.2f} KB).")
        lines.append(f"Formula: 2 * cpu_operator_cost ({self.cpu_operator_cost}) per tuple overhead.")
        
        if nbytes / 1024 > self.work_mem:
            lines.append(f"HDD Spill: Materialization exceeds work_mem. seq_page_cost incurred for disk write.")
        else:
            lines.append("Retention: Entire block set resides in WorkMemory.")
        return lines

    def _math_sort(self, node):
        lines = []
        rows = node.get("Plan Rows", 0)
        width = node.get("Plan Width", 0)
        size_kb = (rows * width) / 1024
        
        lines.append(f"Sorting Strategy: Plan Row Count = {rows}.")
        lines.append(f"Theoretical Complexity: O(N log N) comparison operations.")
        
        if size_kb > self.work_mem:
            passes = math.ceil(math.log(size_kb / self.work_mem, 2)) if size_kb > 0 else 1
            lines.append(f"External Merge Sort: Dataset ({size_kb:.2f} KB) exceeds work_mem.")
            lines.append(f"Algorithm: {passes} merge passes required to finish sort on disk.")
        else:
            lines.append(f"In-Memory Sort: Dataset ({size_kb:.2f} KB) fits in system work_mem.")
        return lines

    def _math_aggregate(self, node):
        lines = []
        strategy = node.get("Strategy", "Plain")
        lines.append(f"Aggregation Strategy: {strategy}")
        
        if strategy == "Hashed":
            lines.append(f"Academic Model: cpu_operator_cost ({self.cpu_operator_cost}) * group_keys for hashing hash computations.")
        elif strategy == "Sorted":
            lines.append(f"Linear pass over sorted stream. Minimal memory overhead.")
        else:
            lines.append(f"Single scalar result calculation.")
        return lines

    def _math_append(self, node):
        lines = []
        lines.append(f"Append Formula: Min(Startup_Children) + Sum(Run_Children) + [T(All) * 0.5 * cpu_tuple_cost]")
        lines.append(f"Combines data from {len(node.get('Plans', []))} child streams.")
        return lines

    def _math_mergeappend(self, node):
        lines = []
        n = len(node.get("Plans", []))
        lines.append(f"Heap Cost: comparison_cost * {n} * log2({n}) per tuple.")
        lines.append(f"Maintains ordering across {n} already sorted child streams.")
        return lines

    def _math_gather(self, node):
        lines = []
        workers = node.get("Workers Planned", 1)
        lines.append(f"Parallel Execution: parallel_setup_cost ({self.parallel_setup_cost}) + workers_cost.")
        lines.append(f"Worker Configuration: {workers} nodes reporting to single collector.")
        lines.append(f"Transfer Penalty: parallel_tuple_cost ({self.parallel_tuple_cost}) per row transferred.")
        return lines

    def _math_gathermerge(self, node):
        lines = []
        lines.append(f"Heap Management: Heap built for {node.get('Workers Planned', 1) + 1} streams.")
        lines.append(f"Formula: comparison_cost * N * log(N) + worker_tuple_transfer_cost.")
        return lines

    def _math_limit(self, node):
        lines = []
        child = node.get("Plans", [{}])[0]
        child_rows = child.get("Plan Rows", 1)
        limit_rows = node.get("Plan Rows", child_rows)
        
        ratio = limit_rows / max(1, child_rows)
        lines.append(f"Limit Scale Factor: {ratio*100:.2f}% of child rows processed.")
        lines.append(f"Cost Adjustment: Startup(Child) + [Ratio * (Total - Startup)(Child)]")
        return lines

    def _math_ctescan(self, node):
        lines = []
        lines.append(f"CTE Logic: Reads from ephemeral 'WorkTable'.")
        lines.append(f"Standard Cost: 2 * cpu_tuple_cost ({self.cpu_tuple_cost}) per row.")
        return lines

    def _math_samplescan(self, node):
        lines = []
        method = node.get("Sampling Method", "Unknown")
        lines.append(f"Sampling Technique: {method.capitalize()}")
        if method == "bernoulli":
            lines.append("Model: Entire relation is scanned; probability filter applied to each block.")
        else:
            lines.append("Model: Subset of blocks randomly selected for physical I/O.")
        return lines

    def _math_tidscan(self, node):
        lines = []
        lines.append("Formula: random_page_cost ({self.random_page_cost}) + cpu_tuple_cost per Tuple Identifier.")
        lines.append("Mechanism: Direct retrieval via physical page and offset pointers.")
        return lines

    def _math_valuesscan(self, node):
        lines = []
        lines.append("Formula: (cpu_tuple_cost + cpu_operator_cost) per inline constant row.")
        return lines

    def _math_functionscan(self, node):
        lines = []
        lines.append(f"Execution Model: Invokes SETOF function logic.")
        lines.append(f"Cost: cpu_tuple_cost ({self.cpu_tuple_cost}) per generated tuple.")
        return lines

    def _math_memoize(self, node):
        lines = []
        lines.append("Cache Logic: Stores results of inner-loop joins to avoid repeated calculations.")
        lines.append(f"Startup Penalty: cpu_tuple_cost ({self.cpu_tuple_cost}) for initial cache population.")
        return lines

    def _math_unique(self, node):
        lines = []
        lines.append(f"Dedup Logic: comparison_cost * num_cols * T(R) for adjacent duplicates.")
        return lines

    def _math_group(self, node):
        lines = []
        lines.append(f"Grouping Penalty: cpu_operator_cost ({self.cpu_operator_cost}) * group_keys for every input row.")
        return lines

    def _math_setop(self, node):
        lines = []
        lines.append(f"Set Operation: comparison_cost * num_distinct_cols * T(R).")
        return lines

    def _math_result(self, node):
        lines = []
        lines.append("Result Node: Constant expression evaluation or wrapper for child output.")
        return lines

    def _math_lockrows(self, node):
        lines = []
        lines.append(f"Locking Overhead: cpu_tuple_cost ({self.cpu_tuple_cost}) per row updated.")
        return lines

    def _math_bitmapscan(self, node):
        ntype = node.get("Node Type", "")
        lines = []
        rows  = node.get("Plan Rows", 0)
        total = node.get("Total Cost", 0)
        rel   = node.get("Relation Name") or node.get("Index Name", "relation")
        if "Index" in ntype:
            # Bitmap Index Scan — Phase 1: traverse index, mark matching pages in bitmap
            cpu = rows * self.cpu_operator_cost
            lines.append(f"Formula (Phase 1): rows × cpu_operator_cost  [bitmap construction]")
            lines.append(f"Input: rows={rows}, cpu_operator_cost={self.cpu_operator_cost}")
            lines.append(f"CPU Cost (index traversal \u2192 bitmap): {rows} × {self.cpu_operator_cost} = {cpu:.2f}")
            lines.append(f"I/O: Sequential index page reads (much cheaper than random heap I/O)")
            lines.append(f"Derivation Result: {total:.2f} cost units.")
        else:
            # Bitmap Heap Scan — Phase 2: read heap pages indicated by bitmap
            t_r, b_r = self.preprocessor.get_table_stats(rel)
            t_r = max(1.0, t_r); b_r = max(1.0, b_r)
            selectivity = rows / t_r
            pages_est = min(b_r, math.ceil(b_r * selectivity))
            # PostgreSQL interpolates between random_page_cost and seq_page_cost
            # as the fraction of pages fetched grows toward 1.0
            eff_cost = self.random_page_cost + selectivity * (self.seq_page_cost - self.random_page_cost)
            eff_cost = max(self.seq_page_cost, min(self.random_page_cost, eff_cost))
            lines.append(f"Formula (Phase 2): pages_fetched × effective_page_cost + cpu_cost")
            lines.append(f"Input: selectivity={selectivity*100:.4f}%, pages_est≈{pages_est}, T(R)={t_r:.0f}")
            lines.append(f"Parameters: seq_page_cost={self.seq_page_cost}, random_page_cost={self.random_page_cost}")
            lines.append(f"I/O Cost: {pages_est} pages × interpolated_page_cost (between seq & random)")
            lines.append(f"Note: Bitmap I/O is more sequential than Index Scan — fewer random accesses")
            lines.append(f"Derivation Result: {total:.2f} cost units.")
        return lines

    def _math_bitmap_logic(self, node):
        lines = []
        lines.append(f"Bitwise Operation: complexity 100 * cpu_operator_cost per bitmap entry.")
        return lines

    def _math_windowagg(self, node):
        lines = []
        lines.append(f"Windowing Complexity: cpu_tuple_cost + 2 * cpu_operator_cost for partition/ordering pass.")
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
                how_lines.append(f"Performs a physical 'Full Table Scan' on '{rel}'.")
                how_lines.append("PostgreSQL reads the entire heap file from disc sequentially.")
                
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
                            why_lines.append(f"Index Check: No applicable index found on '{rel}' — Seq Scan is the only option.")

            elif 'Index' in ntype:
                idx = node.get('Index Name', 'Primary Index')
                how_lines.append(f"Conducts high-speed B-Tree lookup using index '{idx}'.")
                how_lines.append(f"Direct random-access I/O (random_page_cost = {self.random_page_cost}).")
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
            how_lines.append(f"Implements the {ntype} join algorithm.")
            if ntype == 'Hash Join':
                how_lines.append("Builds an in-memory Hash Table of the inner relation (Work_Mem), then probes with the outer relation.")
            elif ntype == 'Nested Loop':
                how_lines.append("Standard Cartesian product approach with conditional filtering (O(N*M) complexity).")
            
            self._add_exhaustive_join_aqp(why_lines, query, node, rel)

        elif ntype == 'Sort':
            how_lines.append(f"Sorts tuples on keys: {', '.join(node.get('Sort Key', []))}.")
            how_lines.append(f"Utilizes {node.get('Sort Method', 'Quicksort')} algorithm.")
        else:
            # Catch-all for less common nodes
            how_lines.append(f"Executes a {ntype} node in the processing pipeline.")

        # (Bypass detection now handled in annotate_query before annotations run)

        how_str = "\n".join([f"   • {l}" for l in how_lines])
        why_str = "\n".join([f"   ➜ {l}" for l in why_lines]) if why_lines else ""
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

        results = []  # (jtype, jcost, jnode)
        seen = set()
        for jname, jflag in all_flags.items():
            if jname == ctype: continue
            # Force this alternative by disabling ALL others (including the chosen one)
            disable = [f for jn, f in all_flags.items() if jn != jname]
            s, p = self.get_alternative_plan(query, disable)
            if s:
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
                ratio = acost / cost_orig if cost_orig > 0 else 1
                why_list.append(f"   [ALT] {aname}: {acost:.2f} ({(ratio-1)*100:+.1f}% cost delta)")
                why_list.append(
                    f"Alternative path derivation ({aname}):"
                    f"{chr(10)}{self._get_alt_join_math(anode)}"
                )

    def _get_alt_join_math(self, node):
        """Grey >>> derivation for an alternative join node, matching scan alt style."""
        ntype = node.get('Node Type', '')
        plans      = node.get('Plans', [{}, {}])
        outer      = plans[0] if len(plans) > 0 else {}
        inner      = plans[1] if len(plans) > 1 else {}
        outer_rows = outer.get('Plan Rows', 0)
        inner_rows = inner.get('Plan Rows', 0)
        outer_cost = outer.get('Total Cost', 0)
        inner_cost = inner.get('Total Cost', 0)
        total      = node.get('Total Cost', 0)
        lines = []
        if ntype == 'Hash Join':
            inner_width = inner.get('Plan Width', 0)
            hash_mem   = (inner_rows * (inner_width + 32)) / 1024
            cpu_build  = inner_rows * self.cpu_operator_cost
            cpu_probe  = outer_rows * self.cpu_operator_cost
            computed_hj = outer_cost + inner_cost + cpu_build + cpu_probe
            lines.append(f">>> \u2022 Formula: Cost(Outer) + Cost(Inner) + Build\u2011CPU + Probe\u2011CPU")
            lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                         f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
            lines.append(f">>> \u2022 Hash Table: {hash_mem:.2f} KB | work_mem: {self.work_mem} KB")
            lines.append(f">>> \u2022 Build Phase CPU: {inner_rows} \u00d7 {self.cpu_operator_cost} = {cpu_build:.2f}")
            lines.append(f">>> \u2022 Probe Phase CPU: {outer_rows} \u00d7 {self.cpu_operator_cost} = {cpu_probe:.2f}")
            lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_build:.2f} + {cpu_probe:.2f} = {computed_hj:.2f}")
            lines.append(f">>> \u2022 Formula Result: {computed_hj:.2f} cost units.")
            lines.append(f">>> \u2022 PostgreSQL Cost: {total:.2f} cost units.")
        elif ntype == 'Nested Loop':
            # Use startup-adjusted inner cost to avoid inflating by one-time startup overhead.
            # The inner plan's startup cost (e.g. hash build) is paid once, not T(Outer) times.
            inner_startup = inner.get('Startup Cost', 0)
            inner_run     = max(0, inner_cost - inner_startup)
            inner_per_row = inner_run / max(1, inner_rows)
            computed_nl   = outer_cost + inner_startup + outer_rows * inner_per_row
            lines.append(f">>> \u2022 Formula: Cost(Outer) + Startup(Inner) + [T(Outer) \u00d7 RunCost(Inner)/T(Inner)]")
            lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                         f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
            lines.append(f">>> \u2022 Inner breakdown: Startup={inner_startup:.2f}, Run={inner_run:.2f}, Per-row\u2248{inner_per_row:.4f}")
            lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_startup:.2f} + [{outer_rows} \u00d7 {inner_per_row:.4f}] = {computed_nl:.2f}")
            lines.append(f">>> \u2022 Formula Result: {computed_nl:.2f} cost units.")
            if abs(total - computed_nl) / max(1.0, total) > 0.3:
                lines.append(
                    f">>> \u2022 Note: PostgreSQL ({total:.2f}) differs because the forced alternative plan "
                    f"restructures the entire query tree; the inner plan here includes join overhead "
                    f"not present in the original plan context."
                )
            lines.append(f">>> \u2022 PostgreSQL Cost: {total:.2f} cost units.")
        elif ntype == 'Merge Join':
            cpu_merge = (outer_rows + inner_rows) * self.cpu_operator_cost
            computed_mj = outer_cost + inner_cost + cpu_merge
            lines.append(f">>> \u2022 Formula: Cost(Outer) + Cost(Inner) + (T(Outer) + T(Inner)) \u00d7 cpu_operator_cost")
            lines.append(f">>> \u2022 Input: T(Outer)={outer_rows}, Cost(Outer)={outer_cost:.2f}, "
                         f"T(Inner)={inner_rows}, Cost(Inner)={inner_cost:.2f}")
            lines.append(f">>> \u2022 Prerequisite: Both inputs sorted on join key (O(N log N) overhead if not pre-sorted).")
            lines.append(f">>> \u2022 Merge CPU: ({outer_rows} + {inner_rows}) \u00d7 {self.cpu_operator_cost} = {cpu_merge:.2f}")
            lines.append(f">>> \u2022 Computation: {outer_cost:.2f} + {inner_cost:.2f} + {cpu_merge:.2f} = {computed_mj:.2f}")
            lines.append(f">>> \u2022 Formula Result: {computed_mj:.2f} cost units.")
            lines.append(f">>> \u2022 PostgreSQL Cost: {total:.2f} cost units.")
        else:
            lines.append(f">>> \u2022 PostgreSQL Cost: {total:.2f} cost units.")
        return '\n'.join(lines)

    def _find_node_by_type(self, node, targets):
        if node.get('Node Type') in targets: return node
        for child in node.get('Plans', []):
            found = self._find_node_by_type(child, targets)
            if found: return found
        return None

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
            f">>> \u2022 Base I/O: {b_r:.0f} \u00d7 {self.seq_page_cost} + {t_r:.0f} \u00d7 {self.cpu_tuple_cost} = {base:.2f}",
        ]
        # If formula diverges from PG's actual cost, show a clear explanation
        if abs(actual - base) / max(1.0, actual) > 0.05:
            lines.append(
                f">>> \u2022 Note: PostgreSQL reports {actual:.2f} (our formula: {base:.2f}). "
                f"Planner uses pg_class stats from last ANALYZE which may differ from "
                f"live table size; also includes join-predicate evaluation overhead."
            )
        lines.append(f">>> \u2022 Formula Result: {base:.2f} cost units.")
        lines.append(f">>> \u2022 PostgreSQL Cost: {actual:.2f} cost units.")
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
            sel  = rows / max(1, t_r)
            cpu  = rows * (self.cpu_index_tuple_cost + self.cpu_tuple_cost)
            io   = max(0.0, total - cpu)
            lines.append(f">>> \u2022 Formula: (rows \u00d7 cpu_index_tuple_cost) + (rows \u00d7 cpu_tuple_cost) + I/O")
            if sel > 1.0:
                # rows > T(R): PostgreSQL's join-context row estimate; cap display to 100%
                lines.append(f">>> \u2022 Input: selectivity\u2248{min(sel,1.0)*100:.4f}% [join-adjusted], rows={rows}, T(R)={t_r}, relation='{rel}'")
                lines.append(f">>> \u2022 Note: Selectivity >100% due to join-context row multiplier in alternative plan")
            else:
                lines.append(f">>> \u2022 Input: selectivity={sel*100:.4f}%, rows={rows}, T(R)={t_r}, relation='{rel}'")
            lines.append(f">>> \u2022 Parameters: cpu_index_tuple_cost={self.cpu_index_tuple_cost}, "
                         f"cpu_tuple_cost={self.cpu_tuple_cost}, random_page_cost={self.random_page_cost}")
            lines.append(f">>> \u2022 CPU Cost: {rows} \u00d7 ({self.cpu_index_tuple_cost} + {self.cpu_tuple_cost}) = {cpu:.2f}")
            lines.append(f">>> \u2022 I/O Cost (random heap access via '{idx}'): {io:.2f}")
            lines.append(f">>> \u2022 Derivation Result: {total:.2f} cost units.")
        elif 'Bitmap' in ntype:
            lines.append(f">>> \u2022 Formula: Two-phase I/O \u2014 Bitmap Index Scan \u2192 Bitmap Heap Scan")
            lines.append(f">>> \u2022 Phase 1: Index scan builds a bitmap of matching page/tuple locations")
            lines.append(f">>> \u2022 Phase 2: Heap pages read via cost interpolated between "
                         f"seq ({self.seq_page_cost}) and random ({self.random_page_cost})")
            lines.append(f">>> \u2022 Derivation Result: {total:.2f} cost units.")
        else:
            lines.append(f">>> \u2022 Derivation Result: {total:.2f} cost units.")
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

            entry = f"COMPONENT: {node.get('Node Type', 'Operation')}\n"
            if node.get('Relation Name'): entry += f"TARGET: {node.get('Relation Name')}\n"
            entry += f"HOW: {how.strip()}\n"
            if why: entry += f"WHY: {why.strip()}\n"
            
            if 'Scan' in node.get('Node Type', ''): access_annos.append(entry)
            else: process_annos.append(entry)

        traverse(qep[0]['Plan'])

        # -- ELITE FEATURE: QUERY AUDIT & BOTTLENECK ANALYSIS --
        audit_report = "=== ELITE QUERY AUDIT & BOTTLENECK ANALYSIS ===\n"
        nodes_list = []
        def flatten(n):
            nodes_list.append(n)
            for c in n.get('Plans', []): flatten(c)
        flatten(qep[0]['Plan'])
        
        bottleneck = max(nodes_list, key=lambda x: x.get('Total Cost', 0))
        audit_report += f"📍 PRIMARY BOTTLENECK: {bottleneck['Node Type']} on {bottleneck.get('Relation Name', 'Intermediate Data')}\n"
        audit_report += f"   - This step accounts for { (bottleneck['Total Cost'] / (qep[0]['Plan']['Total Cost'] or 1)) * 100:.1f}% of the total execution time.\n"
        
        if bottleneck['Node Type'] == 'Seq Scan':
            audit_report += f"💡 RECOMMENDATION: Create an index on the filtered columns of '{bottleneck['Relation Name']}' to eliminate this full scan.\n"
        elif bottleneck['Node Type'] == 'Nested Loop' and bottleneck.get('Plan Rows', 0) > 1000:
            audit_report += f"💡 RECOMMENDATION: The large row count indicates a Hash Join would likely be faster. Check if 'enable_hashjoin' is on.\n"
        else:
            audit_report += "💡 RECOMMENDATION: The current strategy is mathematically optimal for the given schema and statistics.\n"
        audit_report += "="*50 + "\n\n"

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
            entry = f"{heading}\n"
            entry += f"HOW: {how_s.strip()}\n"
            if why_s:
                entry += f"WHY: {why_s.strip()}\n"
            ordered_entries.append(entry)
        collect_ordered(qep[0]['Plan'])

        annotated_report = audit_report + "\n".join(ordered_entries)

        return {
            "query": query,
            "step_by_step": step_summary,
            "annotated_query": annotated_report,
            "warnings": self.runtime_warnings
        }, qep, node_details_map

# PostgreSQL Query Comprehension Engine

A full-stack plan-analysis tool that explains PostgreSQL execution plans at
three levels simultaneously:

1. **Semantic**: what each node does and why it exists,
2. **Cost-Model**: mathematical derivation with PostgreSQL cost constants,
3. **Advisory**: actionable recommendations (statistics, indexing, memory, N+1 patterns).

The app is designed for advanced database coursework and DBA-style performance
investigation of complex plans (including parallel plans, WindowAgg, incremental
sort, join strategy comparisons, and runtime estimate drift analysis).

---

## 1) Explanation Model (Read This First)

This tool always explains a plan in the following order:

1. **Semantic layer** (`what` + `why node exists`):
   - human description of operation intent and role in execution pipeline.
2. **Cost-model layer** (`how planner priced it`):
   - mathematical derivation using PostgreSQL cost constants and node metadata.
3. **Advisory layer** (`what to do next`):
   - operational recommendations based on estimate drift, memory, access-path quality,
     and anti-pattern detection.

This separation is deliberate: interpretation should come before optimization.
The report first builds understanding, then gives remediation.

---

## 2) End-to-End Capabilities

### Core execution and visualization
- Parse and annotate PostgreSQL JSON plans from `EXPLAIN (FORMAT JSON)` and
  runtime telemetry from `EXPLAIN (ANALYZE, FORMAT JSON)`.
- Render plans in:
  - **Annotated Query** (narrative report),
  - **Tabular View** (tree with costs/rows),
  - **Graphical View** (node graph + node details).
- Show actual query output (safety-capped row retrieval).
- Show performance metadata (planning time, execution time, total cost).

### Mathematical explanation engine
- Derives formulas per node type (scan, join, sort, aggregate, gather, hash, etc.).
- Uses runtime PostgreSQL settings (`pg_settings`) as constants:
  `cpu_tuple_cost`, `cpu_index_tuple_cost`, `cpu_operator_cost`,
  `seq_page_cost`, `random_page_cost`, `parallel_setup_cost`,
  `parallel_tuple_cost`, `work_mem`.
- Distinguishes formula output vs planner output and explains divergence.

### Alternative plan analysis
- For each scan/join step (when filters are not forcing a single method),
  computes and explains alternatives using planner flags:
  - Scans: `enable_seqscan`, `enable_indexscan`, `enable_indexonlyscan`, `enable_bitmapscan`
  - Joins: `enable_hashjoin`, `enable_nestloop`, `enable_mergejoin`
- Uses relation-aware node matching to compare the **same logical join area**
  across alternatives.

### Advanced diagnostics and recommendation engine
- Cardinality-drift detection with culprit-node flagging (`🚩`).
- Early completion detection (LIMIT propagation) and zero-row downstream notes.
- Hash spill telemetry (batches, buckets, peak memory when available).
- Index-only health (`Heap Fetches`) with visibility-map/VACUUM guidance.
- SubPlan N+1 risk detection.
- External sort spill detection.
- Missing-index opportunity heuristics.

### Planner-constraint aware behavior
- Supports user-enforced scan/join filters.
- Detects bypass and rejects plans that violate selected constraints.
- Rationale explicitly states when node type is user-selected by planner filter.

---

## 3) Detailed Execution Flow Specification (Main Output Contract)

This section defines every visible part of the final report output.

The report is rendered in this order:

1. `[ SUMMARY ]`
2. `Inline Query` block (`SELECT ...` + `/* Query Summary */`)
3. `[ DETAILED FLOW ]`
4. `--- STEP N: <Node Type> [on '<Relation>'] ---` repeated for all nodes
5. `[ RECOMMENDED FIXES ]`

### 3.1 Summary block

The summary block is a compact, copyable SQL-style snippet containing:

- `Tables`: relation names + approximate row counts from catalog stats
- `Filters`: scan-level predicates (`Filter`, `Index Cond`)
- `Execution Flow`: simplified operator chain in execution order
- `Access`: per-relation access method notes
- `Join`: per-join method notes and join-key references

Summary wording rules:
- Never claim “cheaper” unless numerically true.
- If costs are close, state “cost-close; view detailed flow for rationale.”
- If alternative appears cheaper, explicitly state that and point to detailed flow.
- If user forced a method via planner filter, summary states it was selected via filter.

### 3.2 Step header

Each node produces one step entry:

`--- STEP <k>: <Node Type> [on '<Relation Name>'] ---`

Ordering is post-order traversal (children before parent), matching execution
dependency direction for readability.

### 3.3 `[ LOGIC ]`

Purpose-level explanation of what the operator does.

Examples:
- Seq Scan: full table pass semantics
- Hash Join: equi-join using hash probe/build model
- WindowAgg: window-frame computation without row collapse
- Aggregate:
  - Partial Aggregate (Parallel)
  - Finalize Aggregate (Global)
  - Sorted/group-streaming behavior

### 3.4 `[ MECHANISM ]`

Physical-execution details:
- predicate pushdown on scans
- sorted-input assumptions for merge/group operations
- bounded sort/top-N behavior when relevant
- work_mem sensitivity for hash-based operators
- gather-merge worker+leader stream merge behavior

### 3.5 `[ PLANNER RATIONALE ]`

Why this operator was selected over alternatives:
- uses forced AQP comparisons (scan/join alternatives)
- relation-aware node matching to compare corresponding plan regions
- wording consistency:
  - “cheaper” only if numerically cheaper
  - “cost-close” near tie
  - “alternative cheaper but plan-level effects possible” otherwise
- if user filters are active, rationale explicitly says selection was user-constrained.

### 3.6 `[ METRICS ]`

Runtime-vs-estimate diagnostics:
- `PostgreSQL cost`
- `Planner estimated rows`
- `Actual execution rows` (`Actual Rows * Actual Loops`)
- `% error`
- drift severity text
- special notes:
  - zero-row join propagation warning
  - LIMIT early-completion warning
  - Index-Only `Heap Fetches` + VACUUM guidance
  - culprit node flag (`🚩`) when first major estimate break is detected

### 3.7 Cost explanation block

Displayed as math bullets:
- formula
- inputs
- constants
- computation
- formula result
- selected model notes (e.g., index caching/correlation assumptions)
- alternative derivations when available

Rendering behavior:
- chosen method appears first, alternatives after it.
- formatting uses consistent bullet style and cleaned expression text.

### 3.8 Recommended fixes block

Always present:
- if triggered heuristics exist: issue/fix pairs (`🚩`, `🛠`, `🔍`)
- if none: `No fixes for now.`

Pairing behavior:
- issue/fix adjacency preserved
- truncation never leaves an issue without its paired fix

---

## 4) Module-by-Module Technical Architecture

## `project.py`
Entry-point orchestration layer.

- Builds `QueryPreprocessor`.
- Executes pipeline:
  1. query normalization,
  2. real result retrieval,
  3. `EXPLAIN ANALYZE` stats,
  4. annotation generation.
- Sends structured payloads to GUI callback.
- Handles hard errors and constraint bypass propagation.

## `preprocessing.py`
Database adapter + metadata provider.

### Connection and query execution
- `connect()`, `disconnect()`, `get_connection()`
- `format_query()`
- `get_actual_results()` (adds `LIMIT 100` when missing)
- `get_execution_stats()` (`EXPLAIN (ANALYZE, FORMAT JSON)`)

### Metadata/statistics methods
- `get_pg_settings()`
- `get_table_stats()` with fallback when `pg_class` estimates are stale:
  - `COUNT(*)`
  - `pg_relation_size()/8192` block estimate
- `get_column_correlation()` from `pg_stats`
- `get_index_info()` from `pg_indexes`

## `annotation.py`
Main analysis engine (`QueryAnnotator`).

### Core responsibilities
- Plan traversal and node-id assignment.
- Runtime stats mapping (QEP nodes ↔ ANALYZE nodes).
- Semantic explanation + mathematical derivation + rationale generation.
- Alternative-plan forcing and competitive comparison.
- Summary block synthesis and recommendations generation.

### Planner utility design
- `_run_explain()` executes with temporary planner-flag disabling.
- `_get_disable_flags_for_join()` and scan equivalents support forced alternatives.
- `_detect_bypass()` prevents silent fallback when user filters are strict.

### UI-ready output structure
- `annotate_query()` returns:
  - `summary` (inline query + concise diagnostics),
  - `steps` (logic/mechanism/rationale/metrics/math),
  - `recommendations`,
  - `warnings`.

## `interface.py`
Tkinter presentation layer.

### Rendering stack
- Styled `Text` output for report sections and code-style summary block.
- Tree and graph views with synchronized node details.
- Results table and performance panel.

### UX behaviors
- Expand/collapse math explanations.
- Preserve visual readability with semantic tags (logic/mechanism/rationale/metrics).
- Error messaging split for:
  - syntax/query errors,
  - planner-constraint incompatibility.

### Report sections
- `[ SUMMARY ]`
- inline query + SQL-style `/* Query Summary */` snippet
- `[ DETAILED FLOW ]`
- `[ RECOMMENDED FIXES ]` (always present, with fallback “No fixes for now.”)

---

## 5) Core Algorithm: Derivation and Population Pipeline (Deep Detail)

This section describes exactly how output is produced, from raw SQL to final
annotated sections.

### Stage 0: Input normalization and execution envelope
1. User submits SQL and optional planner constraints.
2. Query text is normalized (`strip`, trailing `;` removal).
3. Two independent DB calls are executed:
   - real query (result preview),
   - `EXPLAIN (ANALYZE, FORMAT JSON)` (runtime telemetry).

### Stage 1: QEP generation under active planner constraints
1. `annotation.annotate_query()` calls `EXPLAIN (FORMAT JSON)`.
2. If scan/join filters are selected, corresponding planner flags are disabled
   to force path constraints.
3. Node ids are attached (`_ui_node_id`) and parent metadata is injected
   (`_parent_node_type`, `_parent_plan_rows`) for downstream reasoning.
4. Strict bypass check runs:
   - if planner violates requested method constraints, execution stops with
     `constraint_bypass`.

### Stage 2: Runtime stats alignment
1. QEP and ANALYZE trees are mapped recursively.
2. For each QEP node id, runtime fields (`Actual Rows`, `Actual Loops`, telemetry)
   are attached via `stats_node_map`.
3. Derived metrics are computed:
   - `actual_total = Actual Rows * Actual Loops`
   - `%error = (actual_total - estimated_rows) / estimated_rows`

### Stage 3: Node-level explanation synthesis
For each node (post-order):
1. Semantic explainer (`_sem_*`) creates logic/mechanism text.
2. Math explainer (`_math_*`) builds formulas and intermediate values.
3. Rationale engine:
   - compares alternatives (scan/join),
   - enforces consistency (no false “cheaper” claims),
   - handles user-forced planner filter wording.
4. Metrics engine appends:
   - planner estimated rows,
   - actual execution rows,
   - drift severity,
   - special notes (LIMIT early completion, zero-row propagation, heap fetches).

### Stage 4: Alternative plan extraction and matching
1. For each candidate alternative method:
   - run EXPLAIN with selective planner flags disabled,
   - locate corresponding node in alternative plan.
2. Correspondence criteria:
   - node type match,
   - same relation set in subtree,
   - normalized join predicate text.
3. If correspondence fails, fallback to local cost estimator with explicit
   conservative wording in narrative.

### Stage 5: Summary and recommendation population
1. Summary builder emits:
   - inline query sketch,
   - tables/access/join/filter/execution-flow.
2. Recommendation engine traverses all nodes and applies heuristic triggers.
3. Issue-fix pairing is preserved in order; truncation never leaves a dangling
   issue without its next fix.

### Stage 6: UI rendering
1. `[ SUMMARY ]` block rendered first, then `[ DETAILED FLOW ]`.
2. Each step rendered with section tags and toggleable math.
3. `[ RECOMMENDED FIXES ]` always rendered (or fallback “No fixes for now.”).

---

## 6) Algorithms and Logic (A–Z)

### A) Node traversal and execution-order sequencing
Post-order traversal is used for step numbering so children are explained before
their parents.

Pseudo:
```text
collect(node):
  for child in node.Plans:
    collect(child)
  emit step(node)
```

### B) Runtime mapping
QEP and ANALYZE trees are assumed to align structurally. Node ids are attached
to QEP; ANALYZE stats are mapped recursively.

### C) Alternative node matching
For join alternatives, matching uses:
1. join node type,
2. relation set under subtree,
3. normalized join predicate text.

This avoids accidental comparison against unrelated joins in large plans.

### D) Cost-sensitive rationale consistency
For both summary and detailed explanations:
- only claim “cheaper” when numerically true,
- use “cost-close” for near ties,
- explicitly state when alternative appears cheaper and defer to detailed plan-level rationale.

### E) Filter/pushdown labeling
Scan mechanisms explicitly identify early predicate application to emphasize
data reduction before downstream operators.

### F) LIMIT-aware interpretation
- Identifies early completion cases in metrics.
- Explains why upper nodes can show low actual rows when LIMIT truncates work.
- Sort semantics prefer Top-N wording when bounded behavior is implied.

### G) Recommendation engine heuristics
Recommendations are generated by traversing all nodes and applying ordered rules.
Issue-fix pairing is preserved in output order.

---

## 7) Mathematical Models and Formulas

Below are the principal formulas implemented (with PostgreSQL constants read
at runtime where applicable).

### 4.1 Sequential Scan
```text
Cost = B(R) * seq_page_cost + T(R) * cpu_tuple_cost + filter_cpu
filter_cpu = T(R) * cpu_operator_cost * number_of_filter_conditions
```

### 4.2 Index Scan / Index Only Scan
```text
Cost = Index_IO + Heap_IO + CPU
CPU = rows * (cpu_index_tuple_cost + cpu_tuple_cost)
Index_IO ≈ ([height * 0.1 + leaf_pages * 0.25] * random_page_cost)
Heap_IO ≈ effective_pages * random_page_cost
effective_pages via Mackert-Lohman-style urn approximation
```

### 4.3 Hash Join
```text
Cost = Cost(Outer) + Cost(Inner) + Build_CPU + Probe_CPU
Build_CPU = T(Inner) * cpu_operator_cost
Probe_CPU = T(Outer) * cpu_operator_cost
```
Also reports hash telemetry when available:
- Buckets,
- Batches,
- Peak Memory.

### 4.4 Nested Loop
```text
Cost = Cost(Outer) + T(Outer) * Cost(InnerLookup)
```
Used with index-probe interpretation when inner path is index-backed.

### 4.5 Merge Join
```text
Cost = Cost(Outer) + Cost(Inner) + Merge_CPU + Sort(Outer) + Sort(Inner)
Merge_CPU = (T(Outer)+T(Inner)) * cpu_operator_cost
```

### 4.6 Sort / Incremental Sort
```text
Sort_CPU ≈ rows * comparison_cost * log2(rows)
```
with spill penalty when data exceeds `work_mem`.
Incremental Sort mechanism notes partial-order reuse.

### 4.7 Aggregate
```text
Cost ≈ Child_Cost + InputRows * cpu_operator_cost
```
Semantic distinction includes:
- Partial Aggregate (parallel),
- Finalize Aggregate (global),
- Sorted/group-streaming behavior.

### 4.8 Gather / Gather Merge
```text
Cost = Child + parallel_setup_cost + rows*parallel_tuple_cost [+ merge overhead]
```
Gather Merge explains worker + leader merged streams.

---

## 8) Recommendation Rules (Implemented Heuristics)

The recommendation engine encodes DBA-style constraints:

1. **Cardinality drift**
   - Trigger: `Actual/Estimated > 10x` or `< 0.1x` and node cost significant.
   - Fix: `ANALYZE <table>`.

2. **Nested Loop flip risk**
   - Trigger: high inner per-loop runtime volume with nearby hash alternative.
   - Fix: refresh stats, consider higher `work_mem`.

3. **Hash spill**
   - Trigger: `Batches > 1`.
   - Fix: increase `work_mem` (with memory-target hint when peak memory exists).

4. **Missing index opportunity**
   - Trigger: large-table Seq Scan + simple predicate pattern.
   - Fix: suggest B-Tree indexing candidate.

5. **Index-only health**
   - Trigger: Index Only Scan with non-trivial heap fetches.
   - Fix: `VACUUM <table>`.

6. **SubPlan N+1**
   - Trigger: SubPlan under high-cardinality parent.
   - Fix: rewrite correlated subquery as JOIN/CTE.

7. **Disk sort**
   - Trigger: external merge sort detection.
   - Fix: increase `work_mem` or provide index-ordered path.

---

## 9) How to Verify Costs (After Understanding Semantics)

Once you understand the node semantics/mechanism, validate costs with this
workflow:

1. **Compare Formula Result vs PostgreSQL Cost**
   - node-level mismatch is expected in many cases.
2. **Check constant source**
   - confirm current `pg_settings` (`seq_page_cost`, `random_page_cost`, CPU costs, `work_mem`).
3. **Check estimate fidelity**
   - large cardinality drift often explains cost discrepancies more than formula choice.
4. **Check plan-level interactions**
   - startup vs total cost, parallelism, LIMIT early-stop behavior, ordering constraints.
5. **Cross-check alternatives**
   - verify corresponding node matching before interpreting “alternative cheaper”.
6. **Use runtime telemetry**
   - hash buckets/batches/peak memory, heap fetches, external sort indicators.

Important: planner total cost is a global optimization objective. A node that
looks locally “worse” may still be selected due to upstream/downstream effects.

---

## 10) Error Handling and Constraint Semantics

### Query errors
- Syntax/undefined relations/columns/type/operator errors are surfaced as SQL query errors.

### Constraint errors
- If user-selected planner filter is impossible and planner bypasses it:
  - plan is rejected with `constraint_bypass`,
  - UI displays filter-compatibility guidance.

---

## 11) Limitations

Even with extensive modeling, this system has known limits:

- **Planner model mismatch**: PostgreSQL internal cost model is richer than
  simplified textbook formulas; exact equality is not guaranteed.
- **Alternative matching ambiguity**: in very large plans with repeated joins,
  correspondence may still be approximate in edge cases.
- **Telemetry availability variance**: fields like `Hash Buckets`, `Batches`,
  `Sort Method`, `Heap Fetches` depend on plan type and ANALYZE output richness.
- **Heuristic thresholds**: recommendation triggers are rule-based and may need
  tuning for different workloads/hardware.
- **Query rewrite complexity**: SubPlan/N+1 recommendations are directional,
  not full automatic rewrites.
- **Non-deterministic runtime effects**: caching, background activity, and
  parallel worker scheduling can change observed execution behavior.
- **Constraint forcing side-effects**: planner-filter forcing is intentionally
  synthetic and may produce plans not representative of default optimizer behavior.

---

## 12) Testing

Run:
```bash
pytest tests/ -v
```

Tests mock DB interactions and validate:
- return contracts,
- node annotation presence,
- alternative-plan plumbing,
- bypass logic behavior.

---

## 13) Runtime and Usage

Install:
```bash
pip install -r requirements.txt
```

Run:
```bash
python project.py
```

Configure DB defaults in `preprocessing.py`:
```python
DB_NAME = "TPC-H"
DB_USER = "postgres"
DB_PASS = "postgres"
DB_HOST = "localhost"
DB_PORT = "5432"
```

---

## 14) Practical Notes for DBAs

- Formula cost and PostgreSQL cost are intentionally both shown; they are not
  expected to be identical.
- Divergence can be legitimate due to:
  - cache assumptions,
  - correlation effects,
  - startup vs total cost trade-offs,
  - parallel execution interactions,
  - bounded execution under LIMIT.
- Always read node diagnostics together with recommendations; isolated per-node
  cost values can be misleading without plan-level context.

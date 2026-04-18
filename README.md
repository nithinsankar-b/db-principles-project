# PostgreSQL Query Comprehension Engine

A desktop tool for **query plan-based SQL comprehension in PostgreSQL**.

Given a SQL query, the system retrieves its PostgreSQL query execution plan (QEP), collects runtime telemetry, compares representative alternative query plans (AQPs), and produces a structured explanation of:

- what each operator is doing,
- how PostgreSQL executes it,
- why the planner selected it over alternatives,
- and what performance fixes may be worth considering.

The app is designed for advanced database coursework and DBA-style performance investigation of complex plans (including parallel plans, WindowAgg, incremental sort, join strategy comparisons, and runtime estimate drift analysis). It is **PostgreSQL-specific** and tested with benchmark datasets such as **TPC-H**, while reducing schema-specific assumptions by fetching metadata dynamically from PostgreSQL system catalogs.

---

## 1) Project Scope

This system is built to support the project requirement of annotating an input SQL query using its QEP and representative AQPs, rather than generating a generic natural-language summary of the plan.

### What the tool does
- Accepts a SQL query from the GUI
- Retrieves the selected QEP using `EXPLAIN (FORMAT JSON)`
- Retrieves runtime statistics using `EXPLAIN (ANALYZE, FORMAT JSON)`
- Generates per-node explanations for:
  - **Logic**
  - **Mechanism**
  - **Planner Rationale**
  - **Metrics**
  - **Mathematical Derivation**
- Forces representative alternative scan and join strategies using PostgreSQL planner flags
- Produces recommendations based on estimate drift, indexing opportunities, memory pressure, and operator-specific runtime indicators
- Visualizes the final analysis in a dynamic, responsive Tkinter GUI featuring:
  - **Summary & SQL Mapper** (Lexical query badging)
  - **Tabular View** (Physical tree navigation)
  - **Graphical View** (Spatial S-curve DAG plotting)
  - **Expert Analysis** (Deep-dive semantic narratives)

### Current implementation boundaries
- PostgreSQL only
- GUI-based desktop application using Tkinter
- Default configuration assumes a local PostgreSQL instance and a database such as `TPC-H` 

---

## 2) Repository Structure

The project follows the required four-file structure:

```text
project.py
annotation.py
preprocessing.py
interface.py
```

### `project.py`
Main entry point and orchestration layer.

Responsibilities:
- starts the Tkinter application,
- connects the GUI callback to the analysis pipeline,
- normalizes the query,
- retrieves real query results,
- collects `EXPLAIN ANALYZE` statistics,
- invokes the annotator,
- returns the final payload to the GUI.

This is the file that should be run to start the software.

### `preprocessing.py`
Database access and metadata layer.

Responsibilities:
- PostgreSQL connection management
- query normalization
- real query execution
- execution-statistics retrieval
- planner and catalog metadata lookup from:
  - `pg_settings`
  - `pg_class`
  - `pg_stats`
  - `pg_indexes`

### `annotation.py`
Core plan-analysis engine.

Responsibilities:
- parse PostgreSQL JSON plan trees,
- attach node ids,
- map runtime statistics back to plan nodes,
- generate semantic and mathematical explanations,
- force representative alternative plans,
- compare chosen operators against alternatives,
- build summary and recommendation output.

### `interface.py`
Advanced GUI Presentation Layer (Highlight Feature).

Responsibilities:
- **Spatial Bounding & S-Curve Routing:** Calculates physical coordinate layouts to draw the Execution DAG with smooth Bezier curves in an interactive canvas.
- **SQL Lexical Tracking:** Uses Regex and Tkinter text-indexing to locate specific relation/join signatures and superimpose colored badges directly onto the raw SQL query.
- **Responsive Layout Management:** Handles complex custom scroll regions, recursive mouse-wheel propagation, and dynamic word-wrapping across nested Tkinter frames.
- **Interactive Toggles:** Manages mathematical expansion toggles, graphical hover tooltips, and comprehensive multi-tab transitions.

---

## 3) Prerequisites

Before running the project, make sure the following are installed:

- **Python 3.10+**
- **PostgreSQL**
- **Tkinter** support for Python
- **psycopg2** or **psycopg2-binary**

```bash
pip install -r requirements.txt
```
If Tkinter is missing from your Python installation, reinstall Python with Tcl/Tk support enabled.

Recommended environment:
- Windows, since the course requirement is based on the Windows platform
- PostgreSQL running locally on `localhost:5432`

## 4) Database Setup

The project requirement allows PostgreSQL with either:

- **TPC-H**, or
- **IMDB**

The current default configuration in `preprocessing.py` is:

```python
DB_NAME = "TPC-H"
DB_USER = "postgres"
DB_PASS = "postgres"
DB_HOST = "localhost"
DB_PORT = "5432"
```

So if you are using TPC-H locally, the quickest path is to create a PostgreSQL database named `TPC-H` and load the benchmark tables into it.

### If you are using TPC-H
Make sure the following tables exist and are populated:

- `region`
- `nation`
- `customer`
- `supplier`
- `part`
- `partsupp`
- `orders`
- `lineitem`

If you generated TPC-H data from `.tbl` files, remember that PostgreSQL expects the trailing `|` at the end of each row to be removed before import.

A safe foreign-key-friendly import order is:

```text
region
nation
part
supplier
partsupp
customer
orders
lineitem
```

### If you are using another PostgreSQL schema
The tool is designed to reduce schema-specific assumptions by reading relation, column, planner, and index metadata dynamically from PostgreSQL catalogs. However, it is still PostgreSQL-specific and assumes PostgreSQL JSON plans and PostgreSQL planner flags.

---

## 5) Running the Application

### Important note
At the moment, the GUI allows the user to choose only:

- **Join Strategy**
- **Scan Method**

It does **not** currently expose database host, port, database name, username, or password fields. Those are taken from `preprocessing.py`.

Open `preprocessing.py` and update the following values if needed:

```python
DB_NAME = "TPC-H"     // database_name
DB_USER = "postgres"  // username
DB_PASS = "postgres"  // password
DB_HOST = "localhost"
DB_PORT = "5432"
```
So if your local PostgreSQL connection differs from the defaults, update `preprocessing.py` before launching the program.

Before starting the application, make sure to run with: 
```bash
pytest tests/ -v
```

this will test mock DB interactions and validate:
- return contracts,
- node annotation presence,
- alternative-plan plumbing,
- bypass logic behavior.

Start the application with:

```bash
python project.py
```

If everything is configured correctly, a Tkinter window will open with:

- an SQL query input panel,
- planner constraint dropdowns,
- a query results panel,
- a performance panel,
- three result tabs:
  - **Annotated Query**
  - **Tabular View**
  - **Graphical View**

---

## 6) Detailed Execution Flow Specification (Main Output Contract)

This section defines every visible part of the final report output.

The report is rendered in this order:

1. `[ SUMMARY ]`
2. `Inline Query` block (`SELECT ...` + `/* Query Summary */`)
3. `[ DETAILED FLOW ]`
4. `--- STEP N: <Node Type> [on '<Relation>'] ---` repeated for all nodes
5. `[ RECOMMENDED FIXES ]`

### 6.1 Summary block

The summary block is a compact, copyable SQL-style snippet containing:

- `Tables`: relation names + approximate row counts from catalog stats
- `Filters`: scan-level predicates (`Filter`, `Index Cond`)
- `Execution Flow`: chained operator sequence in execution order, omitting internal plumbing nodes (e.g. `Hash`, `Materialize`) to cleanly visualize how data tables are accessed and joined.
- `Access`: per-relation access method notes with comprehensive alternative analyses.
- `Join`: per-join method notes with comprehensive alternative analyses and join-key references.

Summary wording rules:
- Dynamically lists **all valid evaluated alternatives** in a natural language string rather than only showing the single best alternative (e.g., "∼1.3x cheaper than Nested Loop, and tied with Merge Join").
- Never claim “cheaper” unless numerically true.
- If costs are close, state “tied with <alternative>.”
- If alternative is cheaper, explicitly state “chosen over <alternative> for whole-plan efficiency” and point to detailed flow.
- If user forced a method via planner filter, summary states it was selected via filter.

### 6.2 Step header

Each node produces one step entry:

`--- STEP <k>: <Node Type> [on '<Relation Name>'] ---`

Ordering is post-order traversal (children before parent), matching execution
dependency direction for readability.

### 6.3 `[ LOGIC ]`

Purpose-level explanation of what the operator does.

Examples:
- Seq Scan: full table pass semantics
- Hash Join: equi-join using hash probe/build model
- WindowAgg: window-frame computation without row collapse
- Aggregate:
  - Partial Aggregate (Parallel)
  - Finalize Aggregate (Global)
  - Sorted/group-streaming behavior

### 6.4 `[ MECHANISM ]`

Physical-execution details:
- predicate pushdown on scans
- sorted-input assumptions for merge/group operations
- bounded sort/top-N behavior when relevant
- work_mem sensitivity for hash-based operators
- gather-merge worker+leader stream merge behavior

### 6.5 `[ PLANNER RATIONALE ]`

Why this operator was selected over alternatives:
- uses forced AQP comparisons (scan/join alternatives)
- relation-aware node matching to compare corresponding plan regions
- wording consistency:
  - “cheaper” only if numerically cheaper
  - “cost-close” near tie
  - “alternative cheaper but plan-level effects possible” otherwise
- if user filters are active, rationale explicitly says selection was user-constrained.

### 6.6 `[ METRICS ]`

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

### 6.7 Cost explanation block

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

### 6.8 Recommended fixes block

Always present:
- if triggered heuristics exist: issue/fix pairs (`🚩`, `🛠`, `🔍`)
- if none: `No fixes for now.`

Pairing behavior:
- issue/fix adjacency preserved
- truncation never leaves an issue without its paired fix

---

## 7) Graphical User Interface (GUI) Visualizations

The tool provides an interactive desktop environment to explore query execution plans. Findings are divided into four distinct tabs for different cognitive abstractions:

### Summary 📋
- **Dynamic SQL Formatting:** Automatically syntax-highlights the executed SQL text.
- **Lexical Node Badging:** Intelligently extracts scanned relations and join condition tokens (both LHS & RHS columns) directly from the underlying QEP text and permanently overlays distinct, color-coded numeric badges onto the exact matching variables within the SQL query text.
- **Responsive Execution Flow:** A top-level dynamic pill summarizing the complete bottom-up execution sequence of table interactions. 

### Tabular View 📊
- **Physical Tree Map:** A conventional expandable `TreeView` representation of the PostgreSQL execution plan.
- **Synchronized Titles:** Tree nodes bypass standard generic names and instead adopt the highly contextual titles generated by the expert engine (e.g., `Hash Join on (o_custkey = c_custkey)`).
- **Quick Metrics:** Sortable columns display absolute estimated cost and row counts at a glance.

### Graphical View 🌿
- **DAG Bounding-Box Rendering:** A 2D spatial canvas rendering of the directed acyclic graph.
- **S-Curve Connectors:** Parent and child nodes are connected using dynamic, smooth Bezier S-curve trajectories rather than sharp polylines.
- **Hover Annotations:** Interacting with graphic nodes highlights them and triggers brief metric tooltip popups.

### Expert Analysis 🔬
- The deep-dive hub. Renders the verbose `LOGIC`, `MECHANISM`, `METRICS`, and `RECOMMENDED FIXES` generated by the annotation engine inside a dynamically wrapping, scrollable card-based UI.

---

## 8) Module-by-Module Technical Architecture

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
Advanced Front-End Tkinter Presentation Engine.

### Rendering stack
- **Card-Based UI Engine:** Embeds a complex hierarchy of `tk.Frame`, `tk.Canvas`, and `tk.Text` widgets inside a primary scrollable window, bypassing standard Tkinter limitations via recursive mouse wheel event bindings.
- **Spatial Graph Plotter:** Given an abstract tree, recursively calculates dynamic `dx/dy` bounding boxes to prevent overlapping nodes, connecting them with smooth `create_line(smooth=True)` S-curve geometries.
- **Lexical Query Annotator:** Parses the structured SQL text, isolating LHS and RHS variables for join conditions, to inject distinct UI badges mapping physical QEP nodes to their exact text origins.
- Synchronized `TreeView` tables and DataGrid performance panels.

### UX behaviors
- Responsive label layout wrapping via dynamic `<Configure>` window event listeners.
- Embedded math expansion toggles for intermediate calculation deep-dives.
- Interactive tooltip detection via localized node bounding-box mapping.
- Graceful error messaging split for syntax vs. planner constraint failures.

---

## 9) Core Algorithm: Derivation and Population Pipeline (Deep Detail)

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

## 10) Algorithms and Logic (A–Z)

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

## 11) Mathematical Models and Formulas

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

## 12) Recommendation Rules (Implemented Heuristics)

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

## 13) How to Verify Costs (After Understanding Semantics)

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

## 14) Error Handling and Constraint Semantics

### Query errors
- Syntax/undefined relations/columns/type/operator errors are surfaced as SQL query errors.

### Constraint errors
- If user-selected planner filter is impossible and planner bypasses it:
  - plan is rejected with `constraint_bypass`,
  - UI displays filter-compatibility guidance.

---

## 15) Limitations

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

## 16) Practical Notes for DBAs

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

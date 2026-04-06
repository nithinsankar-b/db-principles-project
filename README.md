# SC3020 Project 2 — PostgreSQL Query Comprehension Engine

A GUI tool that explains **how** and **why** PostgreSQL executes a SQL query,
combining cost-based derivations with alternative query plan (AQP) comparisons.

---

## Features

| Panel | Description |
|---|---|
| **Step-by-Step Annotation** | Each QEP node is explained with the academic formula, inputs, computation, and actual PostgreSQL cost |
| **WHY Analysis** | Competitive cost comparison against alternative scan types or join algorithms including full derivation math |
| **Graph View** | Interactive tree visualisation of the Query Execution Plan |
| **Tabular View** | Cost, row estimates, and width for every plan node |
| **Results Tab** | Actual query output and EXPLAIN ANALYZE runtime statistics |

---

## Prerequisites

- **Python** 3.8 or later
- **PostgreSQL** (with TPC-H or compatible dataset loaded)
- **Tkinter** (bundled with standard CPython on Windows)

---

## Installation

```bash
pip install -r requirements.txt
```

---

## Configuration

Open `preprocessing.py` and edit the default connection constants at the top of the file:

```python
DB_NAME = "TPC-H"        # database name
DB_USER = "postgres"     # PostgreSQL user
DB_PASS = "postgres"     # password
DB_HOST = "localhost"
DB_PORT = "5432"
```

You can also override these at runtime via the connection panel in the GUI.

---

## Running

```bash
python project.py
```

---

## Running Tests

```bash
pytest tests/ -v
```

All tests are offline (no live database required).

---

## Project Structure

```
project.py          Entry point — wires GUI to analysis pipeline
interface.py        Tkinter GUI (main window, panels, graph, results)
annotation.py       QEP/AQP annotation engine and cost derivation logic
preprocessing.py    Database layer — connection, query execution, statistics
tests/
  test_annotation.py    Unit tests for QueryAnnotator
  test_preprocessing.py Unit tests for QueryPreprocessor
schema.sql          TPC-H DDL (reference — not required if DB already loaded)
```

---

## Academic Cost Formulas Used

| Node Type | Formula |
|---|---|
| Seq Scan | `B(R) × seq_page_cost + T(R) × cpu_tuple_cost` |
| Index Scan | `rows × (cpu_index_tuple_cost + cpu_tuple_cost) + I/O` |
| Hash Join | `Cost(Outer) + Cost(Inner) + Build-CPU + Probe-CPU` |
| Nested Loop | `Cost(Outer) + Startup(Inner) + T(Outer) × RunCost(Inner)/T(Inner)` |
| Merge Join | `Cost(Outer) + Cost(Inner) + (T(Outer)+T(Inner)) × cpu_operator_cost` |

I/O for Index Scan uses a simplified Mackert & Lohman random-page-access model.
Each derivation shows both the **Formula Result** (our calculation) and the
**PostgreSQL Cost** (actual planner value), with a note when they diverge.

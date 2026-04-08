"""
project.py
==========
Entry point for the PostgreSQL Query Comprehension Engine.

Starts the Tkinter GUI (AppInterface) and wires it to the core analysis
pipeline (run_analysis), which orchestrates annotation, data retrieval, and
execution statistics in a single background call.
"""

from interface import AppInterface
from preprocessing import QueryPreprocessor, DB_NAME, DB_USER, DB_PASS
from annotation import QueryAnnotator


def run_analysis(query: str, db_params: dict, callback, cancel_flag=None) -> None:
    """Orchestrate the full analysis pipeline for a submitted SQL query.

    Steps
    -----
    1. Connect to PostgreSQL using *db_params* (with fallback to module defaults).
    2. Generate the annotated QEP text and node-detail map via QueryAnnotator.
    3. Execute the query to fetch real result rows.
    4. Run EXPLAIN ANALYZE to collect runtime statistics.
    5. Invoke *callback* with all results so the GUI can update atomically.

    Parameters
    ----------
    cancel_flag : BooleanVar, optional
        A tkinter BooleanVar that can be set to True to cancel analysis mid-execution.

    On any hard error the callback receives the error string as its first
    argument and ``None`` for all other fields.
    """
    print(f"\n{'=' * 50}\n[Logic] Initiating full analysis (Annotation + Execution)...")

    preprocessor = QueryPreprocessor(
        database=db_params.get("database", DB_NAME),
        user=db_params.get("user", DB_USER),
        password=db_params.get("password", DB_PASS),
    )

    success, msg = preprocessor.connect()
    if not success:
        callback(msg, None, None, None, None, None)
        return
    
    # Check for cancellation
    if cancel_flag and cancel_flag[0]:
        preprocessor.disconnect()
        callback("Analysis cancelled by user.", None, None, None, None, None)
        return

    formatted = preprocessor.format_query(query)

    # ── Step 1: Real result rows ─────────────────────────────────────────────
    print("[Logic] Step 1: Fetching actual results...")
    data_ok, data_res = preprocessor.get_actual_results(formatted)
    
    # Check for cancellation
    if cancel_flag and cancel_flag[0]:
        preprocessor.disconnect()
        callback("Analysis cancelled by user.", None, None, None, None, None)
        return

    # ── Step 2: Runtime statistics (EXPLAIN ANALYZE) ───────────────────────
    print("[Logic] Step 2: Fetching execution statistics...")
    stats_ok, stats_res = preprocessor.get_execution_stats(formatted)
    
    # Check for cancellation
    if cancel_flag and cancel_flag[0]:
        preprocessor.disconnect()
        callback("Analysis cancelled by user.", None, None, None, None, None)
        return

    # ── Step 3: Annotation & QEP ────────────────────────────────────────────
    print("[Logic] Step 3: Generating annotations with metrics...")
    annotator = QueryAnnotator(
        preprocessor,
        join_filter=db_params.get("join_filter", "All"),
        scan_filter=db_params.get("scan_filter", "All"),
    )
    
    # Check for cancellation
    if cancel_flag and cancel_flag[0]:
        preprocessor.disconnect()
        callback("Analysis cancelled by user.", None, None, None, None, None)
        return
    
    # Pass stats_res to enable [METRICS] section (Actual vs Estimated rows)
    annotation_text, qep, node_details_map = annotator.annotate_query(
        formatted, 
        stats_json=stats_res if stats_ok else None
    )

    # Propagate constraint-bypass errors directly to the UI
    if isinstance(annotation_text, dict) and "error" in annotation_text:
        preprocessor.disconnect()
        callback(annotation_text["error"], None, None, None, None, None)
        return

    preprocessor.disconnect()
    print("[Logic] Full analysis complete. Updating UI.")
    callback(
        None,
        annotation_text,
        qep,
        node_details_map,
        data_res if data_ok else None,
        stats_res if stats_ok else None,
    )
    print(f"{'=' * 50}\n")


if __name__ == "__main__":
    print("Starting application...")
    try:
        app = AppInterface(run_analysis)
        print("AppInterface instance created. Starting mainloop...")
        app.mainloop()
    except Exception as exc:
        print(f"Error starting application: {exc}")

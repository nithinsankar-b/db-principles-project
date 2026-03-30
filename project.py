from interface import AppInterface
from preprocessing import QueryPreprocessor
from annotation import QueryAnnotator
import config

def run_project_logic(query, db_params, callback):
    print(f"\n{'='*50}\n[Logic] Initiating full analysis (Annotation + Execution)...")
    preprocessor = QueryPreprocessor(
        database=db_params.get("database", config.DB_NAME),
        user=db_params.get("user", config.DB_USER),
        password=db_params.get("password", config.DB_PASS)
    )
    
    success, msg = preprocessor.connect()
    if not success:
        callback(msg, None, None, None, None, None)
        return

    formatted_query = preprocessor.format_query(query)
    
    # 1. Annotations & QEP
    print("[Logic] Step 1: Generating annotations...")
    annotator = QueryAnnotator(
        preprocessor.get_connection(),
        join_filter=db_params.get("join_filter", "All"),
        scan_filter=db_params.get("scan_filter", "All"),
    )
    annotation_text, qep, node_details_map = annotator.annotate_query(formatted_query)
    
    # 2. Real Data Results
    print("[Logic] Step 2: Fetching actual results...")
    data_success, data_res = preprocessor.get_actual_results(formatted_query)
    
    # 3. Execution Stats
    print("[Logic] Step 3: Fetching execution statistics...")
    stats_success, stats_res = preprocessor.get_execution_stats(formatted_query)
    
    preprocessor.disconnect()
    
    print("[Logic] Full analysis complete. Updating UI.")
    callback(None, annotation_text, qep, node_details_map, data_res if data_success else None, stats_res if stats_success else None)
    print(f"{'='*50}\n")

# Remove the separate run_execution_logic as it's now unified

if __name__ == "__main__":
    print("Starting application...")
    try:
        from interface import AppInterface
        print("Imported AppInterface successfully.")
    except Exception as e:
        print(f"Error importing interface: {e}")
        
    try:
        app = AppInterface(run_project_logic)
        print("AppInterface instance created. Starting mainloop...")
        app.mainloop()
    except Exception as e:
        print(f"Error starting app: {e}")

from interface import AppInterface
from preprocessing import QueryPreprocessor
from annotation import QueryAnnotator
import config

def run_project_logic(query, db_params, callback):
    # Preprocessing
    preprocessor = QueryPreprocessor(
        database=db_params.get("database", config.DB_NAME),
        user=db_params.get("user", config.DB_USER),
        password=db_params.get("password", config.DB_PASS)
    )
    
    success, msg = preprocessor.connect()
    if not success:
        callback(msg, None, None)
        return

    formatted_query = preprocessor.format_query(query)
    
    # Analyze and Annotate
    annotator = QueryAnnotator(preprocessor.get_connection())
    annotation_text, qep = annotator.annotate_query(formatted_query)
    
    preprocessor.disconnect()
    
    if qep is None:
        callback(annotation_text, None, None) # Errored string from annotation_query
    else:
        callback(None, annotation_text, qep)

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

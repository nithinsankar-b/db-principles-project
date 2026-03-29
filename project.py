from interface import AppInterface
from preprocessing import QueryPreprocessor
from annotation import QueryAnnotator

def run_project_logic(query, db_params, callback):
    # Preprocessing
    preprocessor = QueryPreprocessor(
        database=db_params.get("database", "TPC-H"),
        user=db_params.get("user", "postgres"),
        password=db_params.get("password", "password")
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
    app = AppInterface(run_project_logic)
    app.mainloop()

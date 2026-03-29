import tkinter as tk
from tkinter import ttk, messagebox
import config

class AppInterface(tk.Tk):
    def __init__(self, run_annotation_cb):
        print("Initializing AppInterface...")
        super().__init__()
        print("Window created, setting title and geometry...")
        self.title("SQL Query Plan Annotator")
        self.geometry("1100x700")
        self.run_annotation_cb = run_annotation_cb
        print("Creating widgets...")
        self.create_widgets()
        print("AppInterface initialization complete.")

    def create_widgets(self):
        # Database Settings Frame
        db_frame = ttk.LabelFrame(self, text="Database Connection")
        db_frame.pack(fill="x", padx=10, pady=5)
        
        ttk.Label(db_frame, text="DB Name:").grid(row=0, column=0, padx=5, pady=5)
        self.db_name_entry = ttk.Entry(db_frame)
        self.db_name_entry.insert(0, config.DB_NAME)
        self.db_name_entry.grid(row=0, column=1, padx=5, pady=5)
        
        ttk.Label(db_frame, text="User:").grid(row=0, column=2, padx=5, pady=5)
        self.db_user_entry = ttk.Entry(db_frame)
        self.db_user_entry.insert(0, config.DB_USER)
        self.db_user_entry.grid(row=0, column=3, padx=5, pady=5)
        
        ttk.Label(db_frame, text="Password:").grid(row=0, column=4, padx=5, pady=5)
        self.db_pwd_entry = ttk.Entry(db_frame, show="*")
        self.db_pwd_entry.insert(0, config.DB_PASS)
        self.db_pwd_entry.grid(row=0, column=5, padx=5, pady=5)

        # Paned Window for Layout
        main_paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main_paned.pack(fill="both", expand=True, padx=10, pady=5)

        # Left Frame: SQL Input and output
        left_frame = ttk.Frame(main_paned)
        main_paned.add(left_frame, weight=1)
        
        ttk.Label(left_frame, text="SQL Query:").pack(anchor="w")
        self.query_text = tk.Text(left_frame, height=12)
        self.query_text.insert("1.0", "select * from customer C, orders O where C.c_custkey = O.o_custkey;")
        self.query_text.pack(fill="both", expand=True)

        btn_frame = ttk.Frame(left_frame)
        btn_frame.pack(fill="x", pady=5)
        self.annotate_btn = ttk.Button(btn_frame, text="Annotate Query", command=self.on_annotate)
        self.annotate_btn.pack(side="right")

        ttk.Label(left_frame, text="Annotated SQL Query:").pack(anchor="w")
        self.result_text = tk.Text(left_frame, height=18, state="disabled")
        self.result_text.pack(fill="both", expand=True)

        # Right Frame: QEP Tree
        right_frame = ttk.Frame(main_paned)
        main_paned.add(right_frame, weight=1)
        
        ttk.Label(right_frame, text="Query Execution Plan (QEP Tree):").pack(anchor="w")
        
        # Scrollbars for Treeview
        tree_frame = ttk.Frame(right_frame)
        tree_frame.pack(fill="both", expand=True)
        
        self.qep_tree = ttk.Treeview(tree_frame, columns=("cost", "rows"), selectmode="browse")
        self.qep_tree.heading("#0", text="Node Type", anchor="w")
        self.qep_tree.heading("cost", text="Cost", anchor="w")
        self.qep_tree.heading("rows", text="Rows", anchor="w")
        self.qep_tree.column("#0", stretch=tk.YES, minwidth=200)
        self.qep_tree.column("cost", stretch=tk.NO, width=100)
        self.qep_tree.column("rows", stretch=tk.NO, width=100)
        
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.qep_tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.qep_tree.xview)
        self.qep_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.qep_tree.pack(side="left", fill="both", expand=True)

    def on_annotate(self):
        query = self.query_text.get("1.0", "end").strip()
        if not query:
            messagebox.showwarning("Input Error", "Please enter a SQL query.")
            return

        db_params = {
            "database": self.db_name_entry.get(),
            "user": self.db_user_entry.get(),
            "password": self.db_pwd_entry.get()
        }

        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("end", "Processing...")
        self.result_text.config(state="disabled")
        self.update_idletasks()
        
        self.qep_tree.delete(*self.qep_tree.get_children())
        self.run_annotation_cb(query, db_params, self.update_result)

    def update_result(self, error, annotation_result, qep_json):
        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        
        if error:
            messagebox.showerror("Error", error)
            self.result_text.insert("end", "An error occurred. Check DB connection/configuration.")
            self.result_text.config(state="disabled")
            return

        self.result_text.insert("end", annotation_result)
        self.result_text.config(state="disabled")

        if qep_json:
            self.populate_tree("", qep_json[0]['Plan'])

    def populate_tree(self, parent, node):
        node_type = node.get('Node Type', 'Unknown')
        total_cost = f"{node.get('Total Cost', 0):.2f}"
        rows = str(node.get('Plan Rows', 0))
        
        item = self.qep_tree.insert(parent, "end", text=node_type, values=(total_cost, rows))
        self.qep_tree.item(item, open=True)
        if 'Plans' in node:
            for child in node['Plans']:
                self.populate_tree(item, child)

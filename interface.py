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
        # Paned Window for Layout
        main_paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main_paned.pack(fill="both", expand=True, padx=10, pady=10)

        # Left Frame: SQL Input and output
        left_frame = ttk.Frame(main_paned)
        main_paned.add(left_frame, weight=1)
        
        ttk.Label(left_frame, text="SQL Query:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 5))
        self.query_text = tk.Text(left_frame, height=12, font=("Consolas", 10))
        self.query_text.insert("1.0", "select * from customer C, orders O where C.c_custkey = O.o_custkey;")
        self.query_text.pack(fill="both", expand=True)

        btn_frame = ttk.Frame(left_frame)
        btn_frame.pack(fill="x", pady=10)
        self.annotate_btn = ttk.Button(btn_frame, text="Annotate Query 🔍", command=self.on_annotate)
        self.annotate_btn.pack(side="right")

        ttk.Label(left_frame, text="Annotated SQL Query:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 5))
        self.result_text = tk.Text(left_frame, height=18, state="disabled", font=("Consolas", 10), bg="#f8f9fa")
        self.result_text.pack(fill="both", expand=True)

        # Right Frame: QEP Tree
        right_frame = ttk.Frame(main_paned)
        main_paned.add(right_frame, weight=1)
        
        ttk.Label(right_frame, text="Execution Plan Tree:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 5))
        
        # Scrollbars for Treeview
        tree_frame = ttk.Frame(right_frame)
        tree_frame.pack(fill="both", expand=True)
        
        # Style the Treeview
        style = ttk.Style()
        style.configure("Treeview", font=("Segoe UI", 10), rowheight=25)
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))

        self.qep_tree = ttk.Treeview(tree_frame, columns=("cost", "rows"), selectmode="browse")
        self.qep_tree.heading("#0", text="Operation", anchor="w")
        self.qep_tree.heading("cost", text="Total Cost", anchor="w")
        self.qep_tree.heading("rows", text="Est. Rows", anchor="w")
        self.qep_tree.column("#0", stretch=tk.YES, minwidth=250)
        self.qep_tree.column("cost", stretch=tk.NO, width=120)
        self.qep_tree.column("rows", stretch=tk.NO, width=100)
        
        # Color tags for tree nodes
        self.qep_tree.tag_configure('scan', background='#e8f5e9') # Greenish
        self.qep_tree.tag_configure('join', background='#e3f2fd') # Bluish
        self.qep_tree.tag_configure('sort', background='#fff3e0') # Orangish
        self.qep_tree.tag_configure('agg', background='#f3e5f5')  # Purplish
        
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

        print(f"\n[UI] 'Annotate Query' clicked. Query length: {len(query)} characters.")
        # DB params are now handled via config fallbacks in project.py
        db_params = {}

        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("end", "Generating Execution Plan and Annotations...")
        self.result_text.config(state="disabled")
        self.update_idletasks()
        
        self.qep_tree.delete(*self.qep_tree.get_children())
        self.run_annotation_cb(query, db_params, self.update_result)

    def update_result(self, error, annotation_result, qep_json):
        if error:
            print(f"[UI] Error received: {error}")
            messagebox.showerror("Error", error)
            self.result_text.config(state="normal")
            self.result_text.delete("1.0", "end")
            self.result_text.insert("end", f"An error occurred:\n{error}")
            self.result_text.config(state="disabled")
            return

        print("[UI] Received results. Updating text and tree view.")
        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("end", annotation_result)
        self.result_text.config(state="disabled")

        if qep_json:
            self.populate_tree("", qep_json[0]['Plan'])
            print("[UI] Results display updated.")

    def populate_tree(self, parent, node):
        node_type = node.get('Node Type', 'Unknown')
        total_cost = f"{node.get('Total Cost', 0):.2f}"
        rows = f"{node.get('Plan Rows', 0):,}" # Format with commas
        
        # Determine tag based on node type
        tag = ''
        if 'Scan' in node_type:
            tag = 'scan'
        elif 'Join' in node_type or node_type == 'Nested Loop':
            tag = 'join'
        elif 'Sort' in node_type:
            tag = 'sort'
        elif 'Aggregate' in node_type or 'Group' in node_type:
            tag = 'agg'
            
        item = self.qep_tree.insert(parent, "end", text=node_type, values=(total_cost, rows), tags=(tag,))
        self.qep_tree.item(item, open=True)
        if 'Plans' in node:
            for child in node['Plans']:
                self.populate_tree(item, child)

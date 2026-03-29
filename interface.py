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
        self.annotate_btn.pack(pady=10)

        ttk.Label(left_frame, text="Annotated SQL Query:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 5))
        self.result_text = tk.Text(left_frame, height=18, state="disabled", font=("Consolas", 10), bg="#f8f9fa")
        self.result_text.pack(fill="both", expand=True)

        # Right Frame: QEP Views (Tabbed)
        right_frame = ttk.Frame(main_paned)
        main_paned.add(right_frame, weight=1)
        
        self.notebook = ttk.Notebook(right_frame)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Tabular View
        self.tree_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tree_tab, text=" Tabular View 📊 ")
        
        tree_container = ttk.Frame(self.tree_tab)
        tree_container.pack(fill="both", expand=True, padx=5, pady=5)
        
        self.qep_tree = ttk.Treeview(tree_container, columns=("cost", "rows"), selectmode="browse")
        self.qep_tree.heading("#0", text="Operation", anchor="w")
        self.qep_tree.heading("cost", text="Total Cost", anchor="w")
        self.qep_tree.heading("rows", text="Est. Rows", anchor="w")
        self.qep_tree.column("#0", stretch=tk.YES, minwidth=250)
        self.qep_tree.column("cost", stretch=tk.NO, width=120)
        self.qep_tree.column("rows", stretch=tk.NO, width=100)
        
        self.qep_tree.tag_configure('scan', background='#e8f5e9')
        self.qep_tree.tag_configure('join', background='#e3f2fd')
        self.qep_tree.tag_configure('sort', background='#fff3e0')
        self.qep_tree.tag_configure('agg', background='#f3e5f5')
        
        vsb_tree = ttk.Scrollbar(tree_container, orient="vertical", command=self.qep_tree.yview)
        hsb_tree = ttk.Scrollbar(tree_container, orient="horizontal", command=self.qep_tree.xview)
        self.qep_tree.configure(yscrollcommand=vsb_tree.set, xscrollcommand=hsb_tree.set)
        
        vsb_tree.pack(side="right", fill="y")
        hsb_tree.pack(side="bottom", fill="x")
        self.qep_tree.pack(side="left", fill="both", expand=True)

        # Tab 2: Graphical View
        self.graph_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.graph_tab, text=" Graphical View 🌿 ")
        
        self.canvas_container = ttk.Frame(self.graph_tab)
        self.canvas_container.pack(fill="both", expand=True)
        
        self.canvas = tk.Canvas(self.canvas_container, bg="white", highlightthickness=0)
        self.vsb_canvas = ttk.Scrollbar(self.canvas_container, orient="vertical", command=self.canvas.yview)
        self.hsb_canvas = ttk.Scrollbar(self.canvas_container, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb_canvas.set, xscrollcommand=self.hsb_canvas.set)
        self.vsb_canvas.pack(side="right", fill="y")
        self.hsb_canvas.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)

        # Tab 3: Execution Results
        self.results_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.results_tab, text=" Results & Stats 🚀 ")
        
        results_main = ttk.PanedWindow(self.results_tab, orient="vertical")
        results_main.pack(fill="both", expand=True, padx=5, pady=5)
        
        # Stats Area (Top)
        stats_frame = ttk.LabelFrame(results_main, text="Performance Statistics")
        results_main.add(stats_frame, weight=1)
        self.stats_text = tk.Text(stats_frame, height=4, font=("Consolas", 10), state="disabled", bg="#f1f8e9")
        self.stats_text.pack(fill="both", expand=True, padx=5, pady=5)
        
        # Data Area (Bottom)
        data_frame = ttk.LabelFrame(results_main, text="Query Results (Data)")
        results_main.add(data_frame, weight=3)
        data_container = ttk.Frame(data_frame)
        data_container.pack(fill="both", expand=True)
        self.data_tree = ttk.Treeview(data_container, selectmode="browse")
        vsb_data = ttk.Scrollbar(data_container, orient="vertical", command=self.data_tree.yview)
        hsb_data = ttk.Scrollbar(data_container, orient="horizontal", command=self.data_tree.xview)
        self.data_tree.configure(yscrollcommand=vsb_data.set, xscrollcommand=hsb_data.set)
        vsb_data.pack(side="right", fill="y")
        hsb_data.pack(side="bottom", fill="x")
        self.data_tree.pack(side="left", fill="both", expand=True)

    def on_annotate(self):
        query = self.query_text.get("1.0", "end").strip()
        if not query:
            messagebox.showwarning("Input Error", "Please enter a SQL query.")
            return

        print(f"\n[UI] 'Annotate Query' clicked. Query length: {len(query)} characters.")
        db_params = {}

        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("end", "Running full analysis...")
        self.result_text.config(state="disabled")
        
        self.stats_text.config(state="normal")
        self.stats_text.delete("1.0", "end")
        self.stats_text.insert("end", "Analyzing performance...")
        self.stats_text.config(state="disabled")
        
        self.update_idletasks()
        
        self.qep_tree.delete(*self.qep_tree.get_children())
        self.data_tree.delete(*self.data_tree.get_children())
        self.canvas.delete("all")
        
        self.run_annotation_cb(query, db_params, self.update_result)

    def update_result(self, error, annotation_result, qep_json, data_res, stats_res):
        if error:
            print(f"[UI] Error: {error}")
            messagebox.showerror("Error", error)
            return

        # 1. Update Annotation Text
        self.result_text.config(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("end", annotation_result)
        self.result_text.config(state="disabled")

        # 2. Update Plan Tree & Graph
        if qep_json:
            plan = qep_json[0]['Plan']
            self.populate_tree("", plan)
            self.draw_graph(plan)
            
        # 3. Update Stats
        if stats_res:
            self.stats_text.config(state="normal")
            self.stats_text.delete("1.0", "end")
            p_time = stats_res[0].get('Planning Time', 'N/A')
            e_time = stats_res[0].get('Execution Time', 'N/A')
            self.stats_text.insert("end", f"Planning Time: {p_time} ms\nExecution Time: {e_time} ms\n")
            self.stats_text.config(state="disabled")
            
        # 4. Update Data Results
        if data_res:
            cols, rows = data_res
            self.data_tree["columns"] = cols
            self.data_tree["show"] = "headings"
            for col in cols:
                self.data_tree.heading(col, text=col)
                self.data_tree.column(col, width=100)
            for row in rows[:100]:
                self.data_tree.insert("", "end", values=row)
            if len(rows) > 100:
                print(f"[UI] Truncated {len(rows)-100} rows in results view.")

        print("[UI] Full results updated successfully.")

    def populate_tree(self, parent, node):
        node_type = node.get('Node Type', 'Unknown')
        total_cost = f"{node.get('Total Cost', 0):.2f}"
        rows = f"{node.get('Plan Rows', 0):,}"
        
        tag = ''
        if 'Scan' in node_type: tag = 'scan'
        elif 'Join' in node_type or node_type == 'Nested Loop': tag = 'join'
        elif 'Sort' in node_type: tag = 'sort'
        elif 'Aggregate' in node_type or 'Group' in node_type: tag = 'agg'
            
        item = self.qep_tree.insert(parent, "end", text=node_type, values=(total_cost, rows), tags=(tag,))
        self.qep_tree.item(item, open=True)
        if 'Plans' in node:
            for child in node['Plans']:
                self.populate_tree(item, child)

    def draw_graph(self, plan):
        self.canvas.delete("all")
        self.node_positions = {}
        
        # Initial call to calculate positions and drawing
        # x_start, y_start, horizontal_spacing, vertical_spacing
        self._calculate_node_positions(plan, 400, 50, 200, 100)
        self._draw_nodes_and_edges(plan)
        
        # Update scroll region
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.config(scrollregion=(bbox[0]-50, bbox[1]-50, bbox[2]+50, bbox[3]+50))

    def _calculate_node_positions(self, node, x, y, x_spacing, y_spacing):
        node_id = id(node)
        children = node.get('Plans', [])
        
        if not children:
            self.node_positions[node_id] = (x, y)
            return x
        
        # Calculate X as the average of children's X positions
        child_x_sum = 0
        num_children = len(children)
        
        # Spread children horizontally
        current_x = x - (num_children - 1) * x_spacing / 2
        for child in children:
            child_x = self._calculate_node_positions(child, current_x, y + y_spacing, x_spacing / 1.5, y_spacing)
            child_x_sum += child_x
            current_x += x_spacing
            
        final_x = child_x_sum / num_children
        self.node_positions[node_id] = (final_x, y)
        return final_x

    def _draw_nodes_and_edges(self, node):
        node_id = id(node)
        x, y = self.node_positions[node_id]
        node_type = node.get('Node Type', 'Unknown')
        
        # Draw edges to children first (so nodes are on top)
        for child in node.get('Plans', []):
            cx, cy = self.node_positions[id(child)]
            self.canvas.create_line(x, y, cx, cy, fill="#999", width=2)
            self._draw_nodes_and_edges(child)
            
        # Determine color based on type
        color = "#f8f9fa"
        if 'Scan' in node_type: color = "#e8f5e9"
        elif 'Join' in node_type or node_type == 'Nested Loop': color = "#e3f2fd"
        elif 'Sort' in node_type: color = "#fff3e0"
            
        # Draw the node box
        box_w, box_h = 140, 40
        self.canvas.create_rectangle(x - box_w/2, y - box_h/2, x + box_w/2, y + box_h/2, 
                                   fill=color, outline="#333", width=1.5)
        
        # Node Type Text
        self.canvas.create_text(x, y - 5, text=node_type, font=("Segoe UI", 9, "bold"))
        
        # Cost/Rows Subtext
        subtext = f"Cost: {node.get('Total Cost', 0):.0f} | Rows: {node.get('Plan Rows', 0):,}"
        self.canvas.create_text(x, y + 10, text=subtext, font=("Segoe UI", 8), fill="#555")

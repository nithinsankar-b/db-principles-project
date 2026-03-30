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
        self.tree_item_to_node_id = {}
        self.node_details_map = {}
        print("Creating widgets...")
        self.create_widgets()
        print("AppInterface initialization complete.")

    def on_zoom_slider(self, value):
        target_scale = float(value)
        factor = target_scale / self.zoom_scale if self.zoom_scale != 0 else 1.0

        self.canvas.scale("all", 0, 0, factor, factor)
        self.zoom_scale = target_scale
        self.zoom_label.config(text=f"{int(self.zoom_scale * 100)}%")

        # Show subtext only when zoom is at least 65%
        if self.zoom_scale >= 0.65:
            self.canvas.itemconfigure("subtext", state="normal")
        else:
            self.canvas.itemconfigure("subtext", state="hidden")
        
        # Show subtitle only when zoom is at least 40%
        if self.zoom_scale >= 0.4:
            self.canvas.itemconfigure("subtitle", state="normal")
        else:
            self.canvas.itemconfigure("subtitle", state="hidden")

        self._update_canvas_scrollregion()


    def _update_canvas_scrollregion(self):
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.config(scrollregion=(bbox[0]-40, bbox[1]-40, bbox[2]+40, bbox[3]+40))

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

        filter_frame = ttk.LabelFrame(left_frame, text="Planner Filters")
        filter_frame.pack(fill="x", pady=(10, 0))

        ttk.Label(filter_frame, text="Join Method:").grid(row=0, column=0, sticky="w", padx=(8, 6), pady=8)
        self.join_filter_var = tk.StringVar(value="All")
        self.join_filter_combo = ttk.Combobox(
            filter_frame,
            textvariable=self.join_filter_var,
            state="readonly",
            values=["All", "Hash Join", "Nested Loop", "Merge Join"],
        )
        self.join_filter_combo.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=8)

        ttk.Label(filter_frame, text="Scan Method:").grid(row=1, column=0, sticky="w", padx=(8, 6), pady=(0, 8))
        self.scan_filter_var = tk.StringVar(value="All")
        self.scan_filter_combo = ttk.Combobox(
            filter_frame,
            textvariable=self.scan_filter_var,
            state="readonly",
            values=["All", "Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan"],
        )
        self.scan_filter_combo.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(0, 8))
        filter_frame.columnconfigure(1, weight=1)

        btn_frame = ttk.Frame(left_frame)
        btn_frame.pack(fill="x", pady=10)
        
        self.annotate_btn = ttk.Button(btn_frame, text="Annotate Query 🔍", command=self.on_annotate)
        self.annotate_btn.pack(pady=10)

        ttk.Label(left_frame, text="Query Analysis & Annotations:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 5))
        
        # Left Notebook (Bottom) - Only AQP Analysis
        self.left_notebook = ttk.Notebook(left_frame)
        self.left_notebook.pack(fill="both", expand=True)

        # Tab 1: AQP Cost Analysis
        self.aqp_tab = ttk.Frame(self.left_notebook)
        self.left_notebook.add(self.aqp_tab, text=" AQP Analysis & Comparisons ⚖️ ")
        self.aqp_text = tk.Text(self.aqp_tab, font=("Segoe UI", 10), bg="#f8f9fa", state="disabled")
        self.aqp_text.pack(fill="both", expand=True)

        # We keep self.result_text as a hidden/dummy for compatibility with project.py if needed,
        # but we won't show it in a tab.
        self.result_text = tk.Text(self, state="disabled") 

        # Right Frame: QEP Views & Results
        # Right Frame: QEP Views & Results
        right_frame = ttk.Frame(main_paned)
        main_paned.add(right_frame, weight=1)

        self.notebook = ttk.Notebook(right_frame)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Results & Stats
        self.results_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.results_tab, text=" Results & Stats 🚀 ")
        
        results_main = ttk.PanedWindow(self.results_tab, orient="vertical")
        results_main.pack(fill="both", expand=True, padx=5, pady=5)
        
        stats_frame = ttk.LabelFrame(results_main, text="Performance Statistics")
        results_main.add(stats_frame, weight=1)
        self.stats_text = tk.Text(stats_frame, height=4, font=("Consolas", 10), state="disabled", bg="#f1f8e9")
        self.stats_text.pack(fill="both", expand=True, padx=5, pady=5)
        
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

        # Tab 2: Step-by-Step Analysis
        self.step_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.step_tab, text=" Step-by-Step 🚶 ")
        self.step_text = tk.Text(self.step_tab, font=("Segoe UI", 10), bg="#ffffff", state="disabled")
        self.step_text.pack(fill="both", expand=True, padx=5, pady=5)

        # Tab 3: Tabular View
        self.tree_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tree_tab, text=" Tabular View 📊 ")

        tree_main = ttk.PanedWindow(self.tree_tab, orient="vertical")
        tree_main.pack(fill="both", expand=True, padx=5, pady=5)

        # Tab 3 Top: tree table
        tree_frame = ttk.LabelFrame(tree_main, text="Plan Tree")
        tree_main.add(tree_frame, weight=3)

        tree_container = ttk.Frame(tree_frame)
        tree_container.pack(fill="both", expand=True)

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
        self.qep_tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        # Tab 3 Bottom: node details for tabular view
        tree_details_frame = ttk.LabelFrame(tree_main, text="Node Details")
        tree_main.add(tree_details_frame, weight=2)

        self.tree_details_text = tk.Text(
            tree_details_frame,
            font=("Consolas", 10),
            bg="#fcfcfc",
            state="disabled",
            wrap="word"
        )
        self.tree_details_text.pack(fill="both", expand=True, padx=5, pady=5)

        # Tab 4: Graphical View
        self.graph_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.graph_tab, text=" Graphical View 🌿 ")

        graph_main = ttk.PanedWindow(self.graph_tab, orient="vertical")
        graph_main.pack(fill="both", expand=True, padx=5, pady=5)

        # Tab 4 Top: graph area
        graph_top_frame = ttk.LabelFrame(graph_main, text="Graph View")
        graph_main.add(graph_top_frame, weight=3)

        zoom_frame = ttk.Frame(graph_top_frame)
        zoom_frame.pack(fill="x", padx=5, pady=(5, 0))

        ttk.Label(zoom_frame, text="Zoom:").pack(side="left", padx=(0, 8))
        self.zoom_var = tk.DoubleVar(value=1.0)
        self.zoom_slider = ttk.Scale(
            zoom_frame,
            from_=0.1,
            to=1,
            orient="horizontal",
            variable=self.zoom_var,
            command=self.on_zoom_slider
        )
        self.zoom_slider.pack(side="left", fill="x", expand=True)
        self.zoom_label = ttk.Label(zoom_frame, text="100%")
        self.zoom_label.pack(side="left", padx=(8, 0))

        self.canvas_container = ttk.Frame(graph_top_frame)
        self.canvas_container.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(self.canvas_container, bg="white", highlightthickness=0)
        self.vsb_canvas = ttk.Scrollbar(self.canvas_container, orient="vertical", command=self.canvas.yview)
        self.hsb_canvas = ttk.Scrollbar(self.canvas_container, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb_canvas.set, xscrollcommand=self.hsb_canvas.set)

        self.vsb_canvas.pack(side="right", fill="y")
        self.hsb_canvas.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.zoom_scale = 1.0

        # Tab 4 Bottom: node details for graph view
        graph_details_frame = ttk.LabelFrame(graph_main, text="Node Details")
        graph_main.add(graph_details_frame, weight=2)

        self.graph_details_text = tk.Text(
            graph_details_frame,
            font=("Consolas", 10),
            bg="#fcfcfc",
            state="disabled",
            wrap="word"
        )
        self.graph_details_text.pack(fill="both", expand=True, padx=5, pady=5)

        print("[UI] Initialized all tabs with final layout.")

    def on_annotate(self):
        query = self.query_text.get("1.0", "end").strip()
        if not query:
            messagebox.showwarning("Input Error", "Please enter a SQL query.")
            return

        print(f"\n[UI] 'Annotate Query' clicked. Query length: {len(query)} characters.")
        db_params = {
            "join_filter": self.join_filter_var.get(),
            "scan_filter": self.scan_filter_var.get(),
        }

        # Reset all result views
        for text_widget in [self.result_text, self.stats_text, self.step_text, self.aqp_text]:
            text_widget.config(state="normal")
            text_widget.delete("1.0", "end")
            text_widget.insert("end", "Analyzing...")
            text_widget.config(state="disabled")
        
        self.update_idletasks()
        
        self.qep_tree.delete(*self.qep_tree.get_children())
        self.data_tree.delete(*self.data_tree.get_children())
        self.canvas.delete("all")
        self.tree_item_to_node_id = {}
        self.node_details_map = {}
        self.reset_all_details_text("Select a node from the graph or table to view details.")
        
        self.run_annotation_cb(query, db_params, self.update_result)
    
    def show_details_text(self, text):
        current_tab = self.notebook.select()

        target_widget = None
        if current_tab == str(self.tree_tab):
            target_widget = self.tree_details_text
        elif current_tab == str(self.graph_tab):
            target_widget = self.graph_details_text
        else:
            target_widget = self.tree_details_text  # safe default

        target_widget.config(state="normal")
        target_widget.delete("1.0", "end")
        target_widget.insert("end", text)
        target_widget.config(state="disabled")
    
    def reset_all_details_text(self, text="Select a node from the graph or table to view details."):
        for widget in (self.tree_details_text, self.graph_details_text):
            widget.config(state="normal")
            widget.delete("1.0", "end")
            widget.insert("end", text)
            widget.config(state="disabled")


    def show_node_details(self, node_id):
        details = self.node_details_map.get(node_id, "No details available for this node.")
        self.show_details_text(details)


    def on_tree_select(self, event):
        selection = self.qep_tree.selection()
        if not selection:
            return

        item_id = selection[0]
        node_id = self.tree_item_to_node_id.get(item_id)
        if node_id:
            self.show_node_details(node_id)

    def update_result(self, error, annotation_result, qep_json, node_details_map, data_res, stats_res):
        if error:
            print(f"[UI] Error: {error}")
            messagebox.showerror("Error", error)
            return

        self.node_details_map = node_details_map or {}

        # 1. Update Annotation Tabs
        if isinstance(annotation_result, dict):
            warnings = annotation_result.get("warnings", [])
            warning_block = ""
            if warnings:
                warning_block = "Planner Warnings:\n" + "\n".join([f"- {msg}" for msg in warnings]) + "\n\n"

            self.step_text.config(state="normal")
            self.step_text.delete("1.0", "end")
            self.step_text.insert("end", warning_block + annotation_result.get("step_by_step", ""))
            self.step_text.config(state="disabled")

            self.aqp_text.config(state="normal")
            self.aqp_text.delete("1.0", "end")
            self.aqp_text.insert("end", warning_block + annotation_result.get("aqp_analysis", ""))
            self.aqp_text.config(state="disabled")

            self.result_text.config(state="normal")
            self.result_text.delete("1.0", "end")
            full_anno = f"{annotation_result.get('query')}\n\n--- STEP-BY-STEP OVERVIEW ---\n{annotation_result.get('step_by_step')}"
            self.result_text.insert("end", full_anno)
            self.result_text.config(state="disabled")
        else:
            self.result_text.config(state="normal")
            self.result_text.delete("1.0", "end")
            self.result_text.insert("end", str(annotation_result))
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
                self.data_tree.column(col, width=150, stretch=tk.NO, anchor="w")
            for row in rows[:100]:
                self.data_tree.insert("", "end", values=row)
            if len(rows) > 100:
                print(f"[UI] Truncated {len(rows)-100} rows in results view.")

        self.reset_all_details_text("Select a node from the graph or table to view details.")
        print("[UI] Full results updated successfully.")

    def populate_tree(self, parent, node):
        node_type = node.get('Node Type', 'Unknown')
        total_cost = f"{node.get('Total Cost', 0):.2f}"
        rows = f"{node.get('Plan Rows', 0):,}"
        ui_node_id = node.get("_ui_node_id")

        display_text = node_type
        if node_type in ("Seq Scan", "Index Scan") and node.get("Relation Name"):
            display_text += f" on {node['Relation Name']}"

        tag = ''
        if 'Scan' in node_type:
            tag = 'scan'
        elif 'Join' in node_type or node_type == 'Nested Loop':
            tag = 'join'
        elif 'Sort' in node_type:
            tag = 'sort'
        elif 'Aggregate' in node_type or 'Group' in node_type:
            tag = 'agg'

        item = self.qep_tree.insert(parent, "end", text=display_text, values=(total_cost, rows), tags=(tag,))
        self.tree_item_to_node_id[item] = ui_node_id
        self.qep_tree.item(item, open=True)

        if 'Plans' in node:
            for child in node['Plans']:
                self.populate_tree(item, child)
    
    def _count_leaves(self, node):
        children = node.get('Plans', [])
        if not children:
            return 1
        return sum(self._count_leaves(child) for child in children)
    

    def _compute_subtree_width(self, node):
        children = node.get('Plans', [])
        node_id = id(node)

        if not children:
            width = self.box_w
        else:
            child_widths = [self._compute_subtree_width(child) for child in children]
            width = sum(child_widths) + self.h_gap * (len(children) - 1)
            width = max(width, self.box_w)

        self.subtree_widths[node_id] = width
        return width
    
    def _assign_positions(self, node, left, y):
        node_id = id(node)
        subtree_width = self.subtree_widths[node_id]
        x = left + subtree_width / 2
        self.node_positions[node_id] = (x, y)

        children = node.get('Plans', [])
        if not children:
            return

        current_left = left
        child_y = y + self.v_gap

        for child in children:
            child_width = self.subtree_widths[id(child)]
            self._assign_positions(child, current_left, child_y)
            current_left += child_width + self.h_gap    

    def draw_graph(self, plan):
        self.canvas.delete("all")

        # Reset zoom state for a newly drawn graph
        self.zoom_scale = 1.0
        self.zoom_var.set(1.0)
        self.zoom_label.config(text="100%")

        self.node_positions = {}
        self.subtree_widths = {}

        # Layout tuning
        self.box_w = 170
        self.box_h = 60
        self.h_gap = 40
        self.v_gap = 95
        self.margin_x = 60
        self.margin_y = 50

        # Optional adaptive spacing for very large plans
        leaf_count = self._count_leaves(plan)
        self.h_gap = max(40, min(90, 1200 // max(1, leaf_count)))

        # First pass: compute subtree widths
        total_width = self._compute_subtree_width(plan)

        # Center the whole tree on the canvas
        canvas_w = max(self.canvas.winfo_width(), int(total_width + self.margin_x * 2))
        root_left = (canvas_w - total_width) / 2

        # Second pass: assign coordinates
        self._assign_positions(plan, root_left, self.margin_y)

        # Draw everything
        self._draw_nodes_and_edges(plan)

        # Update scroll region
        self._update_canvas_scrollregion()

    def _draw_nodes_and_edges(self, node):
        node_id = id(node)
        x, y = self.node_positions[node_id]
        node_type = node.get('Node Type', 'Unknown')
        ui_node_id = node.get("_ui_node_id")
        click_tag = f"click_{ui_node_id}"

        # Draw edges to children first
        for child in node.get('Plans', []):
            cx, cy = self.node_positions[id(child)]
            self.canvas.create_line(
                x, y + self.box_h / 2,
                cx, cy - self.box_h / 2,
                fill="#999",
                width=2
            )
            self._draw_nodes_and_edges(child)

        # Determine color
        color = "#f8f9fa"
        if 'Scan' in node_type:
            color = "#e8f5e9"
        elif 'Join' in node_type or node_type == 'Nested Loop':
            color = "#e3f2fd"
        elif 'Sort' in node_type:
            color = "#fff3e0"
        elif 'Aggregate' in node_type or 'Group' in node_type:
            color = "#f3e5f5"

        # Draw node box
        self.canvas.create_rectangle(
            x - self.box_w / 2, y - self.box_h / 2,
            x + self.box_w / 2, y + self.box_h / 2,
            fill=color, outline="#333", width=1.5,
            tags=(click_tag,)
        )

        # Main node type text
        self.canvas.create_text(
            x, y - 12,
            text=node_type,
            font=("Segoe UI", 9, "bold"),
            width=self.box_w - 10,
            tags=(click_tag,)
        )

        # Show scanned table for Seq Scan / Index Scan
        is_scan_node = node_type in ("Seq Scan", "Index Scan")
        relation_name = node.get("Relation Name", "")
        alias = node.get("Alias", "")

        if is_scan_node and relation_name:
            table_text = f"{relation_name}"
            if alias and alias != relation_name:
                table_text += f" ({alias})"

            table_state = "normal" if self.zoom_scale >= 0.4 else "hidden"
            self.canvas.create_text(
                x, y + 2,
                text=table_text,
                font=("Segoe UI", 9, "bold"),
                fill="#000000",
                width=self.box_w - 10,
                tags=(click_tag, "subtitle"),
                state=table_state
            )
            subtext_y = y + 16
        else:
            subtext_y = y + 10

        # Cost/rows subtext
        subtext_state = "normal" if self.zoom_scale >= 0.65 else "hidden"
        subtext = f"Cost: {node.get('Total Cost', 0):.0f} | Rows: {node.get('Plan Rows', 0):,}"
        self.canvas.create_text(
            x, subtext_y,
            text=subtext,
            font=("Segoe UI", 8),
            fill="#555",
            width=self.box_w - 10,
            tags=(click_tag, "subtext"),
            state=subtext_state
        )

        self.canvas.tag_bind(click_tag, "<Button-1>", lambda e, nid=ui_node_id: self.show_node_details(nid))

"""
interface.py
============
Tkinter GUI for the PostgreSQL Query Comprehension Engine.

Builds the main application window including the query editor, annotation
panel, graph visualisation, tabular plan view, and results pane.
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

BG        = "#f0f2f8"
SURFACE   = "#ffffff"
SURFACE2  = "#f5f7fa"
BORDER    = "#dde1ed"
ACCENT    = "#5b5fcf"
ACCENT_LT = "#eeeeff"
TEXT      = "#1a1d3b"
SUBTEXT   = "#64748b"
GREEN     = "#137a42"
AMBER     = "#92400e"
RED       = "#b91c1c"
STEP_BG   = "#f0f4ff"   # light indigo wash for step headings

C_SCAN    = ("#dbeafe", "#3b82f6")
C_JOIN    = ("#ede9fe", "#7c3aed")
C_OTHER   = ("#fef9c3", "#d97706")

PAD   = 14
GAP   =  8

FONT        = ("Segoe UI", 10)
FONT_B      = ("Segoe UI", 10, "bold")
FONT_SM     = ("Segoe UI",  9)
FONT_LG     = ("Segoe UI", 12, "bold")
FONT_MONO   = ("Consolas",  10)
FONT_MONO_B = ("Consolas",  10, "bold")


class AppInterface(tk.Tk):
    def __init__(self, run_annotation_cb):
        super().__init__()
        self.title("QEP Annotator")
        self.geometry("1560x940")
        self.minsize(1100, 680)
        self.configure(bg=BG)
        self.run_annotation_cb = run_annotation_cb

        self.node_details_map  = {}
        self.tree_item_to_node = {}
        self.zoom_scale        = 1.0

        self._styles()
        self._layout()

    # ──────────────────────────────────────────────────────────────────────────
    #  STYLES
    # ──────────────────────────────────────────────────────────────────────────
    def _styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=FONT,
                    borderwidth=0, relief="flat")
        s.configure("TFrame",   background=BG)
        s.configure("TLabel",   background=BG, foreground=TEXT, font=FONT)

        # ── Notebook: force equal padding on selected & unselected ────────
        tab_pad = [22, 10]
        s.configure("TNotebook",      background=BG, tabmargins=[0, 0, 0, 0])
        s.configure("TNotebook.Tab",  background=BG, foreground=SUBTEXT,
                    font=FONT_B, padding=tab_pad)
        s.map("TNotebook.Tab",
              background=[("selected", SURFACE)],
              foreground=[("selected", ACCENT)],
              padding=[("selected", tab_pad)])   # ← same padding = no shrink

        # treeview
        s.configure("Treeview",
                    background=SURFACE, foreground=TEXT,
                    fieldbackground=SURFACE, rowheight=28, font=FONT)
        s.configure("Treeview.Heading",
                    background=SURFACE2, foreground=SUBTEXT,
                    font=FONT_SM, relief="flat")
        s.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", "#fff")])

        # slim scrollbars
        for o in ("Vertical", "Horizontal"):
            s.configure(f"{o}.TScrollbar",
                        background=BORDER, troughcolor=SURFACE2,
                        arrowcolor=BORDER, borderwidth=0, relief="flat", width=8)

        # combobox
        s.configure("TCombobox",
                    fieldbackground=SURFACE2, background=SURFACE2,
                    foreground=TEXT, selectbackground=ACCENT,
                    selectforeground="#fff", arrowcolor=SUBTEXT)
        s.map("TCombobox",
              fieldbackground=[("readonly", SURFACE2)],
              foreground=[("readonly", TEXT)])

        s.configure("TScale", background=SURFACE, troughcolor=BORDER)
        s.configure("TPanedwindow", background=BORDER)

    # ──────────────────────────────────────────────────────────────────────────
    #  ROOT LAYOUT
    # ──────────────────────────────────────────────────────────────────────────
    def _layout(self):
        self._topbar()
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=(8, 14))
        paned = ttk.PanedWindow(body, orient=tk.HORIZONTAL)
        paned.pack(fill="both", expand=True)
        left  = tk.Frame(paned, bg=BG)
        right = tk.Frame(paned, bg=BG)
        paned.add(left,  weight=1)
        paned.add(right, weight=3)
        self._left_panel(left)
        self._right_panel(right)

    # ── Top bar ───────────────────────────────────────────────────────────
    def _topbar(self):
        bar = tk.Frame(self, bg=SURFACE, height=54)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        name_f = tk.Frame(bar, bg=SURFACE)
        name_f.pack(side="left", padx=20, fill="y")
        tk.Label(name_f, text="QEP Annotator", bg=SURFACE, fg=TEXT,
                 font=("Segoe UI", 13, "bold")).pack(side="left", pady=16)
        tk.Label(name_f, text="  PostgreSQL Query Plan Visualiser",
                 bg=SURFACE, fg=SUBTEXT, font=FONT_SM).pack(side="left")

        btn_f = tk.Frame(bar, bg=SURFACE)
        btn_f.pack(side="right", padx=20, fill="y")

        def mk(text, cmd, primary=False):
            b = tk.Button(btn_f, text=text, command=cmd,
                          bg=ACCENT if primary else SURFACE2,
                          fg="#fff" if primary else TEXT,
                          font=FONT_B, relief="flat", bd=0,
                          cursor="hand2", padx=20, pady=0,
                          activebackground="#4347a8" if primary else BORDER,
                          activeforeground="#fff" if primary else TEXT)
            b.pack(side="left", padx=5, pady=12, ipady=5)

        mk("Clear",          self._clear_all,  primary=False)
        mk("🚀  Annotate",   self.on_annotate, primary=True)

    # ──────────────────────────────────────────────────────────────────────────
    #  LEFT PANEL
    # ──────────────────────────────────────────────────────────────────────────
    def _left_panel(self, parent):
        # Use pack so SQL card takes its natural content height
        # (ensures both filter comboboxes are always fully visible)
        sql_card = self._sql_card(parent)
        sql_card.pack(fill="x", pady=(0, 4))
        res_card = self._results_card(parent)
        res_card.pack(fill="both", expand=True)

    # ── SQL + Filters card ────────────────────────────────────────────────
    def _sql_card(self, parent):
        outer = tk.Frame(parent, bg=BG)
        shell = tk.Frame(outer, bg=SURFACE)
        shell.pack(fill="both", expand=True)

        # Header
        hdr = tk.Frame(shell, bg=SURFACE)
        hdr.pack(fill="x", padx=PAD, pady=(PAD, 0))
        tk.Label(hdr, text="SQL Query", bg=SURFACE, fg=TEXT, font=FONT_LG).pack(side="left")

        # Code textarea — short height so filters below are always visible
        self.query_text = tk.Text(
            shell, font=FONT_MONO, bg=SURFACE2, fg="#2d3748",
            insertbackground=ACCENT, relief="flat", bd=0,
            height=4, padx=PAD, pady=PAD,
            selectbackground=ACCENT_LT, selectforeground=TEXT)
        self.query_text.insert("1.0",
            "SELECT * FROM customer C, orders O\nWHERE C.c_custkey = O.o_custkey;")
        self.query_text.pack(fill="x", padx=PAD, pady=(GAP, 0))

        # Divider
        tk.Frame(shell, bg=BORDER, height=1).pack(fill="x", pady=(GAP, 0))

        # Filters
        flt = tk.Frame(shell, bg=SURFACE)
        flt.pack(fill="x", padx=PAD, pady=PAD)
        tk.Label(flt, text="Planner Constraints",
                 bg=SURFACE, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 8))
        self.join_var = self._filter_row(flt, "Join Strategy",
            ["All", "Hash Join", "Nested Loop", "Merge Join"])
        self.scan_var = self._filter_row(flt, "Scan Method",
            ["All", "Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan"])

        return outer

    def _filter_row(self, parent, label, values):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=3)
        tk.Label(row, text=label, bg=SURFACE, fg=SUBTEXT,
                 font=FONT_SM, width=14, anchor="w").pack(side="left")
        var = tk.StringVar(value="All")
        ttk.Combobox(row, textvariable=var, state="readonly",
                     values=values, font=FONT).pack(
            side="left", fill="x", expand=True, padx=(8, 0))
        return var

    # ── Results + Performance card ────────────────────────────────────────
    def _results_card(self, parent):
        outer = tk.Frame(parent, bg=BG)

        # — Results section — fixed 4-row treeview, no PanedWindow timing issues
        res_shell = tk.Frame(outer, bg=SURFACE)
        res_shell.pack(fill="x", pady=(8, 4))

        res_hdr = tk.Frame(res_shell, bg=SURFACE)
        res_hdr.pack(fill="x", padx=PAD, pady=(PAD, 0))
        tk.Label(res_hdr, text="Query Results",
                 bg=SURFACE, fg=TEXT, font=FONT_LG).pack(side="left")
        tk.Label(res_hdr, text="  top 20 rows",
                 bg=SURFACE, fg=SUBTEXT, font=FONT_SM).pack(side="left", pady=4)

        data_f = tk.Frame(res_shell, bg=SURFACE)
        data_f.pack(fill="x", padx=PAD, pady=(GAP, PAD))

        self.data_tree = ttk.Treeview(data_f, height=8)
        vsb_d = ttk.Scrollbar(data_f, orient="vertical",   command=self.data_tree.yview)
        hsb_d = ttk.Scrollbar(data_f, orient="horizontal", command=self.data_tree.xview)
        self.data_tree.configure(yscrollcommand=vsb_d.set, xscrollcommand=hsb_d.set)
        hsb_d.pack(side="bottom", fill="x")
        vsb_d.pack(side="right",  fill="y")
        self.data_tree.pack(fill="x")

        # — Performance section — fills all remaining vertical space
        perf_shell = tk.Frame(outer, bg=SURFACE)
        perf_shell.pack(fill="both", expand=True)

        perf_hdr = tk.Frame(perf_shell, bg=SURFACE)
        perf_hdr.pack(fill="x", padx=PAD, pady=(PAD, 0))
        tk.Label(perf_hdr, text="Query Performance",
                 bg=SURFACE, fg=TEXT, font=FONT_LG).pack(side="left")

        tk.Frame(perf_shell, bg=BORDER, height=1).pack(fill="x", pady=(4, 0))

        self.perf_frame = tk.Frame(perf_shell, bg=SURFACE)
        self.perf_frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)

        self._perf_labels = {}
        for key, icon in [("Planning Time",  "📐"),
                          ("Execution Time", "⚡"),
                          ("Total Cost",     "💰")]:
            row = tk.Frame(self.perf_frame, bg=SURFACE)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=f"{icon}  {key}", bg=SURFACE,
                     fg=SUBTEXT, font=FONT_SM, width=18, anchor="w").pack(side="left")
            val_lbl = tk.Label(row, text="—", bg=SURFACE,
                               fg=TEXT, font=FONT_B, anchor="w")
            val_lbl.pack(side="left")
            self._perf_labels[key] = val_lbl

        return outer

    # ──────────────────────────────────────────────────────────────────────────
    #  RIGHT PANEL — NOTEBOOK
    # ──────────────────────────────────────────────────────────────────────────
    def _right_panel(self, parent):
        shell = tk.Frame(parent, bg=SURFACE)
        shell.pack(fill="both", expand=True, padx=(8, 0))
        nb = ttk.Notebook(shell)
        nb.pack(fill="both", expand=True)
        self.notebook = nb
        self._tab_report(nb)
        self._tab_tabular(nb)
        self._tab_graph(nb)

    # ── Annotated Report ──────────────────────────────────────────────────
    def _tab_report(self, nb):
        f = tk.Frame(nb, bg=SURFACE)
        nb.add(f, text="  Annotated Query 📜  ")

        self.report_text = tk.Text(
            f, font=FONT, bg=SURFACE, fg=TEXT,
            relief="flat", bd=0, wrap="word",
            spacing1=4, spacing2=1,
            padx=PAD + 4, pady=PAD,
            insertbackground=ACCENT,
            selectbackground=ACCENT_LT)
        vsb = ttk.Scrollbar(f, command=self.report_text.yview)
        self.report_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.report_text.pack(fill="both", expand=True)

        # Tags
        self.report_text.tag_configure("title",  font=("Segoe UI", 13, "bold"),
                                       foreground=ACCENT, spacing1=4)
        self.report_text.tag_configure("sql",    font=FONT_MONO_B,
                                       foreground="#2d6a4f", spacing1=4)
        self.report_text.tag_configure("audit",  font=FONT_B,
                                       foreground=RED, spacing1=8)
        # Step heading: indigo wash background-like look via foreground
        self.report_text.tag_configure("step",   font=("Segoe UI", 10, "bold"),
                                       foreground=ACCENT, spacing1=12, spacing3=2)
        self.report_text.tag_configure("how",    font=FONT_B, foreground=GREEN, spacing1=2)
        self.report_text.tag_configure("why",    font=("Segoe UI", 10, "italic"),
                                       foreground=AMBER, spacing1=2)
        self.report_text.tag_configure("plain",      font=FONT, foreground=TEXT)
        self.report_text.tag_configure("alt_detail",  font=FONT,
                                       foreground="#94a3b8", spacing1=0)
        self.report_text.tag_configure("math_res",    font=FONT_B, foreground=RED)
        self.report_text.tag_configure("math_pg",     font=FONT_B, foreground=AMBER)
        self.report_text.tag_configure("math_block",  font=FONT, foreground="#475569") # slate-grey for derivations
        self.report_text.tag_configure("highlight",   font=FONT_B, foreground="#be185d") # pink for table names
        self.report_text.tag_configure("summary",     font=("Segoe UI", 11, "bold"),
                                       foreground="#2563eb", spacing1=8, spacing3=4)
        self.report_text.tag_configure("summary_item", font=FONT, foreground="#1e293b",
                                       lmargin1=20, lmargin2=40, spacing1=2)

    # ── Tabular View ──────────────────────────────────────────────────────
    def _tab_tabular(self, nb):
        f = tk.Frame(nb, bg=BG)
        nb.add(f, text="  Tabular View 📊  ")
        vp = ttk.PanedWindow(f, orient=tk.VERTICAL)
        vp.pack(fill="both", expand=True, padx=PAD, pady=PAD)

        tree_shell = tk.Frame(vp, bg=SURFACE)
        vp.add(tree_shell, weight=3)
        tk.Label(tree_shell, text="Execution Plan Tree",
                 bg=SURFACE, fg=TEXT, font=FONT_B).pack(anchor="w", padx=PAD, pady=(PAD, GAP))

        tf = tk.Frame(tree_shell, bg=SURFACE)
        tf.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))
        self.qep_tree = ttk.Treeview(tf, columns=("cost","rows"), selectmode="browse")
        self.qep_tree.heading("#0",   text="Operation")
        self.qep_tree.heading("cost", text="Total Cost")
        self.qep_tree.heading("rows", text="Est. Rows")
        self.qep_tree.column("#0",   minwidth=160)
        self.qep_tree.column("cost", width=120, anchor="e")
        self.qep_tree.column("rows", width=120, anchor="e")
        vsb = ttk.Scrollbar(tf, command=self.qep_tree.yview)
        self.qep_tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.qep_tree.pack(fill="both", expand=True)
        self.qep_tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        self.tree_det = self._detail_block(vp)

    # ── Graphical View ────────────────────────────────────────────────────
    def _tab_graph(self, nb):
        f = tk.Frame(nb, bg=BG)
        nb.add(f, text="  Graphical View 🌿  ")
        vp = ttk.PanedWindow(f, orient=tk.VERTICAL)
        vp.pack(fill="both", expand=True, padx=PAD, pady=PAD)

        cvs_shell = tk.Frame(vp, bg=SURFACE)
        vp.add(cvs_shell, weight=3)

        zbar = tk.Frame(cvs_shell, bg=SURFACE)
        zbar.pack(fill="x", padx=PAD, pady=(PAD, 4))
        tk.Label(zbar, text="Zoom", bg=SURFACE, fg=SUBTEXT, font=FONT_SM).pack(side="left")
        self.zoom_slider = ttk.Scale(zbar, from_=0.3, to=1.5,
                                     orient="horizontal", command=self.on_zoom)
        self.zoom_slider.set(1.0)
        self.zoom_slider.pack(side="left", fill="x", expand=True, padx=GAP)

        cvs_wrap = tk.Frame(cvs_shell, bg=SURFACE2)
        cvs_wrap.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))
        self.canvas = tk.Canvas(cvs_wrap, bg=SURFACE2, highlightthickness=0)
        vsb = ttk.Scrollbar(cvs_wrap, orient="vertical",   command=self.canvas.yview)
        hsb = ttk.Scrollbar(cvs_wrap, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        hsb.pack(side="bottom", fill="x")
        vsb.pack(side="right",  fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.tooltip_lbl = tk.Label(
            self.canvas, text="", bg=TEXT, fg="#fff",
            font=FONT_SM, padx=10, pady=6, relief="flat")

        self.graph_det = self._detail_block(vp)

    def _detail_block(self, vp):
        frame = tk.Frame(vp, bg=SURFACE)
        vp.add(frame, weight=2)
        tk.Label(frame, text="Node Details",
                 bg=SURFACE, fg=TEXT, font=FONT_B).pack(anchor="w", padx=PAD, pady=(PAD, GAP))
        txt = tk.Text(frame, font=FONT_MONO, bg=SURFACE2, fg=TEXT,
                      relief="flat", bd=0, wrap="word",
                      padx=PAD, pady=GAP, state="disabled",
                      insertbackground=ACCENT, selectbackground=ACCENT_LT)
        vsb = ttk.Scrollbar(frame, command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        txt.pack(fill="both", expand=True, padx=(PAD, 0), pady=(0, PAD))
        return txt

    # ──────────────────────────────────────────────────────────────────────────
    #  DATA & EVENTS
    # ──────────────────────────────────────────────────────────────────────────
    def on_annotate(self):
        q = self.query_text.get("1.0","end").strip()
        if not q: return
        self._clear_all()
        self.run_annotation_cb(
            q,
            {"join_filter": self.join_var.get(), "scan_filter": self.scan_var.get()},
            self.update_result)

    def update_result(self, error, res, qep_json, node_details, data, stats):
        if error:
            if error == "constraint_bypass":
                msg = (
                    "⚠️  Query cannot be executed with the selected filter constraints.\n\n"
                    "PostgreSQL's optimizer bypassed your requested plan method.\n"
                    "This happens when:\n"
                    "  • No index exists on the join/filter columns\n"
                    "  • The requested method is incompatible with this query shape\n\n"
                    "Try setting the filter back to 'All' to see the optimal plan."
                )
                self.report_text.config(state="normal")
                self.report_text.delete("1.0", "end")
                self.report_text.insert("end", msg, "audit")
                self.report_text.config(state="disabled")
            elif "QEP Error" in error or "could not" in error.lower():
                friendly = (
                    "⚠️  Query execution not possible with the selected filter settings.\n\n"
                    "PostgreSQL cannot satisfy ALL the chosen join/scan constraints for this query.\n"
                    "Try relaxing the filter to 'All' or choosing a compatible method."
                )
                self.report_text.config(state="normal")
                self.report_text.delete("1.0", "end")
                self.report_text.insert("end", friendly, "audit")
                self.report_text.config(state="disabled")
            else:
                messagebox.showerror("Error", error)
            return
        self.node_details_map = node_details or {}

        self._fill_report(res)
        if qep_json:
            plan = qep_json[0]["Plan"]
            self._fill_tree("", plan)
            self._fill_graph(plan, 1100, 60, 600)
            self.canvas.config(scrollregion=self.canvas.bbox("all"))
        if data:
            self._fill_data(data)
        if stats:
            self._fill_perf(stats, qep_json)
        self._sync_det("Select any plan node to display its cost derivation here.")

    # ── Report: only step-by-step, no SQL repeat, no audit ──────────────
    def _fill_report(self, res):
        t = self.report_text
        t.config(state="normal"); t.delete("1.0","end")

        # ── Part 1: Expert Derivation ──────────────────────────────────────
        # t.insert("end", "[ EXPERT DERIVATION ]\n", "summary")

        current_tag = "plain"
        for line in res.get("annotated_query","").split("\n"):
            stripped = line.strip()
            # Skip the audit block entirely
            if any(k in stripped for k in ("=== ELITE", "📍 PRIMARY", "💡 RECOMMENDATION",
                                           "====================", "Audit",
                                           "This step accounts for")):
                continue
                
            if stripped.startswith("--- STEP"):
                current_tag = "plain"
                t.insert("end", stripped + "\n", "step")
            elif any(k in stripped for k in ("Join Condition:", "Index Cond:", "Filter Condition:", "Hash Key:", "Grouping By:", "Index Used:", "Matches sorted inputs")):
                # Key info stays Green but matches Alt indentation if prefixed with >>>
                if stripped.startswith(">>>"):
                    t.insert("end", "      " + stripped[3:].lstrip() + "\n", "how")
                else:
                    t.insert("end", line + "\n", "how")
            elif stripped.startswith(">>>"):
                # Muted details take precedence (no colored math results inside alt plans)
                t.insert("end", "      " + stripped[3:].lstrip() + "\n", "alt_detail")
            elif stripped.startswith("[MATHEMATICAL DERIVATION]"):
                current_tag = "how"
                t.insert("end", line + "\n", current_tag)
            elif stripped.startswith("[PLAN SELECTION RATIONALE]"):
                current_tag = "why"
                t.insert("end", line + "\n", current_tag)
            elif "RESULT:" in stripped or "COST:" in stripped:
                # Colorize cost results
                tag = "math_res" if "RESULT:" in stripped else "math_pg"
                t.insert("end", line + "\n", tag)
            elif any(k in stripped for k in ("Formula:", "Computation:", "Input:", "Parameters:",
                                           "Memory Model", "System Check", "Join Complexity",
                                           "Phase CPU", "One-Pass", "HDD Spill", "Retention",
                                           "Strategy:", "In-Memory Sort", "External Merge", "Mechanism:",
                                           "B-Tree:", "I/O Model:", "Selectivity:", "Probability:", "Page Count:")):
                t.insert("end", line + "\n", "math_block")
            elif stripped == "":
                current_tag = "plain"
                t.insert("end", "\n", "plain")
            else:
                # Use current_tag for block consistency (HOW stays Green, WHY stays Amber)
                t.insert("end", line + "\n", current_tag)
        t.config(state="disabled")

    # ── Tree ──────────────────────────────────────────────────────────────
    def _fill_tree(self, parent, node):
        ntype = node.get("Node Type","?")
        item = self.qep_tree.insert(parent, "end",
                   text=f"  {ntype}",
                   values=(f"  {node.get('Total Cost',0):.2f}",
                           f"  {node.get('Plan Rows',0):,}"),
                   open=True)
        self.tree_item_to_node[item] = node.get("_ui_node_id")
        for c in node.get("Plans",[]): self._fill_tree(item, c)

    # ── Graph ─────────────────────────────────────────────────────────────
    def _fill_graph(self, node, x, y, dx):
        nid   = node.get("_ui_node_id","")
        ntype = node.get("Node Type","Op")
        if   "Scan" in ntype:                         fill, bd = C_SCAN
        elif "Join" in ntype or ntype=="Nested Loop": fill, bd = C_JOIN
        else:                                          fill, bd = C_OTHER

        W, H = 100, 34
        # shadow
        self.canvas.create_rectangle(
            x-W+3, y-H+4, x+W+3, y+H+4,
            fill="#c8cce0", outline="", tags=(nid,))
        # card
        self.canvas.create_rectangle(
            x-W, y-H, x+W, y+H,
            fill=fill, outline=bd, width=2, tags=(nid, "node"))
        # title — clip long names to fit the card
        short = ntype if len(ntype) <= 14 else ntype[:13] + "…"
        self.canvas.create_text(
            x, y-10, text=short,
            font=("Segoe UI", 9, "bold"), fill=TEXT, tags=(nid,"node"))
        # cost hint
        self.canvas.create_text(
            x, y+10, text=f"cost {node.get('Total Cost',0):.1f}",
            font=("Segoe UI", 7), fill=SUBTEXT, tags=(nid,"node"))

        self.canvas.tag_bind(nid, "<Enter>",    lambda e, n=node: self._show_tip(e, n))
        self.canvas.tag_bind(nid, "<Leave>",    lambda e: self.tooltip_lbl.place_forget())
        self.canvas.tag_bind(nid, "<Button-1>", lambda e, n=nid: self._select_node(n))

        plans = node.get("Plans",[])
        for i, ch in enumerate(plans):
            cx = x - (len(plans)-1)*dx/2 + i*dx
            cy = y + 125
            self.canvas.create_line(
                x, y+H, cx, cy-H,
                arrow="last", fill="#aab0cc", width=1.5, smooth=True)
            # floor at 230 so two 200-px-wide nodes can never overlap
            self._fill_graph(ch, cx, cy, max(dx / 1.9, 230))

    def _show_tip(self, event, node):
        self.tooltip_lbl.config(
            text=f"{node.get('Node Type')}  ·  cost {node.get('Total Cost',0):.2f}"
                 f"  ·  rows {node.get('Plan Rows'):,}"
                 f"\nRelation: {node.get('Relation Name','—')}")
        self.tooltip_lbl.place(x=event.x+14, y=event.y+14)

    # ── Data (5 rows, fixed-width columns → horizontal scroll) ────────────
    def _fill_data(self, data):
        cols, rows = data
        self.data_tree["columns"] = cols
        self.data_tree["show"]    = "headings"
        for c in cols:
            self.data_tree.heading(c, text=c.upper())
            self.data_tree.column(c, width=130, minwidth=80, stretch=False, anchor="w")
        for i, r in enumerate(rows[:20]):
            self.data_tree.insert("","end", values=r,
                                  tags=("alt",) if i%2 else ())
        self.data_tree.tag_configure("alt", background=SURFACE2)

    # ── Performance pane ──────
    def _fill_perf(self, stats, qep_json):
        # stats_res is the raw output of EXPLAIN (ANALYZE, FORMAT JSON)
        # it is a list of dicts; Planning Time and Execution Time are at the root
        try:
            s = stats[0] if stats and isinstance(stats, list) else (stats if stats else {})
            pt = s.get("Planning Time",  "—")
            et = s.get("Execution Time", "—")
        except Exception:
            pt = et = "—"

        tc = qep_json[0]["Plan"].get("Total Cost", None) if qep_json else None

        self._perf_labels["Planning Time"].config(
            text=f"{pt:.3f} ms" if isinstance(pt, (int, float)) else "—")
        self._perf_labels["Execution Time"].config(
            text=f"{et:.3f} ms" if isinstance(et, (int, float)) else "—")
        self._perf_labels["Total Cost"].config(
            text=f"{tc:.2f} cost units" if isinstance(tc, float) else "—")

    # ── Node selection sync ───────────────────────────────────────────────
    def _select_node(self, node_id):
        d = self.node_details_map.get(node_id,
            "No mathematical derivation for this intermediate operator.")
        for w in (self.tree_det, self.graph_det):
            w.config(state="normal"); w.delete("1.0","end")
            
            current_tag = "plain"
            for line in d.split("\n"):
                stripped = line.strip()
                if any(k in stripped for k in ("Join Condition:", "Index Cond:", "Filter Condition:", "Hash Key:", "Grouping By:", "Index Used:", "Matches sorted inputs")):
                    w.insert("end", line + "\n", "how")
                elif stripped.startswith(">>>"):
                    w.insert("end", line + "\n", "alt_detail")
                elif "FORMULA RESULT:" in stripped:
                    w.insert("end", line + "\n", "math_res")
                elif "POSTGRESQL COST:" in stripped:
                    w.insert("end", line + "\n", "math_pg")
                elif any(k in stripped for k in ("Join Condition:", "Index Cond:", "Filter Condition:", "Hash Key:", "Grouping By:", "Index Used:", "Matches sorted inputs")):
                    w.insert("end", line + "\n", "how")
                elif any(k in stripped for k in ("Formula:", "Computation:", "Input:", "Parameters:",
                                               "Memory Model", "System Check", "Join Complexity",
                                               "Phase CPU", "One-Pass", "HDD Spill", "Retention",
                                               "Strategy:", "In-Memory Sort", "External Merge", "Mechanism:",
                                               "B-Tree:", "I/O Model:", "Selectivity:", "Probability:", "Page Count:")):
                    w.insert("end", line + "\n", "math_block")
                elif "[PLAN SELECTION RATIONALE]" in stripped:
                    current_tag = "why"
                    w.insert("end", line + "\n", current_tag)
                elif "[MATHEMATICAL DERIVATION]" in stripped:
                    current_tag = "how"
                    w.insert("end", line + "\n", current_tag)
                elif stripped.startswith("Step"):
                    w.insert("end", line + "\n", "step")
                else:
                    w.insert("end", line + "\n", current_tag)
            
            w.config(state="disabled")

    def on_tree_select(self, _):
        sel = self.qep_tree.selection()
        if sel:
            nid = self.tree_item_to_node.get(sel[0])
            if nid: self._select_node(nid)

    def _sync_det(self, msg):
        for w in (self.tree_det, self.graph_det):
            w.config(state="normal"); w.delete("1.0","end")
            w.insert("end", msg); w.config(state="disabled")

    # ── Zoom ──────────────────────────────────────────────────────────────
    def on_zoom(self, val):
        if not hasattr(self,"canvas"): return
        s = float(val)/self.zoom_scale
        self.canvas.scale("all", 0, 0, s, s)
        self.zoom_scale = float(val)
        self.canvas.config(scrollregion=self.canvas.bbox("all"))

    # ── Clear ─────────────────────────────────────────────────────────────
    def _clear_all(self):
        self.report_text.config(state="normal")
        self.report_text.delete("1.0","end")
        self.report_text.config(state="disabled")
        self.qep_tree.delete(*self.qep_tree.get_children())
        self.data_tree.delete(*self.data_tree.get_children())
        self.canvas.delete("all")
        self.node_details_map  = {}
        self.tree_item_to_node = {}
        for lbl in self._perf_labels.values(): lbl.config(text="—")
        self._sync_det("Ready — run a query to begin analysis.")

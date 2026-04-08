"""
interface.py
============
Tkinter GUI for the PostgreSQL Query Comprehension Engine.

Builds the main application window including the query editor, annotation
panel, graph visualisation, tabular plan view, and results pane.
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading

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
        self.show_math_var     = tk.BooleanVar(value=False)
        self.expanded_steps    = set()
        self.detail_math_expanded = {}
        self.analysis_in_progress = False
        self.cancel_analysis_flag = [False]  # Use list for thread-safe modification

        self._styles()
        self._layout()
        
        # Create loading overlay (initially hidden)
        self._create_loading_overlay()

    # ──────────────────────────────────────────────────────────────────────────
    #  LOADING OVERLAY
    # ──────────────────────────────────────────────────────────────────────────
    def _create_loading_overlay(self):
        """Create a full-screen modal overlay with loading indicator and cancel button."""
        self.loading_overlay = tk.Frame(self, bg="#000000", relief="flat", bd=0)
        self.loading_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.loading_overlay.lift()
        
        # Semi-transparent background effect (approximate)
        self.loading_overlay.configure(bg="#333333")
        
        # Center container
        center = tk.Frame(self.loading_overlay, bg=SURFACE, relief="solid", bd=2)
        center.place(relx=0.5, rely=0.5, anchor="center", width=350, height=200)
        
        # Title
        tk.Label(
            center,
            text="Analyzing Query...",
            bg=SURFACE,
            fg=TEXT,
            font=("Segoe UI", 14, "bold"),
            pady=16
        ).pack()
        
        # Loading spinner (animated dots)
        self.loading_status = tk.Label(
            center,
            text="Running analysis",
            bg=SURFACE,
            fg=SUBTEXT,
            font=FONT,
            pady=8
        )
        self.loading_status.pack()
        
        # Cancel button
        cancel_btn = tk.Button(
            center,
            text="Cancel",
            command=self._request_cancel,
            bg=RED,
            fg="#fff",
            font=FONT_B,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=24,
            pady=8,
            activebackground="#991111",
            activeforeground="#fff"
        )
        cancel_btn.pack(pady=16)
        
        # Initially hide
        self.loading_overlay.place_forget()
        self._animate_loading_counter = 0
    
    def _animate_loading_indicator(self):
        """Animate the loading status text with rotating dots."""
        if not self.analysis_in_progress or self.cancel_analysis_flag[0]:
            return
        
        dots = ["●", "●●", "●●●", "●●●●"][self._animate_loading_counter % 4]
        self.loading_status.configure(text=f"Running analysis {dots}")
        self._animate_loading_counter += 1
        # Schedule next animation frame
        self.after(300, self._animate_loading_indicator)
    
    def _show_loading_overlay(self):
        """Display the loading overlay and block all UI interaction."""
        self.analysis_in_progress = True
        self.cancel_analysis_flag[0] = False  # Reset flag
        self._animate_loading_counter = 0
        
        # Show overlay
        self.loading_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.loading_overlay.lift()
        
        # Start animation
        self._animate_loading_indicator()
    
    def _hide_loading_overlay(self):
        """Hide the loading overlay and re-enable UI."""
        self.analysis_in_progress = False
        self.loading_overlay.place_forget()
    
    def _request_cancel(self):
        """Signal the analysis thread to cancel."""
        self.cancel_analysis_flag[0] = True
        self.loading_status.configure(text="Cancelling...")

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
        s.configure("Zoom.TScale", background=SURFACE, troughcolor="#4ade80")  # green trough for zoom
        s.layout("Zoom.TScale", s.layout("Horizontal.TScale"))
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
            selectbackground="#c7d2fe",
            selectforeground=TEXT)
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
                                       foreground="#2563eb", spacing1=6, spacing3=2)
        self.report_text.tag_configure("summary_item", font=FONT, foreground="#1e293b",
                                       lmargin1=20, lmargin2=40, spacing1=1)
        self.report_text.tag_configure("center", justify="center")
        self.report_text.tag_configure("summary_access", font=FONT_B, foreground="#0f766e",
                                       lmargin1=24, lmargin2=44, spacing1=1)
        self.report_text.tag_configure("summary_join", font=FONT_B, foreground="#7c3aed",
                                       lmargin1=24, lmargin2=44, spacing1=1)
        self.report_text.tag_configure("summary_query", font=("Consolas", 9), foreground="#1e293b",
                                       lmargin1=24, lmargin2=44, spacing1=1)
        self.report_text.tag_configure("inline_query_heading",
                                       font=("Segoe UI", 12, "bold"),
                                       foreground="#1d4ed8",
                                       lmargin1=24, lmargin2=44, spacing1=4, spacing3=2)
        self.report_text.tag_configure(
            "code_block",
            font=("Consolas", 9),
            foreground="#1e293b",
            background="#f3f4f6",
            lmargin1=28,
            lmargin2=48,
            rmargin=18,
            spacing1=4,
            spacing3=6
        )
        self.report_text.tag_configure("math_toggle", font=("Segoe UI", 9, "bold", "underline"),
                                       foreground=ACCENT, spacing1=8)
        self.report_text.tag_configure("mech", font=("Segoe UI", 10, "italic"),
                                       foreground="#475569", spacing1=1)
        self.report_text.tag_configure("metrics", font=("Segoe UI", 9, "bold"),
                                       foreground="#be185d", spacing1=4)
        self.report_text.tag_configure("rat", font=("Consolas", 10),
                                       foreground="#ca8a04", spacing1=0)
        self.report_text.tag_configure("mono", font=("Consolas", 9),
                                       foreground="#475569", spacing1=0)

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
        self.zoom_slider = ttk.Scale(zbar, from_=0.2, to=0.5,
                                     orient="horizontal", command=self.on_zoom, style="Zoom.TScale")
        self.zoom_slider.set(0.5)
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
        self._configure_detail_tags(txt)
        return txt

    def _configure_detail_tags(self, txt):
        txt.tag_configure("step", font=("Segoe UI", 10, "bold"), foreground=ACCENT, spacing1=8, spacing3=2)
        txt.tag_configure("summary", font=("Segoe UI", 10, "bold"), foreground="#2563eb", spacing1=4, spacing3=1)
        txt.tag_configure("plain", font=FONT_MONO, foreground=TEXT)
        txt.tag_configure("mech", font=("Segoe UI", 10, "italic"), foreground="#475569", spacing1=1)
        txt.tag_configure("rat", font=("Consolas", 10), foreground="#ca8a04", spacing1=1)
        txt.tag_configure("metrics", font=("Segoe UI", 9, "bold"), foreground="#be185d", spacing1=2)
        txt.tag_configure("math_toggle", font=("Segoe UI", 9, "bold", "underline"), foreground=ACCENT, spacing1=4)
        txt.tag_configure("math_block", font=("Consolas", 9), foreground="#475569", spacing1=0)
    def _refresh_report_if_data(self):
        if hasattr(self, '_last_res'):
            self._fill_report(self._last_res)

    def toggle_step_math(self, i, anchor_y=None):
        tag = f"math_toggle_{i}"
        pre_ranges = self.report_text.tag_ranges(tag)
        pre_anchor_idx = str(pre_ranges[0]) if pre_ranges else None
        pre_top_idx = self.report_text.index("@0,0")
        pre_offset = 0
        try:
            if pre_anchor_idx:
                pre_offset = int(self.report_text.count(pre_top_idx, pre_anchor_idx, "displaylines")[0])
        except Exception:
            pre_offset = 0

        if i in self.expanded_steps:
            self.expanded_steps.remove(i)
        else:
            self.expanded_steps.add(i)
        self._refresh_report_if_data()
        self.report_text.update_idletasks()

        ranges = self.report_text.tag_ranges(tag)
        if not ranges:
            return
        anchor_idx = str(ranges[0])
        try:
            post_top_idx = self.report_text.index("@0,0")
            post_offset = int(self.report_text.count(post_top_idx, anchor_idx, "displaylines")[0])
            delta = post_offset - pre_offset
            if delta != 0:
                self.report_text.yview_scroll(delta, "units")
            self.report_text.update_idletasks()
        except Exception:
            # Fallback for unexpected index parsing edge cases.
            self.report_text.see(anchor_idx)
            self.report_text.update_idletasks()

    def _on_math_toggle_click(self, event, idx):
        self.toggle_step_math(idx, anchor_y=event.y)
        # Stop Text widget default click behavior (cursor/view adjustments).
        return "break"

    # ──────────────────────────────────────────────────────────────────────────
    #  DATA & EVENTS
    # ──────────────────────────────────────────────────────────────────────────
    def on_annotate(self):
        q = self.query_text.get("1.0","end").strip()
        if not q: return
        self._clear_all()
        
        # Show loading overlay
        self._show_loading_overlay()
        
        # Run analysis in background thread
        analysis_thread = threading.Thread(
            target=self.run_annotation_cb,
            args=(
                q,
                {"join_filter": self.join_var.get(), "scan_filter": self.scan_var.get()},
                self.update_result,
                self.cancel_analysis_flag  # Pass flag for cancellation
            ),
            daemon=True
        )
        analysis_thread.start()

    def update_result(self, error, res, qep_json, node_details, data, stats):
        if error:
            err_l = error.lower()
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
            elif ("syntax error" in err_l or "parse error" in err_l or
                  "does not exist" in err_l or "undefined" in err_l or
                  "invalid input syntax" in err_l or "operator does not exist" in err_l or
                  "relation" in err_l and "does not exist" in err_l or
                  "column" in err_l and "does not exist" in err_l):
                friendly = (
                    "⚠️  SQL query error.\n\n"
                    "PostgreSQL could not execute the query text as written.\n"
                    "Please verify syntax, table/column names, aliases, and data types.\n\n"
                    f"Details: {error}"
                )
                self.report_text.config(state="normal")
                self.report_text.delete("1.0", "end")
                self.report_text.insert("end", friendly, "audit")
                self.report_text.config(state="disabled")
            elif "QEP Error" in error:
                if "could not devise a query plan" in err_l or "enable_" in err_l or "constraint" in err_l:
                    friendly = (
                        "⚠️  Query execution not possible with the selected filter settings.\n\n"
                        "PostgreSQL cannot satisfy ALL the chosen join/scan constraints for this query.\n"
                        "Try relaxing the filter to 'All' or choosing a compatible method."
                    )
                else:
                    friendly = (
                        "⚠️  SQL query error.\n\n"
                        "PostgreSQL could not execute the query text as written.\n"
                        "Please verify syntax, table/column names, aliases, and data types.\n\n"
                        f"Details: {error}"
                    )
                self.report_text.config(state="normal")
                self.report_text.delete("1.0", "end")
                self.report_text.insert("end", friendly, "audit")
                self.report_text.config(state="disabled")
            elif "could not" in err_l:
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
            
            # Hide loading overlay on error
            self._hide_loading_overlay()
            return
        
        self._last_res = res  # CACHE FOR TOGGLE
        self.expanded_steps = set() # Reset on new query
        self.node_details_map = node_details or {}

        self._fill_report(res)
        if qep_json:
            plan = qep_json[0]["Plan"]
            self._fill_tree("", plan)
            self._fill_graph(plan, 1100, 60, 280)
            self.canvas.config(scrollregion=self.canvas.bbox("all"))
            self.zoom_scale = 1.0
            self.zoom_slider.set(0.5)
            self.on_zoom(self.zoom_slider.get())
            # Center horizontally, top vertically
            bbox = self.canvas.bbox("all")
            if bbox:
                x1, y1, x2, y2 = bbox
                total_w = x2 - x1
                total_h = y2 - y1
                canvas_w = self.canvas.winfo_width()
                canvas_h = self.canvas.winfo_height()
                x_frac = max(0, (total_w / 2 - canvas_w / 2) / total_w) if total_w > canvas_w else 0
                y_frac = 0
                self.canvas.xview_moveto(x_frac)
                self.canvas.yview_moveto(y_frac)
            else:
                self.canvas.xview_moveto(0)
                self.canvas.yview_moveto(0)
        if data:
            self._fill_data(data)
        if stats:
            self._fill_perf(stats, qep_json)
        
        # Hide loading overlay and re-enable UI
        self._hide_loading_overlay()
        self._sync_det("Select any plan node to display its cost derivation here.")

    # ── Report: only step-by-step, no SQL repeat, no audit ──────────────
    def _fill_report(self, res):
        t = self.report_text
        t.config(state="normal"); t.delete("1.0","end")
        summary = res.get("summary", [])
        if summary:
            query_sketch = ""
            comment_lines = []
            access_parts = []
            join_parts = []
            for line in summary:
                if line.startswith("Query Sketch: "):
                    query_sketch = line[len("Query Sketch: "):]
                elif line.startswith("Execution Flow: "):
                    comment_lines.append(f"- {line}")
                elif line.startswith("Access: "):
                    payload = line[len("Access: "):]
                    access_parts = [p.strip().rstrip(".") for p in payload.split(". ") if p.strip()]
                elif line.startswith("Join: "):
                    payload = line[len("Join: "):]
                    join_parts = [p.strip().rstrip(".") for p in payload.split(". ") if p.strip()]
                else:
                    comment_lines.append(f"- {line}")

            t.insert("end", "[ SUMMARY ]\n", ("summary", "center"))
            # Start code-block styling before the inline query label.
            code_start = t.index("end")
            t.insert("end", "Inline Query\n", "inline_query_heading")
            block_lines = []
            if query_sketch:
                line = f"{query_sketch}\n"
                t.insert("end", line, "summary_query")
                block_lines.append(line.rstrip("\n"))
            t.insert("end", "/*\n", "summary_query")
            block_lines.append("/*")
            t.insert("end", "Query Summary:\n", "summary_query")
            block_lines.append("Query Summary:")
            for c in comment_lines:
                if c.startswith("- Tables: ") or c.startswith("- Filters: ") or c.startswith("- Execution Flow: "):
                    t.insert("end", f"{c}\n", "summary_query")
                    block_lines.append(c)
            if access_parts:
                t.insert("end", "- Access:\n", "summary_query")
                block_lines.append("- Access:")
                for p in access_parts:
                    t.insert("end", f"  - {p}.\n", "summary_query")
                    block_lines.append(f"  - {p}.")
            if join_parts:
                t.insert("end", "- Join:\n", "summary_query")
                block_lines.append("- Join:")
                for p in join_parts:
                    t.insert("end", f"  - {p}.\n", "summary_query")
                    block_lines.append(f"  - {p}.")
            t.insert("end", "*/\n", "summary_query")
            block_lines.append("*/")
            self._latest_summary_block = "\n".join(block_lines)
            code_end = t.index("end-1c")
            t.tag_add("code_block", code_start, code_end)
            t.insert("end", "\u2500"*48 + "\n", "plain")
            t.insert("end", "[ DETAILED FLOW ]\n", ("summary", "center"))
        
        for i, step in enumerate(res.get("steps", [])):
            # Step Heading
            t.insert("end", f"{step['title']}\n", "step")
            
            # 1. LOGIC
            t.insert("end", "[ LOGIC ]\n", "summary")
            t.insert("end", step.get("logic", "N/A") + "\n", "plain")
            
            # 2. MECHANISM
            t.insert("end", "[ MECHANISM ]\n", "summary")
            mech_start = t.index("end-1c")
            t.insert("end", step.get("mechanism", "N/A") + "\n", "mech")
            mech_end = t.index("end-1c")
            self._highlight_report_terms(mech_start, mech_end)

            # 3. PLANNER RATIONALE (Always visible summary)
            if step.get("rationale"):
                t.insert("end", "[ PLANNER RATIONALE ]\n", "summary")
                rat_start = t.index("end-1c")
                t.insert("end", step["rationale"] + "\n", "rat")
                rat_end = t.index("end-1c")
                self._highlight_report_terms(rat_start, rat_end)

            # 4. METRICS
            t.insert("end", "[ METRICS ]\n", "summary")
            t.insert("end", step.get("metrics", "N/A") + "\n", "metrics")
            
            # 5. MATHEMATICAL DERIVATION (Toggleable)
            if step.get("math"):
                is_expanded = i in self.expanded_steps
                lbl = "[ Hide Cost Explanation \u25b4 ]" if is_expanded else "[ See Cost Explanation \u25be ]"
                tag = f"math_toggle_{i}"
                
                t.insert("end", f"{lbl}\n", ("math_toggle", tag))
                
                if is_expanded:
                    t.insert("end", step["math"] + "\n", "math_block")
                
            t.insert("end", "\u2500"*48 + "\n", "plain")

        recs = res.get("recommendations", [])
        t.insert("end", "[ RECOMMENDED FIXES ]\n", ("summary", "center"))
        if recs:
            for r in recs:
                t.insert("end", f"- {r}\n", "summary_item")
                if r.startswith("🛠 Fix"):
                    t.insert("end", "\n", "plain")
        else:
            t.insert("end", "- No fixes for now.\n", "summary_item")
        t.insert("end", "\u2500"*48 + "\n", "plain")

        self._bind_toggles(res)
        t.config(state="disabled")

    def _highlight_report_terms(self, start_idx, end_idx):
        txt = self.report_text
        patterns = [
            r"\m[a-z]_[a-z0-9_]+\M",  # key-like identifiers: l_orderkey
            r"\mLIMIT\M",
            r"\mTop-N\M",
            r"\mwork_mem\M",
            r"\mGroupAggregate\M",
            r"\mHash Join\M",
            r"\mNested Loop\M",
            r"\mMerge Join\M",
        ]
        for p in patterns:
            pos = start_idx
            while True:
                match = txt.search(p, pos, stopindex=end_idx, regexp=True)
                if not match:
                    break
                count = tk.IntVar()
                txt.search(p, match, stopindex=end_idx, regexp=True, count=count)
                length = max(1, count.get())
                txt.tag_add("highlight", match, f"{match}+{length}c")
                pos = f"{match}+{length}c"

    def _bind_toggles(self, res):
        for i, _ in enumerate(res.get("steps", [])):
            tag = f"math_toggle_{i}"
            # Capture i and block default Text click behavior.
            self.report_text.tag_bind(tag, "<Button-1>", lambda e, idx=i: self._on_math_toggle_click(e, idx))
            self.report_text.tag_bind(tag, "<Enter>", lambda e, t=tag: self.report_text.tag_config(t, foreground="#1e40af"))
            self.report_text.tag_bind(tag, "<Leave>", lambda e, t=tag: self.report_text.tag_config(t, foreground=ACCENT))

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

    # ── Graph helpers ─────────────────────────────────────────────────────
    def _subtree_profile(self, node):
        """
        Returns (left_profile, right_profile), where each profile is a list of
        horizontal offsets from this node's center for each depth level.

        Depth 0 is this node itself.
        """
        plans = node.get("Plans", [])

        # leaf
        if not plans:
            return [0], [0]

        # one child -> vertically below, same x, but depth continues
        if len(plans) == 1:
            c_left, c_right = self._subtree_profile(plans[0])
            return [0] + c_left, [0] + c_right

        # two children
        left_node, right_node = plans[0], plans[1]
        ll, lr = self._subtree_profile(left_node)
        rl, rr = self._subtree_profile(right_node)

        sep = self._required_separation(left_node, right_node)
        left_x = -sep / 2
        right_x = sep / 2

        out_left = [0]
        out_right = [0]

        max_depth = max(len(ll), len(rl))
        for d in range(max_depth):
            xs_left = []
            xs_right = []

            if d < len(ll):
                xs_left.append(left_x + ll[d])
                xs_right.append(left_x + lr[d])

            if d < len(rl):
                xs_left.append(right_x + rl[d])
                xs_right.append(right_x + rr[d])

            out_left.append(min(xs_left))
            out_right.append(max(xs_right))

        return out_left, out_right
    
    def _required_separation(self, left_node, right_node):
        """
        Minimum center-to-center separation between two sibling subtrees.

        Compare the right contour of the left subtree against the left contour
        of the right subtree at every depth where both exist.
        """
        default_spacing = 240
        node_half_width = 100
        visual_gap = 30

        ll, lr = self._subtree_profile(left_node)
        rl, rr = self._subtree_profile(right_node)

        overlap_depth = min(len(lr), len(rl))
        needed = default_spacing

        for d in range(overlap_depth):
            # Need:
            # (right subtree center + rl[d] - node_half_width)
            #   - (left subtree center + lr[d] + node_half_width)
            # >= visual_gap
            #
            # So center separation must be at least:
            # lr[d] - rl[d] + 2*node_half_width + visual_gap
            sep_here = lr[d] - rl[d] + (2 * node_half_width) + visual_gap
            needed = max(needed, sep_here)

        return needed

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

        plans = node.get("Plans", [])
        if plans:
            cy = y + 150

            if len(plans) == 1:
                ch = plans[0]
                cx = x
                self.canvas.create_line(
                    x, y + H, cx, cy - H,
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True
                )
                self._fill_graph(ch, cx, cy, dx)

            elif len(plans) == 2:
                left_node, right_node = plans[0], plans[1]
                sep = self._required_separation(left_node, right_node)

                left_x = x - sep / 2
                right_x = x + sep / 2

                self.canvas.create_line(
                    x, y + H, left_x, cy - H,
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True
                )
                self.canvas.create_line(
                    x, y + H, right_x, cy - H,
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True
                )

                self._fill_graph(left_node, left_x, cy, dx)
                self._fill_graph(right_node, right_x, cy, dx)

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

            lines = d.split("\n")
            step_title = lines[0] if lines else "Step"
            logic = mechanism = rationale = metrics = math = ""
            section = None
            for line in lines[1:]:
                s = line.strip()
                if s == "[ LOGIC ]":
                    section = "logic"; continue
                if s == "[ MECHANISM ]":
                    section = "mechanism"; continue
                if s == "[ PLANNER RATIONALE ]":
                    section = "rationale"; continue
                if s == "[ METRICS ]":
                    section = "metrics"; continue
                if s == "[ MATHEMATICAL DERIVATION ]":
                    section = "math"; continue
                if section == "logic": logic += line + "\n"
                elif section == "mechanism": mechanism += line + "\n"
                elif section == "rationale": rationale += line + "\n"
                elif section == "metrics": metrics += line + "\n"
                elif section == "math": math += line + "\n"

            w.insert("end", step_title + "\n", "step")
            w.insert("end", "[ LOGIC ]\n", "summary")
            w.insert("end", logic.strip() + "\n", "plain")
            w.insert("end", "[ MECHANISM ]\n", "summary")
            w.insert("end", mechanism.strip() + "\n", "mech")
            if rationale.strip():
                w.insert("end", "[ PLANNER RATIONALE ]\n", "summary")
                w.insert("end", rationale.strip() + "\n", "rat")
            if metrics.strip():
                w.insert("end", "[ METRICS ]\n", "summary")
                w.insert("end", metrics.strip() + "\n", "metrics")
            if math.strip():
                expanded = self.detail_math_expanded.get(node_id, False)
                lbl = "[ Hide Cost Explanation ▴ ]" if expanded else "[ See Cost Explanation ▾ ]"
                tag = f"detail_math_toggle_{node_id}"
                w.insert("end", lbl + "\n", ("math_toggle", tag))
                if expanded:
                    w.insert("end", math.strip() + "\n", "math_block")
                w.tag_bind(tag, "<Button-1>", lambda e, nid=node_id: self._toggle_detail_math(nid))
                w.tag_bind(tag, "<Enter>", lambda e, t=tag, wid=w: wid.tag_config(t, foreground="#1e40af"))
                w.tag_bind(tag, "<Leave>", lambda e, t=tag, wid=w: wid.tag_config(t, foreground=ACCENT))
            w.config(state="disabled")

    def _toggle_detail_math(self, node_id):
        self.detail_math_expanded[node_id] = not self.detail_math_expanded.get(node_id, False)
        self._select_node(node_id)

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
        self.zoom_slider.set(0.5)
        self.zoom_scale = 1.0
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        for lbl in self._perf_labels.values(): lbl.config(text="—")
        self._sync_det("Ready — run a query to begin analysis.")

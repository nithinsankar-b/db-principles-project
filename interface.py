# -*- coding: utf-8 -*-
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
import re

# ─── Colour Palette (Refined Light) ────────────────────────────────────────
BG        = "#edf0fa"
SURFACE   = "#ffffff"
SURFACE2  = "#f3f5fc"
SURFACE3  = "#e8ecf7"
BORDER    = "#cfd6ed"
BORDER2   = "#b6c0e0"
ACCENT    = "#4e4bdc"
ACCENT2   = "#706fe8"
ACCENT_LT = "#eaeaff"
TEXT      = "#1b1f42"
SUBTEXT   = "#5c6280"
GREEN     = "#0a7a4c"
AMBER     = "#92400e"
RED       = "#bf2a2a"
STEP_BG   = "#f0f4ff"

C_SCAN  = ("#dbeafe", "#3b82f6")
C_JOIN  = ("#ede9fe", "#7c3aed")
C_OTHER = ("#fef9c3", "#d97706")

PAD = 16
GAP = 8

FONT        = ("Segoe UI", 10)
FONT_B      = ("Segoe UI", 10, "bold")
FONT_SM     = ("Segoe UI",  9)
FONT_LG     = ("Segoe UI", 13, "bold")
FONT_MONO   = ("Consolas",  10)
FONT_MONO_B = ("Consolas",  10, "bold")

# Badge palette: (background, foreground) cycling per callout index
_BADGE = [
    ("#4e4bdc", "#ffffff"),   # indigo
    ("#0a7a4c", "#ffffff"),   # green
    ("#bf2a2a", "#ffffff"),   # red
    ("#0369a1", "#ffffff"),   # blue
    ("#7c3aed", "#ffffff"),   # violet
    ("#be185d", "#ffffff"),   # pink
    ("#0f766e", "#ffffff"),   # teal
    ("#92400e", "#ffffff"),   # amber
]

# Circled unicode digit characters for callout badges
_SUP = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"]


def _lighten(hex_color, amount=0.82):
    """Blend hex_color toward white by `amount` (0=original, 1=white)."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    r = int(r + (255 - r) * amount)
    g = int(g + (255 - g) * amount)
    b = int(b + (255 - b) * amount)
    return f"#{r:02x}{g:02x}{b:02x}"


class AppInterface(tk.Tk):
    def __init__(self, run_annotation_cb):
        super().__init__()
        self.title("QEP Annotator  ·  PostgreSQL")
        self.geometry("1600x960")
        self.minsize(1100, 680)
        self.configure(bg=BG)
        self.run_annotation_cb = run_annotation_cb

        self.node_details_map     = {}
        self.tree_item_to_node    = {}
        self.zoom_scale           = 1.0
        self.show_math_var        = tk.BooleanVar(value=False)
        self.expanded_steps       = set()
        self.detail_math_expanded = {}
        self.analysis_in_progress = False
        self.cancel_analysis_flag = [False]
        self._callout_bwidgets    = []   # track embedded badge Label widgets for cleanup

        self._styles()
        self._layout()
        self._create_loading_overlay()

    # ──────────────────────────────────────────────────────────────────────────
    #  LOADING OVERLAY
    # ──────────────────────────────────────────────────────────────────────────
    def _create_loading_overlay(self):
        """Create a full-screen modal overlay with loading indicator and cancel button."""
        self.loading_overlay = tk.Frame(self, bg="#1a1d40", relief="flat", bd=0)
        self.loading_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.loading_overlay.lift()

        center = tk.Frame(self.loading_overlay, bg=SURFACE, relief="flat", bd=0,
                          highlightbackground=BORDER2, highlightthickness=2)
        center.place(relx=0.5, rely=0.5, anchor="center", width=380, height=220)

        # Accent bar at top of modal
        tk.Frame(center, bg=ACCENT, height=4).pack(fill="x")

        tk.Label(center, text="Analyzing Query…", bg=SURFACE, fg=TEXT,
                 font=("Segoe UI", 14, "bold"), pady=16).pack()

        self.loading_status = tk.Label(center, text="Running analysis",
                                       bg=SURFACE, fg=SUBTEXT, font=FONT, pady=6)
        self.loading_status.pack()

        cancel_btn = tk.Button(
            center, text="  Cancel  ",
            command=self._request_cancel,
            bg=RED, fg="#fff", font=FONT_B, relief="flat",
            bd=0, cursor="hand2", padx=24, pady=8,
            activebackground="#991111", activeforeground="#fff"
        )
        cancel_btn.pack(pady=14)

        self.loading_overlay.place_forget()
        self._animate_loading_counter = 0

    def _animate_loading_indicator(self):
        if not self.analysis_in_progress or self.cancel_analysis_flag[0]:
            return
        dots = ["●", "● ●", "● ● ●", "● ● ● ●"][self._animate_loading_counter % 4]
        self.loading_status.configure(text=f"Running analysis  {dots}")
        self._animate_loading_counter += 1
        self.after(350, self._animate_loading_indicator)

    def _show_loading_overlay(self):
        self.analysis_in_progress = True
        self.cancel_analysis_flag[0] = False
        self._animate_loading_counter = 0
        self.loading_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.loading_overlay.lift()
        self._animate_loading_indicator()

    def _hide_loading_overlay(self):
        self.analysis_in_progress = False
        self.loading_overlay.place_forget()

    def _request_cancel(self):
        self.cancel_analysis_flag[0] = True
        self.loading_status.configure(text="Cancelling…")

    # ──────────────────────────────────────────────────────────────────────────
    #  STYLES
    # ──────────────────────────────────────────────────────────────────────────
    def _styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=FONT,
                    borderwidth=0, relief="flat")
        s.configure("TFrame",  background=BG)
        s.configure("TLabel",  background=BG, foreground=TEXT, font=FONT)

        tab_pad = [22, 10]
        s.configure("TNotebook", background=SURFACE2, tabmargins=[2, 2, 0, 0])
        s.configure("TNotebook.Tab", background=SURFACE2, foreground=SUBTEXT,
                    font=FONT_B, padding=tab_pad)
        s.map("TNotebook.Tab",
              background=[("selected", SURFACE)],
              foreground=[("selected", ACCENT)],
              padding=[("selected", tab_pad)])

        s.configure("Treeview",
                    background=SURFACE, foreground=TEXT,
                    fieldbackground=SURFACE, rowheight=28, font=FONT)
        s.configure("Treeview.Heading",
                    background=SURFACE2, foreground=SUBTEXT,
                    font=FONT_SM, relief="flat")
        s.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", "#fff")])

        for o in ("Vertical", "Horizontal"):
            s.configure(f"{o}.TScrollbar",
                        background=BORDER, troughcolor=SURFACE2,
                        arrowcolor=BORDER, borderwidth=0, relief="flat", width=8)

        s.configure("TCombobox",
                    fieldbackground=SURFACE2, background=SURFACE2,
                    foreground=TEXT, selectbackground=ACCENT,
                    selectforeground="#fff", arrowcolor=SUBTEXT)
        s.map("TCombobox",
              fieldbackground=[("readonly", SURFACE2)],
              foreground=[("readonly", TEXT)])

        s.configure("TScale", background=SURFACE, troughcolor=BORDER)
        s.configure("Zoom.TScale", background=SURFACE, troughcolor="#60a5fa")
        s.layout("Zoom.TScale", s.layout("Horizontal.TScale"))
        s.configure("TPanedwindow", background=BORDER)

    # ──────────────────────────────────────────────────────────────────────────
    #  ROOT LAYOUT
    # ──────────────────────────────────────────────────────────────────────────
    def _layout(self):
        # Accent stripe at very top of window
        tk.Frame(self, bg=ACCENT, height=4).pack(fill="x")
        self._topbar()
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(10, 14))
        paned = ttk.PanedWindow(body, orient=tk.HORIZONTAL)
        paned.pack(fill="both", expand=True)
        left  = tk.Frame(paned, bg=BG)
        right = tk.Frame(paned, bg=BG)
        paned.add(left,  weight=1)
        paned.add(right, weight=3)
        self._left_panel(left)
        self._right_panel(right)

    # ── Top bar ───────────────────────────────────────────────────────────────
    def _topbar(self):
        bar = tk.Frame(self, bg=SURFACE, height=56)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        # Brand area with logo icon
        brand = tk.Frame(bar, bg=SURFACE)
        brand.pack(side="left", padx=18, fill="y")

        logo_cv = tk.Canvas(brand, width=30, height=30, bg=SURFACE, highlightthickness=0)
        logo_cv.pack(side="left", pady=13)
        logo_cv.create_oval(1, 1, 29, 29, fill=ACCENT, outline="")
        logo_cv.create_text(15, 15, text="Q", fill="white", font=("Segoe UI", 12, "bold"))

        tk.Label(brand, text="  QEP Annotator", bg=SURFACE, fg=TEXT,
                 font=("Segoe UI", 13, "bold")).pack(side="left", pady=16)
        tk.Label(brand, text="  ·  PostgreSQL Query Plan Visualiser",
                 bg=SURFACE, fg=SUBTEXT, font=FONT_SM).pack(side="left", pady=16)

        # Buttons
        btn_f = tk.Frame(bar, bg=SURFACE)
        btn_f.pack(side="right", padx=18, fill="y")

        for text, cmd, primary in [
            ("Clear",        self._clear_all,  False),
            ("🚀  Annotate", self.on_annotate, True),
        ]:
            b = tk.Button(btn_f, text=text, command=cmd,
                          bg=ACCENT if primary else SURFACE2,
                          fg="#fff" if primary else TEXT,
                          font=FONT_B, relief="flat", bd=0,
                          cursor="hand2", padx=22, pady=0,
                          activebackground="#3b38b5" if primary else BORDER,
                          activeforeground="#fff" if primary else TEXT)
            b.pack(side="left", padx=5, pady=13, ipady=5)
            if primary:
                b.bind("<Enter>", lambda e, w=b: w.configure(bg="#3b38b5"))
                b.bind("<Leave>", lambda e, w=b: w.configure(bg=ACCENT))
            else:
                b.bind("<Enter>", lambda e, w=b: w.configure(bg=BORDER))
                b.bind("<Leave>", lambda e, w=b: w.configure(bg=SURFACE2))

    # ──────────────────────────────────────────────────────────────────────────
    #  LEFT PANEL
    # ──────────────────────────────────────────────────────────────────────────
    def _left_panel(self, parent):
        self._sql_card(parent).pack(fill="x", pady=(0, 6))
        self._results_card(parent).pack(fill="both", expand=True)

    # ── SQL + Filters card ────────────────────────────────────────────────────
    def _sql_card(self, parent):
        outer = tk.Frame(parent, bg=BG)
        card = tk.Frame(outer, bg=SURFACE,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="both", expand=True)

        # Card header bar
        hdr = tk.Frame(card, bg=SURFACE2)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  SQL Query", bg=SURFACE2, fg=TEXT,
                 font=FONT_LG).pack(side="left", padx=PAD, pady=10)

        # Code editor
        self.query_text = tk.Text(
            card, font=FONT_MONO, bg=SURFACE3, fg="#2d3748",
            insertbackground=ACCENT, relief="flat", bd=0,
            height=5, padx=PAD, pady=10,
            selectbackground=ACCENT_LT, selectforeground=TEXT)
        self.query_text.insert("1.0",
            "SELECT * FROM customer C, orders O\nWHERE C.c_custkey = O.o_custkey;")
        self.query_text.pack(fill="x", padx=PAD, pady=(8, 0))

        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", pady=(8, 0))

        # Planner filters
        flt = tk.Frame(card, bg=SURFACE)
        flt.pack(fill="x", padx=PAD, pady=PAD)
        tk.Label(flt, text="Planner Constraints",
                 bg=SURFACE, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 6))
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

    # ── Results + Performance card ────────────────────────────────────────────
    def _results_card(self, parent):
        outer = tk.Frame(parent, bg=BG)

        # Query Results
        res_card = tk.Frame(outer, bg=SURFACE,
                            highlightbackground=BORDER, highlightthickness=1)
        res_card.pack(fill="x", pady=(0, 6))

        res_hdr = tk.Frame(res_card, bg=SURFACE2)
        res_hdr.pack(fill="x")
        tk.Label(res_hdr, text="  Query Results", bg=SURFACE2, fg=TEXT,
                 font=FONT_LG).pack(side="left", padx=PAD, pady=10)
        tk.Label(res_hdr, text="top 20 rows  ",
                 bg=SURFACE2, fg=SUBTEXT, font=FONT_SM).pack(side="right", pady=10)

        df = tk.Frame(res_card, bg=SURFACE)
        df.pack(fill="x", padx=PAD, pady=(GAP, PAD))
        self.data_tree = ttk.Treeview(df, height=7)
        vsb_d = ttk.Scrollbar(df, orient="vertical",   command=self.data_tree.yview)
        hsb_d = ttk.Scrollbar(df, orient="horizontal", command=self.data_tree.xview)
        self.data_tree.configure(yscrollcommand=vsb_d.set, xscrollcommand=hsb_d.set)
        hsb_d.pack(side="bottom", fill="x")
        vsb_d.pack(side="right",  fill="y")
        self.data_tree.pack(fill="x")

        # Performance metrics
        perf_card = tk.Frame(outer, bg=SURFACE,
                             highlightbackground=BORDER, highlightthickness=1)
        perf_card.pack(fill="both", expand=True)

        perf_hdr = tk.Frame(perf_card, bg=SURFACE2)
        perf_hdr.pack(fill="x")
        tk.Label(perf_hdr, text="  Query Performance",
                 bg=SURFACE2, fg=TEXT, font=FONT_LG).pack(side="left", padx=PAD, pady=10)

        self.perf_frame = tk.Frame(perf_card, bg=SURFACE)
        self.perf_frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)

        self._perf_labels = {}
        for key, icon, color in [
            ("Planning Time",  "📐", "#2563eb"),
            ("Execution Time", "⚡", "#7c3aed"),
            ("Total Cost",     "💰", GREEN),
        ]:
            row = tk.Frame(self.perf_frame, bg=SURFACE)
            row.pack(fill="x", pady=5)
            tk.Label(row, text=f"{icon}  {key}", bg=SURFACE,
                     fg=SUBTEXT, font=FONT_SM, width=18, anchor="w").pack(side="left")
            val_lbl = tk.Label(row, text="—", bg=SURFACE,
                               fg=color, font=("Segoe UI", 11, "bold"), anchor="w")
            val_lbl.pack(side="left")
            self._perf_labels[key] = val_lbl

        return outer

    # ──────────────────────────────────────────────────────────────────────────
    #  RIGHT PANEL — NOTEBOOK  (4 tabs)
    # ──────────────────────────────────────────────────────────────────────────
    def _right_panel(self, parent):
        card = tk.Frame(parent, bg=SURFACE,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="both", expand=True, padx=(8, 0))
        nb = ttk.Notebook(card)
        nb.pack(fill="both", expand=True, padx=1, pady=1)
        self.notebook = nb
        self._tab_summary(nb)           # Tab 1 — default
        self._tab_tabular(nb)           # Tab 2
        self._tab_graph(nb)             # Tab 3
        self._tab_expert_analysis(nb)   # Tab 4 — last

    # ── Tab 1: Summary — pointer-annotated query diagram ─────────────────────
    def _tab_summary(self, nb):
        f = tk.Frame(nb, bg=SURFACE)
        nb.add(f, text="  Summary 📋  ")

        # Outer scroll canvas so the whole summary is scrollable
        self._sum_outer = tk.Canvas(f, bg=SURFACE, highlightthickness=0)
        _vsb = ttk.Scrollbar(f, command=self._sum_outer.yview)
        self._sum_outer.configure(yscrollcommand=_vsb.set)
        _vsb.pack(side="right", fill="y")
        self._sum_outer.pack(fill="both", expand=True)

        self._sum_body = tk.Frame(self._sum_outer, bg=SURFACE)
        _win = self._sum_outer.create_window(0, 0, anchor="nw", window=self._sum_body)

        def _body_cfg(e):
            self._sum_outer.configure(scrollregion=self._sum_outer.bbox("all"))
        def _outer_cfg(e):
            self._sum_outer.itemconfigure(_win, width=e.width)
        self._sum_body.bind("<Configure>", _body_cfg)
        self._sum_outer.bind("<Configure>", _outer_cfg)

        # Mousewheel
        def _mw(e):
            self._sum_outer.yview_scroll(int(-1 * (e.delta / 120)), "units")
        self._sum_outer.bind("<MouseWheel>", _mw)
        self._sum_body.bind("<MouseWheel>", _mw)

        # Initial hint
        self._sum_hint = tk.Label(
            self._sum_body,
            text="Run a query to see the annotated summary.",
            bg=SURFACE, fg=SUBTEXT, font=("Segoe UI", 11))
        self._sum_hint.pack(pady=60)

        # Dummy summary_text kept so error-path code compiles fine
        self.summary_text = tk.Text(self._sum_body, height=0, width=0)
        self.summary_text.tag_configure("audit", font=FONT_B, foreground=RED, spacing1=8)

    # ── Tab 2: Expert Analysis (step-by-step) ────────────────────────────────
    def _tab_expert_analysis(self, nb):
        f = tk.Frame(nb, bg=SURFACE)
        nb.add(f, text="  Expert Analysis 🔬  ")

        self.expert_text = tk.Text(
            f, font=FONT, bg=SURFACE, fg=TEXT,
            relief="flat", bd=0, wrap="word",
            spacing1=4, spacing2=1,
            padx=PAD + 4, pady=PAD,
            insertbackground=ACCENT,
            selectbackground="#c7d2fe",
            selectforeground=TEXT)
        vsb = ttk.Scrollbar(f, command=self.expert_text.yview)
        self.expert_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.expert_text.pack(fill="both", expand=True)

        t = self.expert_text
        t.tag_configure("title",    font=("Segoe UI", 13, "bold"),
                        foreground=ACCENT, spacing1=4)
        t.tag_configure("audit",    font=FONT_B, foreground=RED, spacing1=8)
        t.tag_configure("step",     font=("Segoe UI", 10, "bold"),
                        foreground=ACCENT, spacing1=12, spacing3=2)
        t.tag_configure("plain",    font=FONT, foreground=TEXT)
        t.tag_configure("math_block", font=FONT, foreground="#475569")
        t.tag_configure("highlight",  font=FONT_B, foreground="#be185d")
        t.tag_configure("summary",    font=("Segoe UI", 11, "bold"),
                        foreground="#2563eb", spacing1=6, spacing3=2)
        t.tag_configure("summary_item", font=FONT, foreground="#1e293b",
                        lmargin1=20, lmargin2=40, spacing1=1)
        t.tag_configure("center", justify="center")
        t.tag_configure("math_toggle",
                        font=("Segoe UI", 9, "bold", "underline"),
                        foreground=ACCENT, spacing1=8)
        t.tag_configure("mech",    font=("Segoe UI", 10, "italic"),
                        foreground="#475569", spacing1=1)
        t.tag_configure("metrics", font=("Segoe UI", 9, "bold"),
                        foreground="#be185d", spacing1=4)
        t.tag_configure("rat",     font=("Consolas", 10),
                        foreground="#ca8a04", spacing1=0)
        t.tag_configure("mono",    font=("Consolas", 9),
                        foreground="#475569", spacing1=0)
        t.tag_configure("empty_hint",
                        font=("Segoe UI", 11), foreground=SUBTEXT,
                        spacing1=20, justify="center")

    # ── Tab 3: Tabular View ───────────────────────────────────────────────────
    def _tab_tabular(self, nb):
        f = tk.Frame(nb, bg=BG)
        nb.add(f, text="  Tabular View 📊  ")
        vp = ttk.PanedWindow(f, orient=tk.VERTICAL)
        vp.pack(fill="both", expand=True, padx=PAD, pady=PAD)

        tree_shell = tk.Frame(vp, bg=SURFACE)
        vp.add(tree_shell, weight=3)
        tk.Label(tree_shell, text="Execution Plan Tree",
                 bg=SURFACE, fg=TEXT, font=FONT_B).pack(
            anchor="w", padx=PAD, pady=(PAD, GAP))

        tf = tk.Frame(tree_shell, bg=SURFACE)
        tf.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))
        self.qep_tree = ttk.Treeview(tf, columns=("cost", "rows"), selectmode="browse")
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

    # ── Tab 4: Graphical View ─────────────────────────────────────────────────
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
                                     orient="horizontal", command=self.on_zoom,
                                     style="Zoom.TScale")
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
                 bg=SURFACE, fg=TEXT, font=FONT_B).pack(
            anchor="w", padx=PAD, pady=(PAD, GAP))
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
        txt.tag_configure("step",     font=("Segoe UI", 10, "bold"), foreground=ACCENT,    spacing1=8, spacing3=2)
        txt.tag_configure("summary",  font=("Segoe UI", 10, "bold"), foreground="#2563eb", spacing1=4, spacing3=1)
        txt.tag_configure("plain",    font=FONT_MONO, foreground=TEXT)
        txt.tag_configure("mech",     font=("Segoe UI", 10, "italic"), foreground="#475569", spacing1=1)
        txt.tag_configure("rat",      font=("Consolas", 10), foreground="#ca8a04", spacing1=1)
        txt.tag_configure("metrics",  font=("Segoe UI", 9, "bold"), foreground="#be185d", spacing1=2)
        txt.tag_configure("math_toggle", font=("Segoe UI", 9, "bold", "underline"), foreground=ACCENT, spacing1=4)
        txt.tag_configure("math_block",  font=("Consolas", 9), foreground="#475569", spacing1=0)

    # ──────────────────────────────────────────────────────────────────────────
    #  TOGGLE / REFRESH HELPERS
    # ──────────────────────────────────────────────────────────────────────────
    def _refresh_report_if_data(self):
        if hasattr(self, "_last_res"):
            self._fill_expert(self._last_res)

    def toggle_step_math(self, i, anchor_y=None):
        tag = f"math_toggle_{i}"
        pre_ranges = self.expert_text.tag_ranges(tag)
        pre_anchor_idx = str(pre_ranges[0]) if pre_ranges else None
        pre_top_idx = self.expert_text.index("@0,0")
        pre_offset = 0
        try:
            if pre_anchor_idx:
                pre_offset = int(self.expert_text.count(pre_top_idx, pre_anchor_idx, "displaylines")[0])
        except Exception:
            pre_offset = 0

        if i in self.expanded_steps:
            self.expanded_steps.remove(i)
        else:
            self.expanded_steps.add(i)
        self._refresh_report_if_data()
        self.expert_text.update_idletasks()

        ranges = self.expert_text.tag_ranges(tag)
        if not ranges:
            return
        anchor_idx = str(ranges[0])
        try:
            post_top_idx = self.expert_text.index("@0,0")
            post_offset = int(self.expert_text.count(post_top_idx, anchor_idx, "displaylines")[0])
            delta = post_offset - pre_offset
            if delta != 0:
                self.expert_text.yview_scroll(delta, "units")
            self.expert_text.update_idletasks()
        except Exception:
            self.expert_text.see(anchor_idx)
            self.expert_text.update_idletasks()

    def _on_math_toggle_click(self, event, idx):
        self.toggle_step_math(idx, anchor_y=event.y)
        return "break"

    # ──────────────────────────────────────────────────────────────────────────
    #  ANNOTATE BUTTON
    # ──────────────────────────────────────────────────────────────────────────
    def on_annotate(self):
        q = self.query_text.get("1.0", "end").strip()
        if not q:
            return
        self._clear_all()
        self._show_loading_overlay()
        threading.Thread(
            target=self.run_annotation_cb,
            args=(
                q,
                {"join_filter": self.join_var.get(), "scan_filter": self.scan_var.get()},
                self.update_result,
                self.cancel_analysis_flag,
            ),
            daemon=True,
        ).start()

    # ──────────────────────────────────────────────────────────────────────────
    #  RESULT CALLBACK
    # ──────────────────────────────────────────────────────────────────────────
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
            elif ("syntax error" in err_l or "parse error" in err_l or
                  "does not exist" in err_l or "undefined" in err_l or
                  "invalid input syntax" in err_l or "operator does not exist" in err_l or
                  ("relation" in err_l and "does not exist" in err_l) or
                  ("column"   in err_l and "does not exist" in err_l)):
                msg = (
                    "⚠️  SQL query error.\n\n"
                    "PostgreSQL could not execute the query text as written.\n"
                    "Please verify syntax, table/column names, aliases, and data types.\n\n"
                    f"Details: {error}"
                )
            elif "QEP Error" in error:
                if "could not devise" in err_l or "enable_" in err_l or "constraint" in err_l:
                    msg = (
                        "⚠️  Query execution not possible with the selected filter settings.\n\n"
                        "PostgreSQL cannot satisfy ALL the chosen join/scan constraints.\n"
                        "Try relaxing the filter to 'All' or choosing a compatible method."
                    )
                else:
                    msg = (
                        "⚠️  SQL query error.\n\n"
                        "PostgreSQL could not execute the query text as written.\n"
                        "Please verify syntax, table/column names, aliases, and data types.\n\n"
                        f"Details: {error}"
                    )
            elif "could not" in err_l:
                msg = (
                    "⚠️  Query execution not possible with the selected filter settings.\n\n"
                    "PostgreSQL cannot satisfy ALL the chosen join/scan constraints.\n"
                    "Try relaxing the filter to 'All' or choosing a compatible method."
                )
            else:
                self._hide_loading_overlay()
                messagebox.showerror("Error", error)
                return

            self._show_summary_error(msg)
            self.expert_text.config(state="normal")
            self.expert_text.delete("1.0", "end")
            self.expert_text.insert("end", msg, "audit")
            self.expert_text.config(state="disabled")
            self._hide_loading_overlay()
            return

        self._last_res = res
        self.expanded_steps = set()
        self.node_details_map = node_details or {}

        self._fill_summary(res)
        self._fill_expert(res)

        if qep_json:
            plan = qep_json[0]["Plan"]
            self._fill_tree("", plan)
            self._fill_graph(plan, 1100, 60, 280)
            self.canvas.config(scrollregion=self.canvas.bbox("all"))
            self.zoom_scale = 1.0
            self.zoom_slider.set(0.5)
            self.on_zoom(self.zoom_slider.get())
            bbox = self.canvas.bbox("all")
            if bbox:
                x1, y1, x2, y2 = bbox
                total_w = x2 - x1
                canvas_w = self.canvas.winfo_width()
                x_frac = max(0, (total_w / 2 - canvas_w / 2) / total_w) if total_w > canvas_w else 0
                self.canvas.xview_moveto(x_frac)
                self.canvas.yview_moveto(0)
            else:
                self.canvas.xview_moveto(0)
                self.canvas.yview_moveto(0)
        if data:
            self._fill_data(data)
        if stats:
            self._fill_perf(stats, qep_json)

        self._hide_loading_overlay()
        self._sync_det("Select any plan node to display its cost derivation here.")

    # ──────────────────────────────────────────────────────────────────────────
    #  FILL: SUMMARY TAB  (pointer annotation diagram)
    # ──────────────────────────────────────────────────────────────────────────
    def _parse_callouts(self, summary):
        """Return list of (primary_token, extra_tokens, description, bg, fg).

        One Access: line per scan, one Join: line per join (from annotation.py).
        For joins, extra_tokens contains the RHS column so both sides of the
        equality are highlighted in the SQL display.
        Handles: Seq Scan, Index Scan, Index Only Scan, Bitmap Heap Scan,
                 Hash Join, Nested Loop, Merge Join.
        """
        callouts = []
        for line in summary:
            if line.startswith("Access: "):
                payload = line[len("Access: "):].strip()
                m = re.search(r'\bon\s+(\w+)', payload, re.IGNORECASE)
                if m:
                    bg, fg = _BADGE[len(callouts) % len(_BADGE)]
                    callouts.append((m.group(1), [], payload, bg, fg))

            elif line.startswith("Join: "):
                payload = line[len("Join: "):].strip()
                # Extract both sides: "on (a.lhs = b.rhs)" → lhs_col, rhs_col
                m = re.search(
                    r'\bon\s+\(?(\w+\.(\w+))\s*=\s*(\w+\.(\w+))',
                    payload, re.IGNORECASE)
                if m:
                    lhs  = m.group(2)   # column part of left side
                    rhs  = m.group(4)   # column part of right side
                    bg, fg = _BADGE[len(callouts) % len(_BADGE)]
                    callouts.append((lhs, [rhs], payload, bg, fg))
                else:
                    # Fallback: single-column join
                    m2 = re.search(r'\bon\s+\(?(\w+\.\w+|\w+)', payload,
                                   re.IGNORECASE)
                    if m2:
                        raw = m2.group(1)
                        token = raw.split(".")[-1] if "." in raw else raw
                        bg, fg = _BADGE[len(callouts) % len(_BADGE)]
                        callouts.append((token, [], payload, bg, fg))
        return callouts

    def _show_summary_error(self, msg):
        """Display an error message inside the scrollable summary body."""
        for w in self._callout_bwidgets:
            try:
                w.destroy()
            except Exception:
                pass
        self._callout_bwidgets.clear()
        for child in self._sum_body.winfo_children():
            child.destroy()
        hdr = tk.Frame(self._sum_body, bg=RED)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  Error", bg=RED, fg="white",
                 font=("Segoe UI", 12, "bold")).pack(side="left", padx=16, pady=10)
        tk.Label(self._sum_body, text=msg, bg=SURFACE, fg=TEXT,
                 font=FONT, wraplength=700, justify="left",
                 anchor="nw").pack(anchor="w", padx=PAD, pady=PAD)

    def _fill_summary(self, res):
        """Build the pointer-annotation layout: SQL | connector lines | cards."""
        # Destroy old badge widgets
        for w in self._callout_bwidgets:
            try:
                w.destroy()
            except Exception:
                pass
        self._callout_bwidgets.clear()

        # Rebuild the entire body
        for child in self._sum_body.winfo_children():
            child.destroy()

        summary = res.get("summary", [])
        recs    = res.get("recommendations", [])

        # Always use the user's actual SQL — never the reconstructed query_sketch
        raw_sql   = self.query_text.get("1.0", "end").strip()
        exec_flow = next(
            (line[len("Execution Flow: "):] for line in summary
             if line.startswith("Execution Flow: ")), "")
        callouts  = self._parse_callouts(summary)

        # ── Header bar ────────────────────────────────────────────────────────
        hdr = tk.Frame(self._sum_body, bg=ACCENT)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  📋  Query Summary",
                 bg=ACCENT, fg="white",
                 font=("Segoe UI", 12, "bold")).pack(side="left", padx=16, pady=12)

        # Execution flow pill — wraplength bound dynamically so it never overflows
        if exec_flow:
            pill = tk.Frame(self._sum_body, bg=ACCENT_LT)
            pill.pack(fill="x")
            flow_lbl = tk.Label(
                pill,
                text=f"  Execution Flow  →  {exec_flow}",
                bg=ACCENT_LT, fg=ACCENT,
                font=("Segoe UI", 9, "italic"),
                justify="left", anchor="w")
            flow_lbl.pack(side="left", padx=16, pady=6, fill="x", expand=True)
            flow_lbl.bind(
                "<Configure>",
                lambda e, lbl=flow_lbl: lbl.config(wraplength=max(200, e.width - 16)))

        # ── Column labels ──────────────────────────────────────────────────────
        col_hdr = tk.Frame(self._sum_body, bg=SURFACE2)
        col_hdr.pack(fill="x", padx=PAD, pady=(PAD, 0))
        tk.Label(col_hdr, text="  SQL Query",
                 bg=SURFACE2, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=4, pady=4)
        tk.Label(col_hdr, text="Annotations  ",
                 bg=SURFACE2, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(side="right", padx=4, pady=4)

        # ── Three-column annotation row ────────────────────────────────────────
        annot_row = tk.Frame(self._sum_body, bg=SURFACE)
        annot_row.pack(fill="both", expand=True, padx=PAD, pady=(2, 0))

        # LEFT — SQL text widget
        sql_wrap = tk.Frame(annot_row, bg=SURFACE,
                            highlightbackground=BORDER, highlightthickness=1)
        sql_wrap.pack(side="left", fill="y")

        sql_top = tk.Frame(sql_wrap, bg=SURFACE3)
        sql_top.pack(fill="x")
        tk.Label(sql_top, text="  SQL  ", bg=SURFACE3, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=4, pady=4)

        sql_w = tk.Text(
            sql_wrap, font=FONT_MONO, bg=SURFACE3, fg="#2d4a38",
            width=44, padx=12, pady=10,
            relief="flat", bd=0, wrap="word",
            state="disabled", cursor="arrow",
            selectbackground=ACCENT_LT)
        sql_w.pack(fill="x")
        self._sum_sql_w = sql_w

        sql_w.tag_configure("kw",    font=FONT_MONO_B, foreground="#1d4ed8")
        sql_w.tag_configure("plain", font=FONT_MONO,   foreground="#2d4a38")

        # MIDDLE — connector canvas (draws S-curve lines)
        conn = tk.Canvas(annot_row, bg=SURFACE, width=100, highlightthickness=0)
        conn.pack(side="left", fill="y")
        self._sum_conn = conn

        # RIGHT — annotation cards frame
        cards_outer = tk.Frame(annot_row, bg=SURFACE)
        cards_outer.pack(side="left", fill="both", expand=True, padx=(0, 0))
        self._sum_cards_outer = cards_outer

        # Insert SQL with keyword highlighting
        sql_w.config(state="normal")
        _KW = re.compile(
            r'\b(SELECT|FROM|WHERE|JOIN|ON|AND|OR|ORDER\s+BY|GROUP\s+BY|HAVING|'
            r'LIMIT|AS|INNER|LEFT|RIGHT|OUTER|CROSS|NATURAL|USING|DISTINCT|IN|NOT|LIKE)\b',
            re.IGNORECASE)
        for sql_line in raw_sql.splitlines():
            pos = 0
            for m in _KW.finditer(sql_line):
                if m.start() > pos:
                    sql_w.insert("end", sql_line[pos:m.start()], "plain")
                sql_w.insert("end", m.group(), "kw")
                pos = m.end()
            if pos < len(sql_line):
                sql_w.insert("end", sql_line[pos:], "plain")
            sql_w.insert("end", "\n", "plain")

        # Highlight tokens and insert inline badges.
        # For join tokens: start search from "FROM" so column names that also
        # appear in the SELECT projection don't get highlighted there instead.
        from_pos = sql_w.search("FROM", "1.0", nocase=True) or "1.0"
        found = []   # (idx, token, desc, bg, fg, text_index_of_primary_token)
        for i, (token, extra_tokens, desc, bg, fg) in enumerate(callouts):
            is_join   = bool(extra_tokens) or desc.split()[0] in (
                "Hash", "Nested", "Merge")  # join or join-fallback
            start_pos = from_pos if is_join else "1.0"
            pos = sql_w.search(token, start_pos, nocase=True)
            if pos:
                end_pos = f"{pos}+{len(token)}c"
                hl_tag = f"_hl_{i}"
                sql_w.tag_configure(
                    hl_tag,
                    background=_lighten(bg, 0.80),
                    foreground=bg,
                    font=FONT_MONO_B)
                sql_w.tag_add(hl_tag, pos, end_pos)
                sup = _SUP[i] if i < len(_SUP) else f"{i+1}"
                badge = tk.Label(
                    sql_w, text=sup, bg=bg, fg=fg,
                    font=("Segoe UI", 7, "bold"),
                    padx=2, pady=0, relief="flat", cursor="arrow")
                self._callout_bwidgets.append(badge)
                sql_w.window_create(end_pos, window=badge)
                # Highlight the RHS of a join condition (same colour, no badge)
                # Also search from FROM to skip select-list occurrences
                for et in extra_tokens:
                    epos = sql_w.search(et, from_pos, nocase=True)
                    if epos:
                        etag = f"_hl_{i}_rhs"
                        sql_w.tag_configure(
                            etag,
                            background=_lighten(bg, 0.80),
                            foreground=bg,
                            font=FONT_MONO_B)
                        sql_w.tag_add(etag, epos, f"{epos}+{len(et)}c")
                found.append((i, token, desc, bg, fg, pos))
        sql_w.config(state="disabled")

        # Add blank padding lines so SQL area is as tall as the card area
        sql_w.config(state="normal")
        sql_w.insert("end", "\n" * max(0, 2 * len(found)), "plain")
        
        # Adjust Tkinter Text height based on total lines so it never clips internally
        num_lines = int(float(sql_w.index("end-1c")))
        sql_w.config(height=num_lines, state="disabled")

        # Create annotation cards on the right
        card_refs = {}   # idx -> tk.Frame
        for i, token, desc, bg, fg, _ in found:
            sup = _SUP[i] if i < len(_SUP) else f"{i+1}"

            card = tk.Frame(cards_outer, bg=SURFACE,
                            highlightbackground=bg, highlightthickness=2)
            card.pack(fill="x", padx=(4, 0), pady=6)

            # Card header
            card_hdr = tk.Frame(card, bg=bg)
            card_hdr.pack(fill="x")
            tk.Label(card_hdr, text=f"  {sup}  {token.upper()}",
                     bg=bg, fg=fg,
                     font=("Segoe UI", 9, "bold")).pack(
                side="left", padx=6, pady=6)

            # Card body — description text (wraplength auto-fits to card width)
            desc_lbl = tk.Label(
                card,
                text=desc,
                bg=SURFACE, fg=TEXT,
                font=("Segoe UI", 9),
                justify="left", anchor="w")
            desc_lbl.pack(anchor="w", fill="x", padx=10, pady=8)
            desc_lbl.bind(
                "<Configure>",
                lambda e, lbl=desc_lbl: lbl.config(wraplength=max(80, e.width - 8)))

            card_refs[i] = card

        # Schedule connector line drawing once layout is committed
        self.after(200, lambda: self._draw_connectors(
            sql_w, conn, found, card_refs, sql_wrap, cards_outer))

        tk.Frame(self._sum_body, bg=SURFACE, height=PAD).pack()  # bottom spacing

        # Recursively bind MouseWheel so user can scroll even if cursor is over a card or text
        def _bind_mw(widget):
            widget.bind("<MouseWheel>", lambda e: self._sum_outer.yview_scroll(int(-1*(e.delta/120)), "units"))
            for child in widget.winfo_children():
                _bind_mw(child)
        _bind_mw(self._sum_body)

        # Refresh scroll region
        self._sum_body.update_idletasks()
        self._sum_outer.configure(scrollregion=self._sum_outer.bbox("all"))
        
        # Schedule a delayed scroll region update to account for any wraplength text expansions
        self.after(250, lambda: self._sum_outer.configure(scrollregion=self._sum_outer.bbox("all")))

    def _draw_connectors(self, sql_w, conn, found, card_refs, sql_wrap, cards_outer):
        """Draw S-curve connector lines between highlighted SQL tokens and annotation cards."""
        conn.delete("all")
        if not found or not card_refs:
            return
        try:
            conn.update_idletasks()
            conn_w = conn.winfo_width()
            if conn_w < 10:
                conn_w = 100

            for i, token, desc, bg, fg, tok_idx in found:
                if i not in card_refs:
                    continue
                card = card_refs[i]

                # ── Token Y in sql_w widget coords ────────────────────────────
                try:
                    bbox = sql_w.bbox(tok_idx)
                    if not bbox:
                        continue
                    bx, by, bw, bh = bbox
                    tok_y_in_sql = by + bh // 2
                except Exception:
                    continue

                # ── Convert to connector canvas Y ─────────────────────────────
                # sql_w → sql_wrap → annot_row; conn is sibling of sql_wrap in annot_row
                try:
                    sql_w_y      = sql_w.winfo_y()        # rel to sql_wrap
                    sql_wrap_y   = sql_wrap.winfo_y()     # rel to annot_row
                    conn_y_off   = conn.winfo_y()          # rel to annot_row
                    tok_y_abs    = sql_wrap_y + sql_w_y + tok_y_in_sql
                    tok_y_conn   = tok_y_abs - conn_y_off
                except Exception:
                    continue

                # ── Card Y centre in connector canvas coords ──────────────────
                try:
                    co_y         = cards_outer.winfo_y()   # rel to annot_row
                    card_y_abs   = co_y + card.winfo_y() + card.winfo_height() // 2
                    card_y_conn  = card_y_abs - conn_y_off
                except Exception:
                    continue

                # ── Draw smooth S-curve: left→right, token→card ───────────────
                x0, y0 = 6,           tok_y_conn
                x3, y3 = conn_w - 6,  card_y_conn
                cx1    = conn_w // 3
                cx2    = 2 * conn_w // 3

                # S-curve shadow (slight offset, lighter)
                conn.create_line(
                    x0 + 1, y0 + 1, cx1 + 1, y0 + 1, cx2 + 1, y3 + 1, x3 + 1, y3 + 1,
                    smooth=True, splinesteps=32,
                    fill=_lighten(bg, 0.5), width=4,
                    capstyle="round")

                # Main colored curve
                conn.create_line(
                    x0, y0, cx1, y0, cx2, y3, x3, y3,
                    smooth=True, splinesteps=32,
                    fill=bg, width=2.5,
                    capstyle="round")

                # Dot at start (left/SQL side)
                conn.create_oval(
                    x0 - 5, y0 - 5, x0 + 5, y0 + 5,
                    fill=bg, outline=SURFACE, width=2)

                # Arrowhead at end (right/card side)
                conn.create_polygon(
                    [x3 - 9, y3 - 4, x3, y3, x3 - 9, y3 + 4],
                    fill=bg, outline="")

        except Exception:
            pass   # Never crash the UI for connector drawing

    # ──────────────────────────────────────────────────────────────────────────
    #  FILL: EXPERT ANALYSIS TAB  (step-by-step)
    # ──────────────────────────────────────────────────────────────────────────
    def _fill_expert(self, res):
        t = self.expert_text
        t.config(state="normal")
        t.delete("1.0", "end")

        t.insert("end", "\n")
        t.insert("end", "  🔬  Step-by-Step Analysis  \n", ("summary", "center"))
        t.insert("end", "\n", "plain")

        for i, step in enumerate(res.get("steps", [])):
            # Step heading
            t.insert("end", f"{step['title']}\n", "step")

            # LOGIC
            t.insert("end", "[ LOGIC ]\n", "summary")
            t.insert("end", step.get("logic", "N/A") + "\n", "plain")

            # MECHANISM
            t.insert("end", "[ MECHANISM ]\n", "summary")
            mech_start = t.index("end-1c")
            t.insert("end", step.get("mechanism", "N/A") + "\n", "mech")
            mech_end = t.index("end-1c")
            self._highlight_expert_terms(mech_start, mech_end)

            # PLANNER RATIONALE
            if step.get("rationale"):
                t.insert("end", "[ PLANNER RATIONALE ]\n", "summary")
                rat_start = t.index("end-1c")
                t.insert("end", step["rationale"] + "\n", "rat")
                rat_end = t.index("end-1c")
                self._highlight_expert_terms(rat_start, rat_end)

            # METRICS
            t.insert("end", "[ METRICS ]\n", "summary")
            t.insert("end", step.get("metrics", "N/A") + "\n", "metrics")

            # MATHEMATICAL DERIVATION (toggleable)
            if step.get("math"):
                is_expanded = i in self.expanded_steps
                lbl = "[ Hide Cost Explanation ▴ ]" if is_expanded else "[ See Cost Explanation ▾ ]"
                tag = f"math_toggle_{i}"
                t.insert("end", f"{lbl}\n", ("math_toggle", tag))
                if is_expanded:
                    t.insert("end", step["math"] + "\n", "math_block")

            t.insert("end", "─" * 48 + "\n", "plain")

        self._bind_expert_toggles(res)

        # ── Recommended Fixes ───────────────────────────────────────────────────
        recs = res.get("recommendations", [])
        t.config(state="normal")
        t.insert("end", "\n")
        t.insert("end", "  🛠  Recommended Fixes  \n", ("summary", "center"))
        t.insert("end", "\n", "plain")
        if recs:
            for r in recs:
                t.insert("end", f"  ▸  {r}\n", "summary_item")
                if r.startswith("🛠 Fix"):
                    t.insert("end", "\n", "plain")
        else:
            t.insert("end", "  ✓  No fixes recommended — query is already well-optimised.\n",
                     "plain")
        t.insert("end", "\n", "plain")

        t.config(state="disabled")

    def _highlight_expert_terms(self, start_idx, end_idx):
        txt = self.expert_text
        patterns = [
            r"\m[a-z]_[a-z0-9_]+\M",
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

    def _bind_expert_toggles(self, res):
        t = self.expert_text
        for i, _ in enumerate(res.get("steps", [])):
            tag = f"math_toggle_{i}"
            t.tag_bind(tag, "<Button-1>", lambda e, idx=i: self._on_math_toggle_click(e, idx))
            t.tag_bind(tag, "<Enter>",  lambda e, tg=tag: t.tag_config(tg, foreground="#1e40af"))
            t.tag_bind(tag, "<Leave>",  lambda e, tg=tag: t.tag_config(tg, foreground=ACCENT))

    # ──────────────────────────────────────────────────────────────────────────
    #  TREE
    # ──────────────────────────────────────────────────────────────────────────
    def _get_detailed_node_title(self, node):
        ntype = node.get("Node Type", "?")
        nid = node.get("_ui_node_id")
        if nid and nid in getattr(self, 'node_details_map', {}):
            title_line = self.node_details_map[nid].split("\n")[0]
            # "--- STEP 1: Seq Scan on 'customer' ---" -> "Seq Scan on 'customer'"
            m = re.search(r'STEP \d+:\s+(.*)\s+---', title_line)
            if m:
                return m.group(1).strip()
        return ntype

    def _fill_tree(self, parent, node):
        ntype_label = self._get_detailed_node_title(node)
        item = self.qep_tree.insert(parent, "end",
                   text=f"  {ntype_label}",
                   values=(f"  {node.get('Total Cost', 0):.2f}",
                           f"  {node.get('Plan Rows', 0):,}"),
                   open=True)
        self.tree_item_to_node[item] = node.get("_ui_node_id")
        for c in node.get("Plans", []):
            self._fill_tree(item, c)

    # ──────────────────────────────────────────────────────────────────────────
    #  GRAPH LAYOUT
    # ──────────────────────────────────────────────────────────────────────────
    def _subtree_profile(self, node):
        plans = node.get("Plans", [])
        if not plans:
            return [0], [0]
        if len(plans) == 1:
            c_left, c_right = self._subtree_profile(plans[0])
            return [0] + c_left, [0] + c_right
        left_node, right_node = plans[0], plans[1]
        ll, lr = self._subtree_profile(left_node)
        rl, rr = self._subtree_profile(right_node)
        sep = self._required_separation(left_node, right_node)
        left_x = -sep / 2
        right_x =  sep / 2
        out_left  = [0]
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
        default_spacing = 240
        node_half_width = 100
        visual_gap = 30
        ll, lr = self._subtree_profile(left_node)
        rl, rr = self._subtree_profile(right_node)
        overlap_depth = min(len(lr), len(rl))
        needed = default_spacing
        for d in range(overlap_depth):
            sep_here = lr[d] - rl[d] + (2 * node_half_width) + visual_gap
            needed = max(needed, sep_here)
        return needed

    def _fill_graph(self, node, x, y, dx):
        nid   = node.get("_ui_node_id", "")
        ntype = node.get("Node Type", "Op")
        if   "Scan" in ntype:                           fill, bd = C_SCAN
        elif "Join" in ntype or ntype == "Nested Loop": fill, bd = C_JOIN
        else:                                           fill, bd = C_OTHER

        W, H = 100, 34
        self.canvas.create_rectangle(
            x - W + 3, y - H + 4, x + W + 3, y + H + 4,
            fill="#c8cce0", outline="", tags=(nid,))
        self.canvas.create_rectangle(
            x - W, y - H, x + W, y + H,
            fill=fill, outline=bd, width=2, tags=(nid, "node"))
        short = ntype if len(ntype) <= 14 else ntype[:13] + "…"
        self.canvas.create_text(
            x, y - 10, text=short,
            font=("Segoe UI", 9, "bold"), fill=TEXT, tags=(nid, "node"))
        self.canvas.create_text(
            x, y + 10, text=f"cost {node.get('Total Cost', 0):.1f}",
            font=("Segoe UI", 7), fill=SUBTEXT, tags=(nid, "node"))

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
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True)
                self._fill_graph(ch, cx, cy, dx)
            elif len(plans) == 2:
                left_node, right_node = plans[0], plans[1]
                sep = self._required_separation(left_node, right_node)
                left_x  = x - sep / 2
                right_x = x + sep / 2
                self.canvas.create_line(
                    x, y + H, left_x, cy - H,
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True)
                self.canvas.create_line(
                    x, y + H, right_x, cy - H,
                    arrow="last", fill="#aab0cc", width=1.5, smooth=True)
                self._fill_graph(left_node,  left_x,  cy, dx)
                self._fill_graph(right_node, right_x, cy, dx)

    def _show_tip(self, event, node):
        self.tooltip_lbl.config(
            text=f"{node.get('Node Type')}  ·  cost {node.get('Total Cost', 0):.2f}"
                 f"  ·  rows {node.get('Plan Rows'):,}"
                 f"\nRelation: {node.get('Relation Name', '—')}")
        self.tooltip_lbl.place(x=event.x + 14, y=event.y + 14)

    # ──────────────────────────────────────────────────────────────────────────
    #  DATA TABLE
    # ──────────────────────────────────────────────────────────────────────────
    def _fill_data(self, data):
        cols, rows = data
        self.data_tree["columns"] = cols
        self.data_tree["show"]    = "headings"
        for c in cols:
            self.data_tree.heading(c, text=c.upper())
            self.data_tree.column(c, width=130, minwidth=80, stretch=False, anchor="w")
        for i, r in enumerate(rows[:20]):
            self.data_tree.insert("", "end", values=r,
                                  tags=("alt",) if i % 2 else ())
        self.data_tree.tag_configure("alt", background=SURFACE2)

    # ──────────────────────────────────────────────────────────────────────────
    #  PERFORMANCE PANE
    # ──────────────────────────────────────────────────────────────────────────
    def _fill_perf(self, stats, qep_json):
        try:
            s  = stats[0] if stats and isinstance(stats, list) else (stats if stats else {})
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

    # ──────────────────────────────────────────────────────────────────────────
    #  NODE SELECTION
    # ──────────────────────────────────────────────────────────────────────────
    def _select_node(self, node_id):
        d = self.node_details_map.get(node_id,
            "No mathematical derivation for this intermediate operator.")
        for w in (self.tree_det, self.graph_det):
            w.config(state="normal")
            w.delete("1.0", "end")

            lines = d.split("\n")
            step_title = lines[0] if lines else "Step"
            logic = mechanism = rationale = metrics = math = ""
            section = None
            for line in lines[1:]:
                s = line.strip()
                if s == "[ LOGIC ]":          section = "logic";     continue
                if s == "[ MECHANISM ]":      section = "mechanism"; continue
                if s == "[ PLANNER RATIONALE ]": section = "rationale"; continue
                if s == "[ METRICS ]":        section = "metrics";   continue
                if s == "[ MATHEMATICAL DERIVATION ]": section = "math"; continue
                if   section == "logic":     logic     += line + "\n"
                elif section == "mechanism": mechanism += line + "\n"
                elif section == "rationale": rationale += line + "\n"
                elif section == "metrics":   metrics   += line + "\n"
                elif section == "math":      math      += line + "\n"

            w.insert("end", step_title + "\n", "step")
            w.insert("end", "[ LOGIC ]\n",    "summary")
            w.insert("end", logic.strip() + "\n", "plain")
            w.insert("end", "[ MECHANISM ]\n", "summary")
            w.insert("end", mechanism.strip() + "\n", "mech")
            if rationale.strip():
                w.insert("end", "[ PLANNER RATIONALE ]\n", "summary")
                w.insert("end", rationale.strip() + "\n",  "rat")
            if metrics.strip():
                w.insert("end", "[ METRICS ]\n", "summary")
                w.insert("end", metrics.strip() + "\n",  "metrics")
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
            if nid:
                self._select_node(nid)

    def _sync_det(self, msg):
        for w in (self.tree_det, self.graph_det):
            w.config(state="normal")
            w.delete("1.0", "end")
            w.insert("end", msg)
            w.config(state="disabled")

    # ──────────────────────────────────────────────────────────────────────────
    #  ZOOM
    # ──────────────────────────────────────────────────────────────────────────
    def on_zoom(self, val):
        if not hasattr(self, "canvas"):
            return
        s = float(val) / self.zoom_scale
        self.canvas.scale("all", 0, 0, s, s)
        self.zoom_scale = float(val)
        self.canvas.config(scrollregion=self.canvas.bbox("all"))

    # ──────────────────────────────────────────────────────────────────────────
    #  CLEAR
    # ──────────────────────────────────────────────────────────────────────────
    def _clear_all(self):
        # Destroy callout badge widgets
        for w in self._callout_bwidgets:
            try:
                w.destroy()
            except Exception:
                pass
        self._callout_bwidgets.clear()

        # Reset summary body to hint label
        for child in self._sum_body.winfo_children():
            child.destroy()
        self._sum_hint = tk.Label(
            self._sum_body,
            text="Run a query to see the annotated summary.",
            bg=SURFACE, fg=SUBTEXT, font=("Segoe UI", 11))
        self._sum_hint.pack(pady=60)
        self._sum_outer.configure(scrollregion=self._sum_outer.bbox("all"))

        self.expert_text.config(state="normal")
        self.expert_text.delete("1.0", "end")
        self.expert_text.config(state="disabled")

        self.qep_tree.delete(*self.qep_tree.get_children())
        self.data_tree.delete(*self.data_tree.get_children())
        self.canvas.delete("all")
        self.node_details_map  = {}
        self.tree_item_to_node = {}
        self.zoom_slider.set(0.5)
        self.zoom_scale = 1.0
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        for lbl in self._perf_labels.values():
            lbl.config(text="—")
        self._sync_det("Ready — run a query to begin analysis.")

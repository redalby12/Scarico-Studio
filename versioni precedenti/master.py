"""
2T Exhaust Designer & 2D Pattern Studio Pro
-------------------------------------------
Scheda 1: calcolo dell'espansione per motori 2 tempi
Scheda 2: sviluppo sagome lamiera, export DXF / PDF 1:1

Il motore di calcolo (compute_exhaust) non dipende dalla GUI:
    python master.py --calc        stampa il report del caso di esempio

Dipendenze opzionali:  pip install ezdxf reportlab
"""
import argparse
import csv
import json
import math
import os
import sys
import tempfile
from copy import deepcopy

from exhaust_model import (
    DATA_VERSION, DEFAULTS, GROUPS, PARAM_SPECS, SECTION_LABELS, SECTION_SHORT,
    DEFAULT_TARGET_LEN, InputError, compute_exhaust, format_report, upgrade_params,
    piston_x, frustum_volume, _plug_index,
)

try:
    import tkinter as tk
    from tkinter import font as tkfont
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # permette di usare il solo motore di calcolo senza tkinter
    tk = filedialog = messagebox = ttk = tkfont = None

try:
    import ezdxf
    from ezdxf.enums import TextEntityAlignment
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False

try:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas as pdf_canvas
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


def temp_color(frac):
    stops = [(0.0, (44, 123, 182)), (0.5, (255, 230, 120)), (1.0, (215, 25, 28))]
    frac = max(0.0, min(1.0, frac))
    for (f0, c0), (f1, c1) in zip(stops, stops[1:]):
        if frac <= f1:
            k = (frac - f0) / (f1 - f0)
            return "#%02x%02x%02x" % tuple(int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
    return "#%02x%02x%02x" % stops[-1][1]


# =====================================================================
#  GUI - ELEMENTI COMUNI
# =====================================================================
ACCENT = "#1565C0"
LEVEL_COLOR = {"ok": "#2E7D32", "info": "#1565C0", "warn": "#EF6C00", "err": "#C62828"}


def bind_wheel_scroll(container, canvas):
    """Rotellina del mouse sul canvas scorrevole quando il puntatore e' dentro 'container'."""

    def _wheel(event):
        try:
            w = container.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        while w is not None and w is not container:
            w = w.master
        if w is None:
            return
        num = getattr(event, "num", 0)
        if num == 4:
            step = -1
        elif num == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1
        canvas.yview_scroll(step, "units")

    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        container.bind_all(seq, _wheel, add="+")


class ToolTip:
    """Suggerimento che compare passando il mouse su un'etichetta o un campo."""

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self._id = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._id = self.widget.after(450, self._show)

    def _cancel(self):
        if self._id is not None:
            self.widget.after_cancel(self._id)
            self._id = None

    def _show(self):
        if self.tip is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 16
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, justify="left", background="#FFFDE7", relief="solid", borderwidth=1,
                 font=("Segoe UI", 9), wraplength=340, padx=6, pady=4).pack()

    def _hide(self, _event=None):
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


# =====================================================================
#  TAB 1 - CALCOLATORE
# =====================================================================
class ExhaustCalculatorApp:
    KPI = [
        ("tuned", "Lunghezza accordata (luce \u2192 riflessione controcono)"),
        ("build", "Lunghezza costruttiva (flangia \u2192 riflessione controcono)"),
        ("belly", "\u00d8 pancia"),
        ("stinger", "\u00d8 spillo"),
        ("diff", "Angolo medio diffusore (per lato)"),
        ("egt", "EGT flangia \u2192 spillo"),
        ("band", "Banda di accordo dell'onda"),
        ("vol", "Volume espansione"),
    ]

    def __init__(self, parent, app2_ref=None):
        self.parent = parent
        self.app2_ref = app2_ref
        self.calculated_data = None
        self.vars = {}
        self._after_id = None
        self.var_auto = tk.BooleanVar(value=True)
        self.var_true_scale = tk.BooleanVar(value=True)
        self._lbl_font = tkfont.Font(family="Segoe UI", size=8)
        self._build_ui()
        self.calculate_exhaust(silent=True)

    # ---------------- layout ----------------
    def _build_ui(self):
        left = ttk.Frame(self.parent)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(6, 3), pady=6)
        right = ttk.Frame(self.parent)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(3, 6), pady=6)
        self._build_inputs(left)
        self._build_results(right)

    def _build_inputs(self, left):
        bar = ttk.Frame(left)
        bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        ttk.Button(bar, text="CALCOLA MISURE ESPANSIONE", style="Primary.TButton",
                   command=self.calculate_exhaust).pack(fill=tk.X, padx=8, pady=(0, 4))
        row2 = ttk.Frame(bar)
        row2.pack(fill=tk.X, padx=8)
        ttk.Button(row2, text="Ripristina esempio 77 cc", command=self.reset_defaults).pack(side=tk.LEFT)
        ttk.Button(row2, text="Carica progetto (.json)", command=self.load_project_file).pack(side=tk.LEFT, padx=6)
        ttk.Checkbutton(row2, text="Ricalcolo automatico", variable=self.var_auto).pack(side=tk.RIGHT)

        outer = ttk.Frame(left)
        outer.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        bg = ttk.Style().lookup("TFrame", "background") or "#dcdad5"
        canvas = tk.Canvas(outer, width=620, highlightthickness=0, bd=0, bg=bg)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        bind_wheel_scroll(outer, canvas)

        for gkey, gtitle in GROUPS:
            frame = ttk.LabelFrame(inner, text=f" {gtitle} ", style="Section.TLabelframe")
            frame.pack(fill=tk.X, padx=8, pady=5)
            grid = ttk.Frame(frame)
            grid.pack(fill=tk.X, padx=4, pady=2)
            row, slot = 0, 0
            for p in [q for q in PARAM_SPECS if q.group == gkey]:
                var = tk.StringVar(value=p.default)
                self.vars[p.key] = var
                var.trace_add("write", self._schedule_calc)

                wide = p.kind == "combo" and max(len(c) for c in p.choices) > 18
                if wide and slot == 1:
                    row += 1
                    slot = 0
                col = slot * 2
                lbl = ttk.Label(grid, text=p.label + ":")
                lbl.grid(row=row, column=col, sticky="w", padx=5, pady=4)
                if p.kind == "entry":
                    widget = ttk.Entry(grid, textvariable=var, width=12, justify="right")
                    widget.bind("<Return>", lambda e: self.calculate_exhaust())
                else:
                    widget = ttk.Combobox(grid, textvariable=var, values=p.choices, state="readonly",
                                          width=34 if wide else 16)
                widget.grid(row=row, column=col + 1, sticky="w", padx=5, pady=4, columnspan=3 if wide else 1)
                ToolTip(lbl, p.tip)
                ToolTip(widget, p.tip)

                if wide:
                    row += 1
                    slot = 0
                else:
                    slot += 1
                    if slot == 2:
                        slot = 0
                        row += 1

    def _build_results(self, right):
        bar = ttk.Frame(right)
        bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        self.btn_export = ttk.Button(bar, text="ESPORTA PROGETTO (.JSON) PER STUDIO SAGOME 2D", style="Success.TButton",
                                     state=tk.DISABLED, command=self.export_json)
        self.btn_export.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        ttk.Button(bar, text="Salva report (.txt)", command=self.export_report).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Tabella sezioni (.csv)", command=self.export_csv).pack(side=tk.LEFT, padx=(0, 4))

        cards = ttk.Frame(right)
        cards.pack(side=tk.TOP, fill=tk.X, padx=2, pady=(2, 4))
        self.kpi = {}
        self.kpi_caption = {}
        for i, (key, caption) in enumerate(self.KPI):
            card = tk.Frame(cards, bg="white", highlightbackground="#CFD8DC", highlightthickness=1)
            card.grid(row=i // 4, column=i % 4, sticky="nsew", padx=3, pady=3)
            cards.columnconfigure(i % 4, weight=1, uniform="kpi")
            val = tk.Label(card, text="\u2013", font=("Segoe UI", 14, "bold"), bg="white", fg=ACCENT)
            val.pack(padx=8, pady=(5, 0))
            cap = tk.Label(card, text=caption, font=("Segoe UI", 8), bg="white", fg="#546E7A", wraplength=190)
            cap.pack(padx=8, pady=(0, 5))
            card.bind("<Configure>", lambda e, lb=cap: lb.configure(wraplength=max(80, e.width - 16)))
            self.kpi[key] = val
            self.kpi_caption[key] = cap

        self.frame_chk = frame_chk = ttk.LabelFrame(right, text=" Verifiche & suggerimenti ",
                                                    style="Section.TLabelframe")
        frame_chk.pack(side=tk.TOP, fill=tk.X, padx=2, pady=4)
        self.txt_checks = tk.Text(frame_chk, height=9, wrap="word", font=("Segoe UI", 9), bd=0, bg="#FAFAFA",
                                  padx=8, pady=6, state=tk.DISABLED)
        sb = ttk.Scrollbar(frame_chk, orient="vertical", command=self.txt_checks.yview)
        self.txt_checks.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt_checks.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0), pady=4)
        for lvl, col in LEVEL_COLOR.items():
            self.txt_checks.tag_configure(lvl, foreground=col)

        nb = ttk.Notebook(right)
        nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=2, pady=4)
        tab_prof = ttk.Frame(nb)
        tab_fase = ttk.Frame(nb)
        tab_tab = ttk.Frame(nb)
        tab_rep = ttk.Frame(nb)
        nb.add(tab_prof, text=" Profilo e temperatura ")
        nb.add(tab_fase, text=" Diagramma di fase ")
        nb.add(tab_tab, text=" Tabella sezioni ")
        nb.add(tab_rep, text=" Report ")

        tb = ttk.Frame(tab_prof)
        tb.pack(fill=tk.X)
        ttk.Checkbutton(tb, text="Proporzioni reali (altezze non esagerate)", variable=self.var_true_scale,
                        command=self._draw_profile).pack(side=tk.LEFT, padx=6, pady=2)
        self.cv_profile = tk.Canvas(tab_prof, bg="#FFFFFF", highlightthickness=1, highlightbackground="#CFD8DC")
        self.cv_profile.pack(fill=tk.BOTH, expand=True, padx=4, pady=(2, 4))
        self.cv_timing = tk.Canvas(tab_fase, bg="#FFFFFF", highlightthickness=1, highlightbackground="#CFD8DC")
        self.cv_timing.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.cv_profile.bind("<Configure>", lambda e: self._draw_profile())
        self.cv_timing.bind("<Configure>", lambda e: self._draw_timing())

        cols = [("sec", "Sezione", 140, "w"), ("d1", "\u00d8 inizio (mm)", 90, "e"), ("d2", "\u00d8 fine (mm)", 85, "e"),
                ("len", "Lunghezza (mm)", 100, "e"), ("ang", "Angolo/lato (\u00b0)", 85, "e"),
                ("pos", "Da flangia (mm)", 100, "e"), ("tin", "T ingr. (\u00b0C)", 85, "e"),
                ("tout", "T usc. (\u00b0C)", 80, "e"), ("a", "Vel. suono (m/s)", 105, "e")]
        self.tree = ttk.Treeview(tab_tab, columns=[c[0] for c in cols], show="headings", height=12)
        for key, title, width, anchor in cols:
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, stretch=True)
        self.tree.tag_configure("odd", background="#F4F7FB")
        self.tree.tag_configure("total", font=("Segoe UI", 9, "bold"))
        horizontal = ttk.Scrollbar(tab_tab, orient='horizontal', command=self.tree.xview)
        self.tree.configure(xscrollcommand=horizontal.set)
        horizontal.pack(side=tk.BOTTOM, fill=tk.X, padx=6, pady=(0, 6))
        self.tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.txt_summary = tk.Text(tab_rep, font=("Consolas", 10), bg="#1E1E1E", fg="#00FFCC", insertbackground="white",
                                   bd=0, padx=10, pady=10)
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

    # ---------------- logica ----------------
    def _schedule_calc(self, *_args):
        if getattr(self, '_setting_parameters', False) or not self.var_auto.get():
            return
        if self._after_id is not None:
            self.parent.after_cancel(self._after_id)
        self._after_id = self.parent.after(400, self._auto_calc)

    def _auto_calc(self):
        self._after_id = None
        self.calculate_exhaust(silent=True)

    def _apply_params(self, params, fill_defaults=False, version=DATA_VERSION):
        params = upgrade_params(params, version)
        self._setting_parameters = True
        try:
            for key, var in self.vars.items():
                if key in params:
                    value = params[key]
                    var.set("" if value is None else (str(value).removesuffix('.0') if isinstance(value, float) else str(value)))
                elif fill_defaults:
                    var.set(DEFAULTS[key])
        finally:
            self._setting_parameters = False

    def reset_defaults(self):
        self._apply_params(DEFAULTS)
        self.calculate_exhaust(new_project=True)

    def set_parameters_from_data(self, data):
        self._apply_params(data["parameters"], fill_defaults=True)
        if self._after_id is not None:
            self.parent.after_cancel(self._after_id)
            self._after_id = None
        self.calculated_data = data
        self.btn_export.config(state=tk.NORMAL)
        self._refresh_outputs()

    def load_project_file(self):
        filepath = filedialog.askopenfilename(filetypes=[("Progetto JSON", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if self.app2_ref:
                self.app2_ref.load_project_from_data(data)
            else:
                self.set_parameters_from_data(recalculate_project(data))
        except (InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            messagebox.showerror("Errore caricamento", f"Il progetto precedente e' rimasto invariato: {error}")

    def calculate_exhaust(self, sync_to_app2=True, silent=False, new_project=False):
        if self._after_id is not None:
            self.parent.after_cancel(self._after_id)
            self._after_id = None
        params = {key: var.get() for key, var in self.vars.items()}
        try:
            data = compute_exhaust(params)
        except InputError as e:
            self._calc_error(str(e), silent)
            return
        except Exception as e:  # errore imprevisto: non deve mai bloccare l'interfaccia
            self._calc_error(f"Errore imprevisto nel calcolo: {e}", silent)
            return

        self.calculated_data = data
        self.btn_export.config(state=tk.NORMAL)
        self._refresh_outputs()

        if sync_to_app2 and self.app2_ref:
            self.app2_ref.load_project_from_data(data, sync_app1=False, keep_inputs=not new_project,
                                                 source="dalla scheda 1")

    def _calc_error(self, message, silent):
        self.calculated_data = None
        self.btn_export.config(state=tk.DISABLED)
        for label in self.kpi.values():
            label.config(text="--")
        for label in self.kpi_caption.values():
            label.config(text="Calcolo non valido")
        self.cv_profile.delete("all")
        self.cv_timing.delete("all")
        self.tree.delete(*self.tree.get_children())
        self.txt_summary.delete("1.0", tk.END)
        self._set_checks([("err", message)])
        if self.app2_ref:
            self.app2_ref.save_current_user_inputs()
            self.app2_ref.sections_raw = []
            self.app2_ref._invalidate_patterns("Calcolo motore non valido: " + message, clear_geometry=True)
        if not silent:
            messagebox.showerror("Errore di calcolo", f"Controlla i parametri inseriti: {message}")

    # ---------------- risultati ----------------
    def _refresh_outputs(self):
        d = self.calculated_data
        x = d["derived"]
        self.kpi["tuned"].config(text=f"{x['l_tuned']:.0f} mm")
        self.kpi["build"].config(text=f"{x['l_build']:.0f} mm")
        self.kpi["belly"].config(text=f"\u00d8 {x['belly_d']:.1f}")
        self.kpi_caption["belly"].config(text=f"\u00d8 pancia (rapporto aree {x['belly_area_ratio']:.1f})")
        self.kpi["stinger"].config(text=f"\u00d8 {x['stinger_d']:.1f}")
        self.kpi_caption["stinger"].config(
            text=f"\u00d8 spillo ({x['pipe_dp']:.3f} bar, Mach getto {x['stinger_jet_mach']:.2f})"
            + ("  \u26a0 limitato" if x["stinger_clamped"] else ""))
        self.kpi_caption["tuned"].config(
            text=f"Lunghezza accordata (pistone \u2192 riflessione controcono) \u00b7 centro controcono "
                 f"{x['l_mid']:.0f} mm \u00b7 Jennings {x['l_jennings']:.0f} mm al centro ({x['jennings_pct']:+.1f}%)")
        self.kpi_caption["build"].config(
            text=f"Lunghezza costruttiva (flangia \u2192 riflessione) \u00b7 totale fino a fine spillo "
                 f"{x['total_len']:.0f} mm")
        self.kpi["diff"].config(text=f"{x['diff_angle']:.1f}\u00b0/lato")
        self.kpi_caption["diff"].config(
            text=f"Angolo diffusore (risultato) \u00b7 collettore {x['header_len']:.0f} mm \u00b7 pancia "
                 f"{x['belly_len']:.0f} mm ({x['belly_len'] / x['belly_d']:.2f}\u00d7\u00d8)")
        self.kpi["egt"].config(text=f"{x['egt']:.0f} \u2192 {x['egt_stinger']:.0f} \u00b0C")
        cal = " \u00b7 raffr. tarato" if x["heat_calibrated"] else ""
        self.kpi_caption["egt"].config(
            text=("EGT flangia (stimata) \u2192 spillo" if x["egt_estimated"] else "EGT flangia (misurata) \u2192 spillo")
            + cal)
        b = x["band"]
        self.kpi["band"].config(text=f"{b['rpm_lo'] / 1000:.1f}\u2013{b['rpm_hi'] / 1000:.1f}k")
        self.kpi_caption["band"].config(
            text=f"Banda di accordo, picco {b['rpm_peak']:.0f} RPM \u00b7 onda {x['a_mean']:.0f} m/s fisica = "
                 f"{x['a_jennings_eq']:.0f} m/s come Jennings")
        self.kpi["vol"].config(text=f"{x['volume_l']:.2f} L")
        self.kpi_caption["vol"].config(text=f"Volume senza spillo ({x['volume_ratio']:.0f}\u00d7 cilindrata) "
                                            f"\u00b7 con spillo {x['volume_total_l']:.2f} L")

        self._set_checks(d["warnings"])
        self._fill_table(d)
        self.txt_summary.delete("1.0", tk.END)
        self.txt_summary.insert(tk.END, format_report(d))
        self._draw_profile()
        self._draw_timing()

    def _set_checks(self, items):
        self.txt_checks.config(state=tk.NORMAL)
        self.txt_checks.delete("1.0", tk.END)
        order = {"err": 0, "warn": 1, "ok": 2, "info": 3}
        count = {lvl: sum(1 for it in items if it[0] == lvl) for lvl in order}
        head = [f"{count['err']} errori" if count["err"] else "", f"{count['warn']} avvisi",
                f"{count['ok']} OK", f"{count['info']} note"]
        self.frame_chk.config(text=" Verifiche & suggerimenti \u2013 " + " \u00b7 ".join(s for s in head if s) + " ")
        for lvl, text in sorted(items, key=lambda it: order.get(it[0], 9)):
            self.txt_checks.insert(tk.END, "\u25cf ", lvl)
            self.txt_checks.insert(tk.END, text + "\n")
        self.txt_checks.config(state=tk.DISABLED)

    def _fill_table(self, d):
        self.tree.delete(*self.tree.get_children())
        pos = 0.0
        for i, s in enumerate(d["sections"]):
            self.tree.insert("", tk.END, tags=("odd",) if i % 2 else (), values=(
                SECTION_LABELS.get(s["name"], s["name"]), f"{s['d1']:.2f}", f"{s['d2']:.2f}", f"{s['len']:.2f}",
                f"{s['angle']:.2f}", f"{pos:.1f}",
                *('—' if s[key] is None else f'{s[key]:.0f}'
                  for key in ('temp_in_c', 'temp_out_c', 'sound_speed'))))
            pos += s["len"]
        self.tree.insert("", tk.END, tags=("total",), values=("TOTALE", "", "", f"{pos:.2f}", "", "", "", "", ""))

    # ---------------- grafici ----------------
    def _draw_profile(self):
        c = self.cv_profile
        c.delete("all")
        w = max(c.winfo_width(), 420)
        h = max(c.winfo_height(), 220)
        d = self.calculated_data
        if not d:
            c.create_text(w / 2, h / 2, text="Premi CALCOLA per vedere il profilo", fill="#78909C",
                          font=("Segoe UI", 11))
            return

        prof, secs, x_ = d["profile"], d["sections"], d["derived"]
        duct = x_["leg_piston"]
        total = prof[-1][0]
        max_d = max(p[1] for p in prof)
        pl, pr, pt, pb = 30, 70, 50, 70
        sx = (w - pl - pr) / total
        avail_h = max(h - pt - pb, 60)
        sy = sx if self.var_true_scale.get() else min(avail_h / max_d, sx * 3.0)
        sy = min(sy, avail_h / max_d)
        cy = pt + avail_h / 2.0
        temps = [p[2] for p in prof if p[2] is not None]
        t_min, t_max = (min(temps), max(temps)) if temps else (0.0, 0.0)
        span = max(1.0, t_max - t_min)

        def X(pos):
            return pl + pos * sx

        title = ('temperature interpolate/ipotizzate da sonde, non profilo misurato' if temps
                 else 'temperatura non misurata; quote nominali ipotizzate')
        c.create_text(pl, 10, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Profilo dal riferimento pistone – " + title)

        for (x0, d0, t0), (x1, d1, _) in zip(prof, prof[1:]):
            col = '#B0BEC5' if t0 is None else temp_color((t0 - t_min) / span)
            c.create_polygon(X(x0), cy - d0 / 2 * sy, X(x1), cy - d1 / 2 * sy,
                             X(x1), cy + d1 / 2 * sy, X(x0), cy + d0 / 2 * sy, fill=col, outline=col)
        top = [v for pos, dd, _ in prof for v in (X(pos), cy - dd / 2 * sy)]
        bot = [v for pos, dd, _ in prof for v in (X(pos), cy + dd / 2 * sy)]
        c.create_line(*top, fill="#263238", width=1.3)
        c.create_line(*bot, fill="#263238", width=1.3)
        c.create_line(X(0), cy, X(total), cy, fill="#607D8B", dash=(6, 4))

        r_fl = secs[0]["d1"] / 2.0 * sy
        duct_pts = [(pos, dd) for pos, dd, _ in prof if pos <= duct + 1e-6]
        if duct > 0 and len(duct_pts) > 1:
            poly = [v for pos, dd in duct_pts for v in (X(pos), cy - dd / 2 * sy)]
            poly += [v for pos, dd in reversed(duct_pts) for v in (X(pos), cy + dd / 2 * sy)]
            c.create_polygon(*poly, fill="#37474F", stipple="gray25", outline="#37474F")
        c.create_line(X(duct), cy - r_fl - 6, X(duct), cy + r_fl + 6, fill="#37474F", width=2)
        c.create_text(X(duct), cy + r_fl + 8, text="flangia", anchor="n", font=("Segoe UI", 7), fill="#37474F")

        pos = duct
        y_lab = cy + max_d / 2.0 * sy + 6
        yd_base = cy + max_d / 2.0 * sy + 30
        if duct > 0:
            yd = yd_base + 16
            c.create_line(X(0), yd, X(duct), yd, fill="#78909C")
            for xx in (X(0), X(duct)):
                c.create_line(xx, yd - 3, xx, yd + 3, fill="#78909C")
            c.create_text(X(duct / 2), yd - 7, text=f"{duct:.0f}", font=("Segoe UI", 7), fill="#455A64")
            c.create_text(X(0), yd + 6, text="condotto nel cilindro", anchor="nw", font=("Segoe UI", 7),
                          fill="#78909C")
        leaders, labels = [], []
        for i, s in enumerate(secs):
            x1, x2 = X(pos), X(pos + s["len"])
            r1, r2 = s["d1"] / 2.0 * sy, s["d2"] / 2.0 * sy
            c.create_line(x2, cy - r2, x2, cy + r2, fill="#455A64")
            xm = (x1 + x2) / 2.0
            yl = y_lab + (i % 2) * 11
            leaders.append((xm, cy + (r1 + r2) / 2.0 + 1, yl - 1))
            labels.append((xm, yl, SECTION_SHORT.get(s["name"], s["name"])))

            yd = yd_base + (i % 2) * 16
            c.create_line(x1, yd, x2, yd, fill="#78909C")
            c.create_line(x1, yd - 3, x1, yd + 3, fill="#78909C")
            c.create_line(x2, yd - 3, x2, yd + 3, fill="#78909C")
            txt = f"{s['len']:.0f}"
            if x2 - x1 >= self._lbl_font.measure(txt) + 4:
                c.create_text(xm, yd - 7, text=txt, font=("Segoe UI", 7), fill="#455A64")
            else:
                # sezione piu' stretta del proprio testo: quota esterna accanto al tick di fine
                c.create_text(x2 + 4, yd - 6, text=txt, font=("Segoe UI", 7), fill="#455A64", anchor="w")

            if s["name"] == "Header":
                c.create_text(x1, cy - r1 - 5, text=f"Ø{s['d1']:.1f}", anchor="s", font=("Segoe UI", 8, "bold"),
                              fill=ACCENT)
            elif s["name"] in ("Belly", "Stinger"):
                c.create_text((x1 + x2) / 2, cy - r1 - 5, text=f"Ø{s['d1']:.1f}", anchor="s",
                              font=("Segoe UI", 8, "bold"), fill=ACCENT)
            pos += s["len"]
        for xm, y0, y1 in leaders:
            c.create_line(xm, y0, xm, y1, fill="#B0BEC5", width=1)
        for xm, yl, lbl in labels:
            c.create_text(xm, yl, text=lbl, font=("Segoe UI", 8), anchor="n", fill="#263238")

        marks = x_["x_marks"]
        y_mark = cy + max_d / 2.0 * sy + 2
        x_t = X(x_["l_tuned"])
        c.create_line(x_t, pt - 30, x_t, y_mark, fill="#D81B60", dash=(5, 3), width=1.5)
        c.create_text(x_t + 3, pt - 20, text=f"Lt = {x_['l_tuned']:.0f} mm (riflessione)",
                      anchor="sw", font=("Segoe UI", 9, "bold"), fill="#D81B60")
        x_m = X(marks["mid"])
        c.create_line(x_m, pt - 14, x_m, y_mark, fill="#6A1B9A", dash=(2, 3), width=1.2)
        c.create_text(x_m - 3, pt - 4, text=f"centro controcono {marks['mid']:.0f} mm", anchor="se",
                      font=("Segoe UI", 8), fill="#6A1B9A")
        if marks.get("probe2") is not None:
            x_p = X(marks["probe2"])
            c.create_line(x_p, cy - max_d / 2.0 * sy - 2, x_p, cy - max_d / 2.0 * sy - 14, fill="#2E7D32", width=2,
                          arrow=tk.FIRST)
            c.create_text(x_p, cy - max_d / 2.0 * sy - 16, text="2\u00aa sonda", anchor="s", font=("Segoe UI", 7),
                          fill="#2E7D32")
        if not self.var_true_scale.get():
            c.create_text(w - pr, h - 8, anchor="se", text="altezze esagerate", font=("Segoe UI", 8, "italic"),
                          fill="#EF6C00")

        if temps:
            lx, ly0, ly1 = w - pr + 34, pt + 5, h - pb - 5
            steps = 40
            for i in range(steps):
                ya = ly0 + (ly1 - ly0) * i / steps
                yb = ly0 + (ly1 - ly0) * (i + 1) / steps
                c.create_rectangle(lx, ya, lx + 14, yb, fill=temp_color(1 - i / steps), outline="")
            c.create_text(lx + 7, ly0 - 10, text=f"{t_max:.0f}°C", font=("Segoe UI", 8))
            c.create_text(lx + 7, ly1 + 10, text=f"{t_min:.0f}°C", font=("Segoe UI", 8))

    def _draw_timing(self):
        c = self.cv_timing
        c.delete("all")
        w = max(c.winfo_width(), 420)
        d = self.calculated_data
        if not d:
            return
        t = d["timing"]
        ml, mr = 210, 24
        xmax = max(t["ec"], t["plug_end"]) * 1.03 + 4
        sx = (w - ml - mr) / xmax

        def X(angle):
            return ml + angle * sx

        c.create_text(10, 12, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text=f"Diagramma di fase \u2013 gradi albero dopo l'apertura dello scarico, a {t['rpm']:.0f} RPM "
                           f"(target); espansione accordata a {t['rpm_tuned']:.0f} RPM")
        bar_h = 28
        rows = [
            (40, "Luce di scarico / travasi", [(0, t["to"], "#EF9A9A", "blowdown"),
                                               (t["to"], t["tc"], "#90CAF9", "travasi aperti"),
                                               (t["tc"], t["ec"], "#FFCC80", "")]),
            (90, "Depressione riflessa (diffusore)", [(t["suction_start"], t["suction_end"], "#80CBC4", "")]),
            (140, "Pressione di ritorno (controcono)", [(t["plug_start"], t["plug_end"], "#FFB74D", "")]),
        ]
        for y, label, bars in rows:
            c.create_text(10, y + bar_h / 2, anchor="w", text=label, font=("Segoe UI", 9), fill="#37474F")
            c.create_rectangle(X(0), y, X(xmax), y + bar_h, fill="#F5F5F5", outline="#E0E0E0")
            for a, b, col, txt in bars:
                c.create_rectangle(X(a), y, X(b), y + bar_h, fill=col, outline="#546E7A")
                label_txt = txt if txt else (f"{a:.0f}\u00b0 \u2192 {b:.0f}\u00b0" if y > 40 else "")
                if label_txt and y == rows[2][0]:
                    # fuori dalla barra, a sinistra, per non coprire il marker del picco
                    c.create_text(X(a) - 6, y + bar_h / 2, anchor="e", text=label_txt, font=("Segoe UI", 8),
                                  fill="#263238")
                elif label_txt and y == rows[1][0]:
                    c.create_text(X(b) + 6, y + bar_h / 2, anchor="w", text=label_txt, font=("Segoe UI", 8),
                                  fill="#263238")
                elif label_txt:
                    c.create_text((X(a) + X(b)) / 2, y + bar_h / 2, text=label_txt, font=("Segoe UI", 8),
                                  fill="#263238")

        ym = rows[2][0]
        c.create_line(X(t["plug_mid"]), ym - 4, X(t["plug_mid"]), ym + bar_h + 4, fill="#BF360C", width=2)
        c.create_text(X(t["plug_mid"]), ym + bar_h + 6, anchor="n", text=f"picco {t['plug_mid']:.0f}\u00b0",
                      font=("Segoe UI", 8, "bold"), fill="#BF360C")

        ys = rows[1][0]
        c.create_line(X(t["suction_mid"]), ys - 4, X(t["suction_mid"]), ys + bar_h + 4, fill="#00695C", width=2)
        c.create_line(X(t["bdc"]), ys - 2, X(t["bdc"]), ys + bar_h + 2, fill="#455A64", dash=(2, 2))

        for name, ang in (("EO", t["eo"]), ("TO", t["to"]), ("PMI", t["bdc"]), ("TC", t["tc"]), ("EC", t["ec"])):
            c.create_text(X(ang), 37, anchor="s", text=f"{name} {ang:.0f}\u00b0", font=("Segoe UI", 7), fill="#455A64")
        xe = X(t["emit"])
        c.create_polygon(xe - 4, 40 + bar_h, xe + 4, 40 + bar_h, xe, 40 + bar_h - 7, fill="#B71C1C")
        c.create_text(xe + 6, 40 + bar_h + 2, anchor="nw", text="partenza picco", font=("Segoe UI", 7),
                      fill="#B71C1C")
        c.create_line(X(t["ec"]), 40, X(t["ec"]), 176, fill="#C62828", dash=(4, 3), width=1.5)
        self._draw_band(c, w, c.winfo_height(), d)

    def _draw_band(self, c, w, h, d):
        band, ex_dur = d["derived"]["band"], d["timing"]["ec"]
        rows = band["rows"]
        top, bottom, ml, mr = 228, h - 34, 60, 24
        if bottom - top < 80:
            c.create_text(10, top - 32, anchor="w", font=("Segoe UI", 8, "italic"), fill="#78909C",
                          text="Ingrandisci la finestra per vedere il grafico della banda di accordo.")
            return
        n0, n1 = rows[0]["rpm"], rows[-1]["rpm"]
        target = float(d["parameters"]["target_rpm"])

        def X(n):
            return ml + (n - n0) / (n1 - n0) * (w - ml - mr)

        def Y(v):
            return bottom - v * (bottom - top)

        c.create_text(10, top - 32, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Banda di accordo \u2013 sincronismo tra picco di ritorno del controcono e chiusura dello "
                           "scarico (indice di fase 0-1, non \u00e8 una curva di potenza)")
        c.create_text(14, (top + bottom) / 2, angle=90, text="sincronismo", font=("Segoe UI", 7), fill="#78909C")
        c.create_rectangle(X(n0), Y(1), X(n1), Y(0), fill="#FAFAFA", outline="#CFD8DC")
        x_s = X(min(max(band["rpm_suction_lo"], n0), n1))
        c.create_rectangle(x_s, Y(1), X(n1), Y(0), fill="#E0F2F1", outline="")
        c.create_text(x_s + 4, Y(1) + 4, anchor="nw", text="depressione sul PMI", font=("Segoe UI", 7),
                      fill="#00695C")
        x_lo, x_hi = X(max(band["rpm_lo"], n0)), X(min(band["rpm_hi"], n1))
        for v in (0.25, 0.5, 0.75, 1.0):
            c.create_line(X(n0), Y(v), X(n1), Y(v), fill="#ECEFF1", dash=(2, 2) if v != 0.5 else (4, 2))
            c.create_text(X(n0) - 4, Y(v), anchor="e", text=f"{v:g}", font=("Segoe UI", 7), fill="#78909C")

        # tempi di volo (s) quasi indipendenti dal regime: il ritardo di emissione è in gradi, non in secondi
        emit = d["timing"]["emit"]
        secs = [(r["rpm"], (r["plug_start"] - emit) / (6 * r["rpm"]), (r["plug_mid"] - emit) / (6 * r["rpm"]),
                 (r["plug_end"] - emit) / (6 * r["rpm"])) for r in rows]
        pts = []
        steps = 160
        for i in range(steps + 1):
            n = n0 + (n1 - n0) * i / steps
            j = min(len(secs) - 2, max(0, next((k for k in range(len(secs) - 1) if secs[k + 1][0] >= n), 0)))
            (na, *ta), (nb, *tb) = secs[j], secs[j + 1]
            f = (n - na) / (nb - na)
            tt = [a + (b - a) * f for a, b in zip(ta, tb)]
            pts += [X(n), Y(_plug_index(ex_dur, *(emit + v * 6 * n for v in tt)))]
        c.create_line(*pts, fill="#E65100", width=2, smooth=True)
        for xb in (x_lo, x_hi):
            c.create_line(xb, Y(0.5) - 6, xb, Y(0), fill="#FB8C00", dash=(3, 2))
        c.create_line(x_lo, Y(0.5), x_hi, Y(0.5), fill="#FB8C00", width=4)

        step = 1000 if n1 - n0 > 3000 else 500
        k = math.ceil(n0 / step) * step
        while k <= n1:
            c.create_line(X(k), Y(0), X(k), Y(0) + 4, fill="#78909C")
            c.create_text(X(k), Y(0) + 6, anchor="n", text=f"{k:.0f}", font=("Segoe UI", 7), fill="#546E7A")
            k += step
        c.create_text((X(n0) + X(n1)) / 2, Y(0) + 18, anchor="n", text="RPM", font=("Segoe UI", 7), fill="#546E7A")
        c.create_line(X(target), Y(1) - 4, X(target), Y(0), fill="#1565C0", dash=(4, 3))
        c.create_text(X(target), Y(1) - 6, anchor="s", text=f"target {target:.0f}", font=("Segoe UI", 7),
                      fill="#1565C0")
        c.create_text((x_lo + x_hi) / 2, Y(0.5) + 4, anchor="n", font=("Segoe UI", 8, "bold"), fill="#BF360C",
                      text=f"{band['rpm_lo']:.0f}\u2013{band['rpm_hi']:.0f} RPM")

    # ---------------- export ----------------
    def export_json(self):
        if not self.calculated_data:
            return
        try:
            snapshot = (self.app2_ref.snapshot_project() if self.app2_ref
                        else recalculate_project(self.calculated_data))
            payload = json.dumps(snapshot, indent=2, ensure_ascii=False, allow_nan=False)
        except (InputError, ValueError, TypeError) as error:
            messagebox.showerror('Progetto non salvabile', str(error))
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension='.json', filetypes=[('Progetto JSON', '*.json')],
            initialfile=f"{snapshot['project_name']}.json")
        if filepath:
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', delete=False,
                                                 dir=os.path.dirname(os.path.abspath(filepath)),
                                                 prefix='.scarichi-', suffix='.json.tmp') as file:
                    temporary = file.name
                    file.write(payload)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, filepath)
                temporary = None
            except OSError as error:
                messagebox.showerror('Errore salvataggio', str(error))
                return
            finally:
                if temporary is not None:
                    os.unlink(temporary)
            messagebox.showinfo('Esportazione completata', f'File di progetto salvato:\n{filepath}')

    def export_report(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Testo", "*.txt")],
            initialfile=f"{self.calculated_data['project_name']}_report.txt",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(format_report(self.calculated_data))
            messagebox.showinfo("Report salvato", f"Report salvato in:\n{filepath}")

    def export_csv(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV (Excel)", "*.csv")],
            initialfile=f"{self.calculated_data['project_name']}_sezioni.csv",
        )
        if not filepath:
            return

        def num(v, nd=2):
            return '' if v is None else f"{v:.{nd}f}".replace('.', ',')

        # separatore ';' e virgola decimale: si apre direttamente in Excel con impostazioni italiane
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.writer(f, delimiter=";")
            wr.writerow(["Sezione", "\u00d8 inizio (mm)", "\u00d8 fine (mm)", "Lunghezza (mm)", "Angolo/lato (\u00b0)",
                         "Da flangia (mm)", "T ingr. (\u00b0C)", "T usc. (\u00b0C)", "Vel. suono (m/s)"])
            pos = 0.0
            for s in self.calculated_data["sections"]:
                wr.writerow([SECTION_LABELS.get(s["name"], s["name"]), num(s["d1"]), num(s["d2"]), num(s["len"]),
                             num(s["angle"]), num(pos, 1), num(s["temp_in_c"], 0), num(s["temp_out_c"], 0),
                             num(s["sound_speed"], 0)])
                pos += s["len"]
            wr.writerow(["TOTALE", "", "", num(pos), "", "", "", "", ""])
        messagebox.showinfo("CSV salvato", f"Tabella sezioni salvata in:\n{filepath}")


# =====================================================================
#  TAB 2 - SAGOME
# =====================================================================
STUDIO_DEFAULTS = dict(bevel_start=False, bevel_end=False, bevel_start_w=20.0, bevel_end_w=20.0,
                       thickness=1.0, weld=0.5, tab=0.0, sheet_w=1000.0, sheet_h=2000.0, stagger=False)
STUDIO_LIMITS = dict(bevel_start_w=(0.1, 1000.0), bevel_end_w=(0.1, 1000.0), thickness=(0.1, 5.0),
                     weld=(0.0, 5.0), tab=(0.0, 30.0), sheet_w=(100.0, 10000.0), sheet_h=(100.0, 10000.0))
BEVEL_NAMES = ('Belly Start Bevel', 'Belly End Bevel')


def _project_number(raw, label, lo, hi):
    if isinstance(raw, bool):
        raise InputError(f'{label}: valore numerico richiesto.')
    try:
        value = float(str(raw).replace(',', '.'))
    except (TypeError, ValueError):
        raise InputError(f'{label}: valore numerico richiesto.') from None
    if not math.isfinite(value) or not lo <= value <= hi:
        raise InputError(f'{label}: valore finito richiesto, intervallo {lo:g}–{hi:g}.')
    return value


def _section_inputs(raw, label):
    if not isinstance(raw, dict) or set(raw) != {'target_len', 'bend'}:
        raise InputError(f'{label}: lunghezza pezzo e curva richieste.')
    return dict(target_len=_project_number(raw['target_len'], label + ' / pezzo', 2.0, 10000.0),
                bend=_project_number(raw['bend'], label + ' / curva', -180.0, 180.0))


def _validate_studio(raw):
    if not isinstance(raw, dict) or set(raw) - (set(STUDIO_DEFAULTS) | {'section_inputs'}):
        raise InputError('Controlli Studio non validi.')
    state = dict(STUDIO_DEFAULTS)
    for key in STUDIO_DEFAULTS:
        if key not in raw:
            continue
        if key in STUDIO_LIMITS:
            state[key] = _project_number(raw[key], 'Studio / ' + key, *STUDIO_LIMITS[key])
        elif type(raw[key]) is not bool:
            raise InputError(f'Studio / {key}: valore booleano richiesto.')
        else:
            state[key] = raw[key]
    inputs = raw.get('section_inputs', {})
    if not isinstance(inputs, dict) or set(inputs) - set(BEVEL_NAMES):
        raise InputError('Mappa dei raccordi Studio non valida.')
    state['section_inputs'] = {name: _section_inputs(values, name) for name, values in inputs.items()}
    return state


def _studio_sections(sections, state):
    start = state['bevel_start_w'] if state['bevel_start'] else 0.0
    end = state['bevel_end_w'] if state['bevel_end'] else 0.0
    belly = next((section for section in sections if section['name'] == 'Belly'), None)
    if (start or end) and (belly is None or start + end >= belly['len']):
        raise InputError('I raccordi devono lasciare una lunghezza positiva della pancia, senza allungare il tubo.')
    active = []
    for section in sections:
        if section['name'] != 'Belly':
            active.append(dict(section))
            continue
        if start:
            active.append(dict(name=BEVEL_NAMES[0], d1=section['d1'], d2=section['d1'],
                               len=start, target_len=20.0, bend=0.0, angle=0.0))
        active.append(dict(section, len=section['len'] - start - end))
        if end:
            active.append(dict(name=BEVEL_NAMES[1], d1=section['d2'], d2=section['d2'],
                               len=end, target_len=20.0, bend=0.0, angle=0.0))
    for section in active:
        if section['name'] in state['section_inputs']:
            section.update(state['section_inputs'][section['name']])
    if sum(max(1, round(section['len'] / section['target_len'])) for section in active) > 1000:
        raise InputError('Il progetto supera il limite di 1000 pezzi.')
    return active


def recalculate_project(data):
    if not isinstance(data, dict):
        raise InputError("Il progetto deve essere un oggetto JSON.")
    version = data.get("version", 1)
    if type(version) is not int or not 1 <= version <= DATA_VERSION:
        raise InputError("Versione progetto non supportata.")
    parameters = data.get("parameters")
    sections = data.get("sections")
    if not isinstance(parameters, dict) or not parameters:
        raise InputError("Il progetto non contiene parametri validi.")
    if not isinstance(sections, list) or len(sections) != len(DEFAULT_TARGET_LEN):
        raise InputError("Il progetto non contiene tutte le sezioni dell'espansione.")
    saved, previous_diameter = {}, None
    for section, name in zip(sections, DEFAULT_TARGET_LEN):
        if not isinstance(section, dict) or section.get("name") != name:
            raise InputError("Ordine o nomi delle sezioni non validi.")
        values = _section_inputs(dict(target_len=section.get('target_len', DEFAULT_TARGET_LEN[name]),
                                      bend=section.get('bend', 0.0)), name)
        for key in ('d1', 'd2', 'len'):
            values[key] = _project_number(section.get(key), name + ' / ' + key, 0.0, math.inf)
            if values[key] <= 0:
                raise InputError(f'{name}: {key} deve essere positivo.')
        if previous_diameter is not None and abs(values["d1"] - previous_diameter) > .05:
            raise InputError("I diametri delle sezioni non coincidono ai giunti.")
        previous_diameter = values["d2"]
        saved[name] = values
    state = _validate_studio(data.get('studio', {}))
    result = compute_exhaust(upgrade_params(parameters, version))
    for section in result['sections']:
        section.update({key: saved[section['name']][key] for key in ('target_len', 'bend')})
    _studio_sections(result['sections'], state)
    result['studio'] = state
    return result


def pattern_outline(pat, num_pts=120):
    """Contorno chiuso dello sviluppo sulla superficie a meta' spessore, in mm."""
    start, end = pat["miter_start"], pat["miter_end"]
    rot = pat.get("seam_rot", 0.0)
    if pat["is_cylinder"]:
        radius, length = pat["r1"], pat["axial_len"]
        if start == 0.0 and end == 0.0:
            return [(0, 0), (2 * math.pi * radius, 0), (2 * math.pi * radius, length), (0, length)]
        top, bottom = [], []
        for i in range(num_pts + 1):
            theta = (i / num_pts - 0.5) * 2.0 * math.pi
            x = (theta + math.pi) * radius
            top.append((x, -radius * math.tan(start) * math.cos(theta + rot)))
            bottom.append((x, length - radius * math.tan(end) * math.cos(theta + rot)))
        return top + list(reversed(bottom))
    if abs(start) > 1e-10 or abs(end) > 1e-10:
        raise InputError("Coni obliqui non supportati: i bordi dei giunti non coincidono.")
    phi = math.radians(pat["angle_deg"])
    outer, inner = [], []
    for i in range(num_pts + 1):
        theta = -phi / 2.0 + phi * i / num_pts
        outer.append((pat["R_outer"] * math.sin(theta), -pat["R_outer"] * math.cos(theta)))
        inner.append((pat["R_inner"] * math.sin(theta), -pat["R_inner"] * math.cos(theta)))
    return outer + list(reversed(inner))


def cut_outline(pat, tab_w=0.0, num_pts=120):
    """Contorno di taglio (con linguetta di sormonto sul bordo di giunzione) e linea di piega, o None."""
    poly = pattern_outline(pat, num_pts)
    if tab_w <= 0.0:
        return poly, None
    if pat["is_cylinder"] and pat["miter_start"] == 0.0 and pat["miter_end"] == 0.0:
        ia, ib = 1, 2
    else:
        ia, ib = len(poly) // 2 - 1, len(poly) // 2
    (ax, ay), (bx, by) = poly[ia], poly[ib]
    le = math.hypot(bx - ax, by - ay)
    if le < 1e-6:
        return poly, None
    ex, ey = (bx - ax) / le, (by - ay) / le
    nx, ny = -ey, ex
    gx = sum(p[0] for p in poly) / len(poly)
    gy = sum(p[1] for p in poly) / len(poly)
    if nx * ((ax + bx) / 2.0 - gx) + ny * ((ay + by) / 2.0 - gy) < 0:
        nx, ny = -nx, -ny
    ch = min(tab_w, le / 3.0)
    t1 = (ax + nx * tab_w + ex * ch, ay + ny * tab_w + ey * ch)
    t2 = (bx + nx * tab_w - ex * ch, by + ny * tab_w - ey * ch)
    return poly[:ia + 1] + [t1, t2] + poly[ib:], [poly[ia], poly[ib]]


def pattern_notes(pat):
    """Righe descrittive della sagoma (anteprima, PDF, DXF)."""
    if pat["is_cylinder"]:
        lines = [f"Cilindro ID {2 * pat['id_r1']:.2f} mm | sviluppo {2 * math.pi * pat['r1']:.2f} mm | "
                 f"lunghezza asse {pat['axial_len']:.2f} mm"]
    else:
        lines = [f"Cono ID {2 * pat['id_r1']:.2f} \u2192 {2 * pat['id_r2']:.2f} mm | generatrice {pat['seg_len']:.2f} mm",
                 f"R sviluppo {pat['R_inner']:.2f} / {pat['R_outer']:.2f} mm | "
                 f"angolo di sviluppo {pat['angle_deg']:.2f}\u00b0"]
    lines.append(f"Lamiera {pat['thickness']:.2f} mm | sviluppo a meta' spessore (ipotesi lamiera sottile)")
    extra = [f"tagli inizio/fine {math.degrees(pat['miter_start']):+.2f}/{math.degrees(pat['miter_end']):+.2f}\u00b0"]
    ws, we = pat.get("weld_start", 0.0), pat.get("weld_end", 0.0)
    if ws + we > 0:
        extra.append(f"ritiro saldatura +{ws:.2f}/+{we:.2f} mm inizio/fine (asse {pat['axial_nominal']:.2f}"
                     f" \u2192 {pat['axial_len']:.2f} mm)")
    if pat.get("tab", 0.0) > 0:
        extra.append(f"linguetta di sormonto {pat['tab']:.1f} mm (piega tratteggiata)")
    lines = lines + [" | ".join(extra)]
    if pat.get("stagger"):
        lines.append("giunzione ruotata di 180\u00b0 rispetto al pezzo precedente" if pat.get("seam_rot")
                     else "giunzione di riferimento (pezzi dispari)")
    if "fits" in pat:
        sw, sh = pat["sheet"]
        bw, bh = pat["bbox"]
        lines.append((f"ingombro {bw:.0f}\u00d7{bh:.0f} mm (ruotato {pat['fit_rot']:.0f}\u00b0): entra nel foglio "
                      f"{sw:.0f}\u00d7{sh:.0f}") if pat["fits"] else
                     f"\u26a0 NON entra nel foglio {sw:.0f}\u00d7{sh:.0f} mm (ingombro minimo {bw:.0f}\u00d7{bh:.0f})")
    return lines


class ExhaustPatternStudioApp:
    def __init__(self, parent, app1_ref=None):
        self.parent = parent
        self.app1_ref = app1_ref
        self.project_data = None
        self.sections_raw = []
        self.active_sections = []
        self.flat_patterns = []
        self.user_inputs = {}
        self.control_vars = []

        self.var_bevel_start = tk.BooleanVar(value=False)
        self.var_bevel_end = tk.BooleanVar(value=False)
        self.var_bevel_start_w = tk.StringVar(value="20")
        self.var_bevel_end_w = tk.StringVar(value="20")
        self.var_weld = tk.StringVar(value="0.5")
        self.var_thickness = tk.StringVar(value="1.0")
        self.var_tab = tk.StringVar(value="0")
        self.var_sheet_w = tk.StringVar(value="1000")
        self.var_sheet_h = tk.StringVar(value="2000")
        self.var_stagger = tk.BooleanVar(value=False)
        self._last_segments = []
        self._bevel_pending = False
        self._bevel_error = None
        self._loading_state = False

        self._build_ui()
        self.var_bevel_start_w.trace_add("write", self._bevel_width_edited)
        self.var_bevel_end_w.trace_add("write", self._bevel_width_edited)

    def _bevel_width_edited(self, *_args):
        if self._loading_state:
            return
        if self.var_bevel_start.get() or self.var_bevel_end.get():
            self._bevel_pending = True
            self._invalidate_patterns("Raccordi modificati: premi Invio o esci dal campo per aggiornare.",
                                      clear_geometry=True)

    def set_app1_ref(self, app1_ref):
        self.app1_ref = app1_ref

    def _build_ui(self):
        top_bar = ttk.Frame(self.parent, padding=(10, 8))
        top_bar.pack(fill=tk.X)
        ttk.Button(top_bar, text="Carica progetto (.json)", style="Primary.TButton",
                   command=self.load_json_project).pack(side=tk.LEFT)
        self.lbl_project_info = ttk.Label(
            top_bar, text="Nessun progetto: calcola nella scheda 1 o carica un file .json.", style="Info.TLabel")
        self.lbl_project_info.pack(side=tk.LEFT, padx=15)

        self.notebook = ttk.Notebook(self.parent)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.tab_bend = ttk.Frame(self.notebook)
        self.tab_patterns = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_bend, text="  Segmenti e curve  ")
        self.notebook.add(self.tab_patterns, text="  Sagome coni (DXF / stampa 1:1)  ")

        self._build_tab_bend()
        self._build_tab_patterns()

    def snapshot_project(self):
        """Validated detached save state; never commits a bevel draft or changes calculation."""
        if self._bevel_pending:
            raise InputError('Raccordi modificati: conferma le larghezze prima di salvare il progetto.')
        if self._bevel_error or not self.project_data or not self.sections_raw or not self.flat_patterns:
            raise InputError('Studio non valido: correggi i controlli prima di salvare il progetto.')
        state = {key: getattr(self, 'var_' + key).get() for key in STUDIO_DEFAULTS}
        edits = {item['sec']['name']: _section_inputs(
                    dict(target_len=item['var_tlen'].get(), bend=item['var_bend'].get()), item['sec']['name'])
                 for item in self.control_vars}
        state['section_inputs'] = {}
        for name in BEVEL_NAMES:
            if name in edits:
                state['section_inputs'][name] = edits[name]
            elif name in self.user_inputs:
                previous = self.user_inputs[name]
                state['section_inputs'][name] = _section_inputs(
                    dict(target_len=previous['tlen'], bend=previous['bend']), name)
        state = _validate_studio(state)
        snapshot = deepcopy(self.project_data)
        for section in snapshot['sections']:
            if section['name'] not in edits:
                raise InputError('Controlli sezione mancanti: progetto non salvabile.')
            section.update(edits[section['name']])
        snapshot['studio'] = state
        _studio_sections(snapshot['sections'], state)
        return snapshot

    def load_project_from_data(self, data, sync_app1=True, keep_inputs=False, source="caricato"):
        if sync_app1:
            data = recalculate_project(data)
            source = 'ricalcolato dai parametri'
        # Validate before changing either view. Live engine recalculation deliberately keeps drafts.
        state = None
        if not keep_inputs:
            state = _validate_studio(data.get('studio', {}))
            _studio_sections(data['sections'], state)
        self._loading_state = True
        try:
            if not keep_inputs:
                self.control_vars = []
                self.user_inputs = {name: dict(tlen=str(values['target_len']).removesuffix('.0'),
                                               bend=str(values['bend']).removesuffix('.0'))
                                    for name, values in state['section_inputs'].items()}
                for key in STUDIO_DEFAULTS:
                    value = state[key]
                    getattr(self, 'var_' + key).set(value if type(value) is bool else str(value).removesuffix('.0'))
                self._bevel_pending = False
                self._bevel_error = None
            self.project_data = data
            self.sections_raw = data['sections']
            self.lbl_project_info.config(text=f"Progetto attivo ({source}): {data.get('project_name', 'Progetto 2T')}",
                                         foreground='#2E7D32')
            self.rebuild_sections_list()
            self._bevel_error = None
        except InputError as error:
            self._bevel_error = str(error)
        finally:
            self._loading_state = False
        if sync_app1 and self.app1_ref:
            self.app1_ref.set_parameters_from_data(data)
        if self._bevel_error:
            self._invalidate_patterns(self._bevel_error, clear_geometry=True)
            return
        self.draw_2d_preview()

    def load_json_project(self):
        filepath = filedialog.askopenfilename(filetypes=[("Progetto JSON", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            self.load_project_from_data(data, sync_app1=True)
            self.lbl_project_info.config(text=f"Progetto ricalcolato dai parametri  \u00b7  {filepath}")
        except (InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            messagebox.showerror("Errore caricamento", f"Il progetto precedente e' rimasto invariato: {error}")

    # ---------------- scheda curve ----------------
    def _build_tab_bend(self):
        left = ttk.Frame(self.tab_bend, padding=(6, 6, 0, 6))
        left.pack(side=tk.LEFT, fill=tk.Y)

        self.canvas_controls = tk.Canvas(left, width=310, borderwidth=0, highlightthickness=0)
        scrollbar = ttk.Scrollbar(left, orient="vertical", command=self.canvas_controls.yview)
        self.panel_controls = ttk.Frame(self.canvas_controls, padding=(0, 0, 6, 0))
        self.panel_controls.bind(
            "<Configure>", lambda e: self.canvas_controls.configure(scrollregion=self.canvas_controls.bbox("all")))
        win = self.canvas_controls.create_window((0, 0), window=self.panel_controls, anchor="nw")
        self.canvas_controls.bind("<Configure>", lambda e: self.canvas_controls.itemconfigure(win, width=e.width))
        self.canvas_controls.configure(yscrollcommand=scrollbar.set)
        self.canvas_controls.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        bind_wheel_scroll(left, self.canvas_controls)

        right = ttk.Frame(self.tab_bend, padding=6)
        right.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH)
        ttk.Label(right, text="Anteprima 2D di segmenti e curve", style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        self.canvas_2d = tk.Canvas(right, bg="#ffffff", highlightthickness=1, highlightbackground="#CFD8DC")
        self.canvas_2d.pack(expand=True, fill=tk.BOTH)
        self.canvas_2d.bind("<Configure>", lambda e: self.draw_2d_preview())

    def save_current_user_inputs(self):
        for item in self.control_vars:
            self.user_inputs[item["sec"]["name"]] = {"tlen": item["var_tlen"].get(), "bend": item["var_bend"].get()}

    def rebuild_sections_list(self):
        if not self.sections_raw:
            self._invalidate_patterns("Nessuna geometria valida", clear_geometry=True)
            return
        self.save_current_user_inputs()

        add_start, add_end = self.var_bevel_start.get(), self.var_bevel_end.get()
        w_start, e1 = self._mm_var(self.var_bevel_start_w, 0.1, 1000.0, 20.0) if add_start else (0.0, None)
        w_end, e2 = self._mm_var(self.var_bevel_end_w, 0.1, 1000.0, 20.0) if add_end else (0.0, None)
        if e1 or e2:
            raise InputError(e1 or e2)
        edits = {name: _section_inputs(dict(target_len=values['tlen'], bend=values['bend']), name)
                 for name, values in self.user_inputs.items()}
        sections = [dict(section, **edits.get(section['name'], {})) for section in self.sections_raw]
        state = dict(STUDIO_DEFAULTS, bevel_start=add_start, bevel_end=add_end,
                     bevel_start_w=w_start, bevel_end_w=w_end,
                     section_inputs={name: edits[name] for name in BEVEL_NAMES if name in edits})
        self.active_sections = _studio_sections(sections, state)

        if [s["name"] for s in self.active_sections] == [item["sec"]["name"] for item in self.control_vars]:
            for item, section in zip(self.control_vars, self.active_sections):
                item["sec"] = section
        else:
            self._build_sidebar_controls()

    def _build_sidebar_controls(self):
        for child in self.panel_controls.winfo_children():
            child.destroy()

        fb = ttk.LabelFrame(self.panel_controls, text=" Raccordi pancia ", style="Section.TLabelframe", padding=(8, 4))
        fb.pack(fill=tk.X, pady=(0, 8))
        fb.columnconfigure(3, weight=1)
        ttk.Checkbutton(fb, text="Raccordo iniziale (diffusore C \u2192 pancia)", variable=self.var_bevel_start,
                        command=self.on_bevel_change).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(fb, text="Larghezza").grid(row=1, column=0, sticky="w", padx=(20, 0))
        e1 = ttk.Entry(fb, textvariable=self.var_bevel_start_w, width=7, justify="right")
        e1.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(fb, text="mm", style="Unit.TLabel").grid(row=1, column=2, sticky="w")
        e1.bind("<Return>", lambda e: self.on_bevel_change())
        e1.bind("<FocusOut>", lambda e: self.on_bevel_change())

        ttk.Checkbutton(fb, text="Raccordo finale (pancia \u2192 controcono)", variable=self.var_bevel_end,
                        command=self.on_bevel_change).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(fb, text="Larghezza").grid(row=3, column=0, sticky="w", padx=(20, 0))
        e2 = ttk.Entry(fb, textvariable=self.var_bevel_end_w, width=7, justify="right")
        e2.grid(row=3, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(fb, text="mm", style="Unit.TLabel").grid(row=3, column=2, sticky="w")
        e2.bind("<Return>", lambda e: self.on_bevel_change())
        e2.bind("<FocusOut>", lambda e: self.on_bevel_change())

        self.control_vars = []
        for sec in self.active_sections:
            name = sec["name"]
            title = SECTION_LABELS.get(name, name.replace("Belly Start Bevel", "Raccordo iniziale pancia")
                                       .replace("Belly End Bevel", "Raccordo finale pancia"))
            sf = ttk.LabelFrame(self.panel_controls, text=f" {title} ", style="Section.TLabelframe", padding=(8, 2, 8, 4))
            sf.pack(fill=tk.X, pady=3)

            saved = self.user_inputs.get(name, {})
            var_tlen = tk.StringVar(value=saved.get("tlen", str(sec.get("target_len", sec["len"] / 2))))
            var_bend = tk.StringVar(value=saved.get("bend", str(sec.get("bend", 0.0))))

            ttk.Label(sf, text="Lungh. pezzo").grid(row=0, column=0, sticky="w")
            e_len = ttk.Entry(sf, textvariable=var_tlen, width=7, justify="right")
            e_len.grid(row=0, column=1, padx=(6, 2), pady=2)
            ttk.Label(sf, text="mm", style="Unit.TLabel").grid(row=0, column=2, sticky="w", padx=(0, 10))
            lbl_bend = ttk.Label(sf, text="Curva tot.")
            lbl_bend.grid(row=0, column=3, sticky="w")
            e_bend = ttk.Entry(sf, textvariable=var_bend, width=6, justify="right")
            e_bend.grid(row=0, column=4, padx=(6, 2), pady=2)
            ttk.Label(sf, text="\u00b0", style="Unit.TLabel").grid(row=0, column=5, sticky="w")
            tip_len = ("Lunghezza desiderata di ogni pezzo lungo l'asse: la sezione viene divisa nel numero intero "
                       "di pezzi uguali pi\u00f9 vicino.")
            tip_bend = ("Angolo TOTALE di curvatura della sezione, ripartito tra i pezzi. Negativo = verso opposto. "
                        "Tagli dal piano condiviso tra gli assi adiacenti; estremita' libere perpendicolari. "
                        "Export di coni obliqui non supportato: inserisci raccordi cilindrici per curvare la pancia.")
            for wdg, tip in ((e_len, tip_len), (lbl_bend, tip_bend), (e_bend, tip_bend)):
                ToolTip(wdg, tip)

            lbl_info = ttk.Label(sf, text="", style="Info.TLabel", wraplength=270)
            lbl_info.grid(row=1, column=0, columnspan=6, sticky="w")

            self.control_vars.append({"sec": sec, "var_tlen": var_tlen, "var_bend": var_bend, "lbl_info": lbl_info})
            var_tlen.trace_add("write", lambda *a: self.draw_2d_preview())
            var_bend.trace_add("write", lambda *a: self.draw_2d_preview())

    def on_bevel_change(self):
        self._bevel_pending = False
        try:
            self.rebuild_sections_list()
        except InputError as error:
            self._bevel_error = str(error)
            self._invalidate_patterns(self._bevel_error, clear_geometry=True)
            return
        self._bevel_error = None
        self.draw_2d_preview()

    def _invalidate_patterns(self, message, clear_geometry=False):
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)
        self.canvas_pattern.delete("all")
        if clear_geometry:
            self._last_segments = []
            self.canvas_2d.delete("all")
        self.lbl_build_status.config(text=message, foreground="#C62828")
        for button in self.pattern_export_buttons:
            button.config(state=tk.DISABLED)

    def _compute_exhaust_geometry(self):
        pieces_meta = []
        total_pre_belly_bend = 0.0
        parsed = []
        for item in self.control_vars:
            t_len, e1 = self._mm_var(item["var_tlen"], 2.0, 10000.0, 30.0)
            bend_deg, e2 = self._mm_var(item["var_bend"], -180.0, 180.0, 0.0)
            if e1 or e2:
                raise InputError(f"{SECTION_LABELS.get(item['sec']['name'], item['sec']['name'])}: {e1 or e2}")
            parsed.append((item, t_len, bend_deg))
        for item, _, bend_deg in parsed:
            if item["sec"]["name"] == "Belly":
                break
            total_pre_belly_bend += bend_deg

        for item, t_len, bend_deg in parsed:
            sec = item["sec"]
            alerts = []
            total_len = sec["len"]
            pcs = max(1, round(total_len / t_len))
            if len(pieces_meta) + pcs > 1000:
                raise InputError("Troppi pezzi: aumenta la lunghezza desiderata (massimo 1000 pezzi).")
            seg_len = total_len / pcs
            d1, d2 = sec["d1"], sec["d2"]
            piece_bend = bend_deg / pcs
            info = f"Totale {total_len:.1f} mm \u00b7 {pcs} pezzi da {seg_len:.1f} mm \u00b7 {piece_bend:.1f}\u00b0/pezzo"
            b_rad = math.radians(abs(piece_bend))
            if b_rad > 1e-4:
                # verifica pezzo per pezzo con i suoi diametri reali: il peggiore e' quello piu' grosso
                tan_m = math.tan(b_rad / 2.0)
                r_c = seg_len / b_rad
                worst_inner, worst_d = None, 0.0
                for p in range(pcs):
                    da = d1 + (d2 - d1) * p / pcs
                    db = d1 + (d2 - d1) * (p + 1) / pcs
                    inner = seg_len - (da + db) / 2.0 * tan_m
                    if worst_inner is None or inner < worst_inner:
                        worst_inner = inner
                    worst_d = max(worst_d, da, db)
                info += f" \u00b7 R curva asse {r_c:.0f} mm \u00b7 lato interno min {worst_inner:.1f} mm"
                if worst_inner < 3.0:
                    alerts.append(f"lato interno {worst_inner:.1f} mm: curva troppo stretta per la lunghezza del pezzo")
                if r_c < worst_d:
                    alerts.append(f"raggio curva {r_c:.0f} mm < \u00d8 {worst_d:.0f}: rischio strozzatura")
            item["lbl_info"].config(text="\n".join([info] + ["\u26a0 " + a for a in alerts]),
                                    foreground="#E65100" if alerts else "")

            for p in range(pcs):
                pieces_meta.append({
                    "sec_name": sec["name"], "seg_len": seg_len,
                    "r1": (d1 + (d2 - d1) * p / pcs) / 2.0, "r2": (d1 + (d2 - d1) * (p + 1) / pcs) / 2.0,
                    "bend_deg": piece_bend, "pcs": pcs,
                })

        if not pieces_meta:
            return []

        curr_angle = -math.radians(total_pre_belly_bend)
        piece_tangents = []
        for pm in pieces_meta:
            b_rad = math.radians(pm["bend_deg"])
            piece_tangents.append(curr_angle + b_rad / 2.0)
            curr_angle += b_rad

        curr_x, curr_y = 0.0, 0.0
        curr_angle = -math.radians(total_pre_belly_bend)
        joint_centers = [(curr_x, curr_y)]
        for pm in pieces_meta:
            b_rad = math.radians(pm["bend_deg"])
            mid_angle = curr_angle + b_rad / 2.0
            curr_x += math.cos(mid_angle) * pm["seg_len"]
            curr_y += math.sin(mid_angle) * pm["seg_len"]
            curr_angle += b_rad
            joint_centers.append((curr_x, curr_y))

        joint_normals = []
        n_j = len(joint_centers)
        for j in range(n_j):
            if j == 0 or j == n_j - 1:
                t = piece_tangents[0] if j == 0 else piece_tangents[-1]
                joint_normals.append((-math.sin(t), math.cos(t)))
                continue
            v1 = (math.cos(piece_tangents[j - 1]), math.sin(piece_tangents[j - 1]))
            v2 = (math.cos(piece_tangents[j]), math.sin(piece_tangents[j]))
            bx, by = v1[0] + v2[0], v1[1] + v2[1]
            b_len = math.hypot(bx, by)
            bx, by = (bx / b_len, by / b_len) if b_len > 1e-6 else v1
            joint_normals.append((-by, bx))

        segments = []
        for i, pm in enumerate(pieces_meta):
            start_center, end_center = joint_centers[i], joint_centers[i + 1]
            tangent = piece_tangents[i]
            cuts = [math.atan2(-nx, ny) - tangent for nx, ny in joint_normals[i:i + 2]]
            cuts = [math.atan2(math.sin(a), math.cos(a)) for a in cuts]
            if any(abs(a) >= math.pi / 2 for a in cuts):
                raise InputError("Giunto ripiegato: riduci la curva o aumenta il numero di pezzi.")
            r1, r2 = pm["r1"], pm["r2"]
            taper = (r2 - r1) / pm["seg_len"]

            def edge_point(center, radius, angle, side):
                denominator = 1.0 + taper * math.tan(angle) * side
                if denominator <= 0.0:
                    raise InputError("Il taglio incontra il vertice del cono: geometria non sviluppabile.")
                offset = -radius * math.tan(angle) * side / denominator
                radial = (radius + taper * offset) * side
                return (center[0] + math.cos(tangent) * offset - math.sin(tangent) * radial,
                        center[1] + math.sin(tangent) * offset + math.cos(tangent) * radial)

            segments.append({
                "sec_name": pm["sec_name"],
                "p1_top": edge_point(start_center, r1, cuts[0], 1),
                "p1_bot": edge_point(start_center, r1, cuts[0], -1),
                "p2_top": edge_point(end_center, r2, cuts[1], 1),
                "p2_bot": edge_point(end_center, r2, cuts[1], -1),
                "center_start": start_center, "center_end": end_center, "r1": r1, "r2": r2,
                "seg_len": pm["seg_len"], "miter_start": cuts[0], "miter_end": cuts[1], "pcs": pm["pcs"],
            })
        return segments

    def draw_2d_preview(self):
        if self._loading_state:
            return
        if self._bevel_pending:
            self._invalidate_patterns("Raccordi da confermare: premi Invio dopo la correzione.", clear_geometry=True)
            return
        if self._bevel_error:
            try:
                self.rebuild_sections_list()
            except InputError as error:
                self._bevel_error = str(error)
                self._invalidate_patterns(self._bevel_error, clear_geometry=True)
                return
            self._bevel_error = None
        if not self.control_vars or not self.sections_raw:
            self._invalidate_patterns("Nessuna geometria valida", clear_geometry=True)
            return
        self.canvas_2d.delete("all")
        w = self.canvas_2d.winfo_width() or 950
        h = self.canvas_2d.winfo_height() or 650

        try:
            segments = self._compute_exhaust_geometry()
        except InputError as error:
            self._invalidate_patterns(str(error), clear_geometry=True)
            return
        if not segments:
            self._invalidate_patterns("Nessun pezzo da sviluppare", clear_geometry=True)
            return

        def raw_map(pt):
            return (-pt[0], -pt[1])

        raw_pts = [raw_map(pt) for seg in segments
                   for pt in (seg["p1_top"], seg["p1_bot"], seg["p2_top"], seg["p2_bot"])]
        min_x, max_x = min(p[0] for p in raw_pts), max(p[0] for p in raw_pts)
        min_y, max_y = min(p[1] for p in raw_pts), max(p[1] for p in raw_pts)
        range_x, range_y = max(10.0, max_x - min_x), max(10.0, max_y - min_y)
        padding = 70
        scale = min((w - 2 * padding) / range_x, (h - 2 * padding) / range_y)
        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt):
            rx, ry = raw_map(pt)
            return (rx * scale + offset_x, ry * scale + offset_y)

        for seg in segments:
            p1t, p2t, p2b, p1b = (map_pt(seg[k]) for k in ("p1_top", "p2_top", "p2_bot", "p1_bot"))
            self.canvas_2d.create_polygon(*p1t, *p2t, *p2b, *p1b, fill="#E8F0FE", outline="#1A73E8", width=1.5)
            self.canvas_2d.create_line(*p2t, *p2b, fill="#1565C0", width=1.2)
        for seg in segments:
            self.canvas_2d.create_line(*map_pt(seg["center_start"]), *map_pt(seg["center_end"]),
                                       fill="#D81B60", width=1.5, dash=(4, 4))

        flange_pt = map_pt(segments[0]["center_start"])
        belly_segs = [s for s in segments if "Belly" in s["sec_name"]]
        belly_center = segments[-1]["center_end"]
        remaining = sum(s["seg_len"] for s in belly_segs) / 2.0
        for seg in belly_segs:
            if remaining <= seg["seg_len"]:
                fraction = remaining / seg["seg_len"]
                belly_center = tuple(a + fraction * (b - a)
                                     for a, b in zip(seg["center_start"], seg["center_end"]))
                break
            remaining -= seg["seg_len"]
        belly_pt = map_pt(belly_center)

        self.canvas_2d.create_line(flange_pt[0], flange_pt[1], belly_pt[0], flange_pt[1], fill="#7B1FA2", dash=(2, 2))
        self.canvas_2d.create_line(belly_pt[0], flange_pt[1], belly_pt[0], belly_pt[1], fill="#7B1FA2", dash=(2, 2))
        dist_x = abs(belly_pt[0] - flange_pt[0]) / scale
        dist_y = abs(belly_pt[1] - flange_pt[1]) / scale
        self.canvas_2d.create_text((flange_pt[0] + belly_pt[0]) / 2, flange_pt[1] - 12, text=f"X: {dist_x:.1f} mm",
                                   fill="#7B1FA2", font=("Segoe UI", 9, "bold"))
        self.canvas_2d.create_text(belly_pt[0] + 45, (flange_pt[1] + belly_pt[1]) / 2, text=f"Y: {dist_y:.1f} mm",
                                   fill="#7B1FA2", font=("Segoe UI", 9, "bold"))

        total_bend_deg = 0.0
        for item in self.control_vars:
            try:
                total_bend_deg += float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                pass
        extent = min(360.0, max(0.0, total_bend_deg))
        self.canvas_2d.create_arc(flange_pt[0] - 40, flange_pt[1] - 40, flange_pt[0] + 40, flange_pt[1] + 40,
                                  start=0, extent=extent, outline="#FB8C00", width=1.5, style=tk.ARC, dash=(3, 3))
        self.canvas_2d.create_text(flange_pt[0] + 20, flange_pt[1] - 50, text=f"{total_bend_deg:.1f}\u00b0",
                                   fill="#FB8C00", font=("Segoe UI", 9, "bold"))

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(16, 14, text=f"Sviluppo totale asse: {total_mm:.1f} mm  \u00b7  {len(segments)} pezzi\n"
                                   "X/Y: centro asse pancia rispetto alla flangia",
                                   anchor="nw", fill="#D81B60", font=("Segoe UI", 10, "bold"))

        self._generate_flat_patterns_from_segments(segments)

    # ---------------- scheda sagome ----------------
    def _build_tab_patterns(self):
        left = ttk.Frame(self.tab_patterns, padding=(10, 10, 6, 10), width=280)
        left.pack(side=tk.LEFT, fill=tk.Y)
        right = ttk.Frame(self.tab_patterns, padding=(6, 10, 10, 10))
        right.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH)

        ttk.Label(left, text="Pezzi da sviluppare", style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        list_frame = ttk.Frame(left)
        list_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        self.lst_pieces = tk.Listbox(list_frame, font=("Consolas", 10), bg="#F8F9FA", fg="#212529",
                                     selectbackground="#90CAF9", bd=1, width=40, exportselection=False)
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.lst_pieces.yview)
        self.lst_pieces.configure(yscrollcommand=sb.set)
        self.lst_pieces.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.lst_pieces.bind("<<ListboxSelect>>", lambda e: self._redraw_selected_pattern())

        fc = ttk.LabelFrame(left, text=" Costruzione ", style="Section.TLabelframe", padding=(8, 4))
        fc.pack(fill=tk.X, pady=(0, 8))
        for row, (label, var, tip) in enumerate((
                ("Spessore lamiera", self.var_thickness,
                 "Diametri del progetto INTERNI; sviluppo sulla superficie a meta' spessore, "
                 "con spessore misurato normale alla parete. Ipotesi di lamiera sottile, "
                 "senza deformazioni di formatura; verificare su un provino."),
                ("Ritiro saldatura per giunto", self.var_weld,
                 "Accorciamento di ogni giunto saldato (tipico 0.3-1 mm a TIG su lamiera 0.8-1 mm). "
                 "Ogni pezzo viene allungato di met\u00e0 valore per ogni lato saldato a un altro pezzo, lungo la "
                 "sua conicit\u00e0; le estremit\u00e0 libere (flangia e uscita spillo) non vengono allungate."),
                ("Linguetta di sormonto", self.var_tab,
                 "Larghezza della linguetta sul bordo di chiusura del cono (0 = nessuna, bordi di testa). "
                 "Nel DXF la piega \u00e8 sul layer PIEGA."),
                ("Foglio lamiera: larghezza", self.var_sheet_w,
                 "Dimensioni del foglio di lamiera disponibile: i pezzi che non ci entrano (nemmeno ruotati) "
                 "vengono segnalati con \u26a0 nella lista."),
                ("Foglio lamiera: altezza", self.var_sheet_h,
                 "Dimensioni del foglio di lamiera disponibile."))):
            lbl = ttk.Label(fc, text=label)
            lbl.grid(row=row, column=0, sticky="w")
            ent = ttk.Entry(fc, textvariable=var, width=6, justify="right")
            ent.grid(row=row, column=1, padx=6, pady=2)
            ttk.Label(fc, text="mm", style="Unit.TLabel").grid(row=row, column=2, sticky="w")
            ToolTip(lbl, tip)
            ToolTip(ent, tip)
            var.trace_add("write", lambda *a: self._generate_flat_patterns_from_segments(self._last_segments))
        chk = ttk.Checkbutton(fc, text="Giunzioni sfalsate di 180\u00b0 (pezzi alterni)", variable=self.var_stagger,
                              command=lambda: self._generate_flat_patterns_from_segments(self._last_segments))
        chk.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ToolTip(chk, "Ruota la linea di giunzione di mezzo giro sui pezzi pari, cos\u00ec le saldature longitudinali "
                     "non si allineano tutte sullo stesso lato. Nei pezzi con curva la giunzione passa dal lato "
                     "interno a quello esterno della curva e la sagoma cambia di conseguenza.")
        self.lbl_build_status = ttk.Label(fc, text="", style="Info.TLabel", wraplength=250)
        self.lbl_build_status.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))

        self.pattern_export_buttons = []
        for text, command, style in (
                ("Stampa sagoma selezionata (PDF 1:1)", self.export_pdf_1to1, "Primary.TButton"),
                ("Esporta sagoma selezionata (.dxf)", self.export_selected_dxf, "TButton"),
                ("Esporta tutte le sagome (.dxf)", self.export_dxf, "Success.TButton")):
            button = ttk.Button(left, text=text, command=command, style=style, state=tk.DISABLED)
            button.pack(fill=tk.X, pady=3)
            self.pattern_export_buttons.append(button)

        self.canvas_pattern = tk.Canvas(right, bg="#ffffff", highlightthickness=1, highlightbackground="#CFD8DC")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind("<Configure>", lambda e: self._redraw_selected_pattern())

    @staticmethod
    def _mm_var(var, lo, hi, default):
        """(valore, errore): un testo non numerico non diventa piu' 0 in silenzio."""
        txt = var.get().strip().replace(",", ".")
        if not txt:
            return default, None
        try:
            v = float(txt)
        except ValueError:
            return default, f"'{var.get()}' non \u00e8 un numero"
        if not math.isfinite(v) or not lo <= v <= hi:
            return default, f"Il valore deve essere finito e compreso tra {lo:g} e {hi:g}"
        return v, None

    @staticmethod
    def _sheet_fit(poly, sheet_w, sheet_h):
        """Cerca una rotazione con cui il pezzo entra nel foglio; restituisce (entra, angolo, bw, bh)."""
        best = None
        for k in range(36):
            a = math.radians(k * 5.0)
            ca, sa = math.cos(a), math.sin(a)
            xs = [x * ca - y * sa for x, y in poly]
            ys = [x * sa + y * ca for x, y in poly]
            bw, bh = max(xs) - min(xs), max(ys) - min(ys)
            fits = (bw <= sheet_w and bh <= sheet_h) or (bw <= sheet_h and bh <= sheet_w)
            score = (not fits, bw * bh)
            if best is None or score < best[0]:
                best = (score, fits, k * 5.0, bw, bh)
        return best[1:]

    def _generate_flat_patterns_from_segments(self, segments):
        if self._loading_state:
            return
        self._last_segments = segments
        previous = self._selected_pattern()
        previous_key = previous["key"] if previous else None
        self._invalidate_patterns("")
        weld, e1 = self._mm_var(self.var_weld, 0.0, 5.0, 0.0)
        tab, e2 = self._mm_var(self.var_tab, 0.0, 30.0, 0.0)
        sheet_w, e3 = self._mm_var(self.var_sheet_w, 100.0, 10000.0, 1000.0)
        sheet_h, e4 = self._mm_var(self.var_sheet_h, 100.0, 10000.0, 2000.0)
        thickness, e5 = self._mm_var(self.var_thickness, 0.1, 5.0, 1.0)
        errs = [f"{n}: {e}" for n, e in (("Ritiro saldatura", e1), ("Linguetta", e2), ("Foglio larghezza", e3),
                                         ("Foglio altezza", e4), ("Spessore", e5)) if e]
        if errs:
            self._invalidate_patterns("\n".join(errs))
            return
        stagger = self.var_stagger.get()

        counts = {}
        n_seg = len(segments)
        n_out, area_tot = 0, 0.0
        for i, seg in enumerate(segments):
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            r1, r2, nominal = seg["r1"], seg["r2"], seg["seg_len"]
            start, end = seg["miter_start"], seg["miter_end"]
            taper = (r2 - r1) / nominal
            if abs(taper) > 1e-10 and (abs(start) > 1e-10 or abs(end) > 1e-10):
                self._invalidate_patterns("Curve coniche non sviluppabili con giunti coincidenti: "
                                          "usa coni diritti e raccordi cilindrici per la curva.")
                return
            w_start = weld / 2.0 if i > 0 else 0.0
            w_end = weld / 2.0 if i < n_seg - 1 else 0.0
            axial = nominal + w_start + w_end
            id_r1, id_r2 = r1 - taper * w_start, r2 + taper * w_end
            neutral_offset = thickness * math.sqrt(1.0 + taper * taper) / 2.0
            r1, r2 = id_r1 + neutral_offset, id_r2 + neutral_offset
            diff_r = abs(r2 - r1)
            if min(id_r1, id_r2) <= 0 or (diff_r < 1e-10 and
                    axial <= r1 * abs(math.tan(end) - math.tan(start))):
                self._invalidate_patterns("Tagli sovrapposti o vertice attraversato: aumenta la lunghezza del pezzo.")
                return
            label = SECTION_LABELS.get(name, name.replace("Belly Start Bevel", "Raccordo iniziale pancia")
                                       .replace("Belly End Bevel", "Raccordo finale pancia"))
            pat = {"num": i + 1, "section": label, "name": f"{label} - pezzo {counts[name]}",
                   "key": (name, counts[name]), "r1": r1, "r2": r2, "id_r1": id_r1, "id_r2": id_r2,
                   "thickness": thickness, "miter_start": start, "miter_end": end,
                   "axial_len": axial, "axial_nominal": nominal,
                   "weld": weld, "weld_start": w_start, "weld_end": w_end, "tab": tab,
                   "seam_rot": math.pi if stagger and i % 2 else 0.0, "stagger": stagger,
                   "is_cylinder": diff_r < 1e-10}
            if pat["is_cylinder"]:
                pat.update({"seg_len": axial, "R_inner": 0.0, "R_outer": axial, "angle_deg": 0.0})
            else:
                slant = math.hypot(axial, diff_r)
                pat.update({
                    "seg_len": slant,
                    "r_small": min(r1, r2), "r_big": max(r1, r2),
                    "R_inner": slant * min(r1, r2) / diff_r,
                    "R_outer": slant * max(r1, r2) / diff_r,
                    "sin_half": diff_r / slant,
                    "angle_deg": 360.0 * diff_r / slant,
                })
            poly, _ = cut_outline(pat, tab, num_pts=40)
            fits, rot, bw, bh = self._sheet_fit(poly, sheet_w, sheet_h)
            area = abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]))) / 2.0
            pat.update({"fits": fits, "fit_rot": rot, "bbox": (bw, bh), "area_mm2": area,
                        "sheet": (sheet_w, sheet_h)})
            n_out += not fits
            area_tot += area
            self.flat_patterns.append(pat)
            self.lst_pieces.insert(tk.END, ("\u26a0 " if not fits else "   ") + f"#{pat['num']:02d} {pat['name']}")
            if not fits:
                self.lst_pieces.itemconfig(tk.END, foreground="#C62828")

        if self.flat_patterns:
            txt = (f"{len(self.flat_patterns)} pezzi \u00b7 superficie sagome {area_tot / 1e6:.3f} m\u00b2 "
                   f"(foglio {sheet_w:.0f}\u00d7{sheet_h:.0f} = {sheet_w * sheet_h / 1e6:.2f} m\u00b2: servono almeno "
                   f"{max(1, math.ceil(area_tot / (sheet_w * sheet_h)))} fogli, stima per area senza nesting)")
            if n_out:
                txt += f"\n\u26a0 {n_out} pezzi non entrano nel foglio nemmeno ruotati"
            self.lbl_build_status.config(text=txt, foreground="#C62828" if n_out else "#607D8B")
        else:
            self.lbl_build_status.config(text="")

        if self.flat_patterns:
            self.pattern_export_buttons[2].config(state=tk.NORMAL)
            idx = next((i for i, pat in enumerate(self.flat_patterns) if pat["key"] == previous_key),
                       None if previous_key else 0)
            if idx is not None:
                self.lst_pieces.selection_set(idx)
            self._redraw_selected_pattern()

    def _selected_pattern(self):
        sel = self.lst_pieces.curselection()
        if not sel or not self.flat_patterns:
            return None
        return self.flat_patterns[sel[0]]

    def _redraw_selected_pattern(self):
        pat = self._selected_pattern()
        c = self.canvas_pattern
        c.delete("all")
        for button in self.pattern_export_buttons[:2]:
            button.config(state=tk.NORMAL if pat is not None else tk.DISABLED)
        if pat is None:
            return
        w = c.winfo_width() or 700
        h = c.winfo_height() or 550

        poly, fold = cut_outline(pat, pat.get("tab", 0.0))
        min_x, max_x = min(p[0] for p in poly), max(p[0] for p in poly)
        min_y, max_y = min(p[1] for p in poly), max(p[1] for p in poly)
        range_x, range_y = max(10.0, max_x - min_x), max(10.0, max_y - min_y)
        pad_top, pad = 130, 40
        scale = min((w - 2 * pad) / range_x, (h - pad_top - pad) / range_y)
        ox = pad + (w - 2 * pad - range_x * scale) / 2.0 - min_x * scale
        oy = pad_top + (h - pad_top - pad - range_y * scale) / 2.0 - min_y * scale
        flat = [v for x, y in poly for v in (x * scale + ox, y * scale + oy)]

        if pat["is_cylinder"]:
            c.create_polygon(flat, outline="#1A73E8", fill="#E8F0FE", width=2)
        else:
            c.create_polygon(flat, fill="#FEFBE9", outline="#6D4C41", width=2)
        if fold:
            c.create_line(*[v for x, y in fold for v in (x * scale + ox, y * scale + oy)], fill="#C62828",
                          dash=(6, 3), width=1.5)
        c.create_text(20, 14, text=f"#{pat['num']:02d}  {pat['name']}", anchor="nw", font=("Segoe UI", 11, "bold"),
                      fill="#C62828" if not pat.get("fits", True) else "#1565C0")
        c.create_text(20, 40, text="\n".join(pattern_notes(pat)), anchor="nw", font=("Segoe UI", 9), fill="#37474F")

    def _create_dxf_doc(self):
        doc = ezdxf.new("R2010", setup=True)
        doc.header["$MEASUREMENT"] = 1
        doc.header["$INSUNITS"] = 4
        doc.layers.add("TAGLIO", color=7)
        doc.layers.add("PIEGA", color=1, linetype="DASHED")
        doc.layers.add("TESTO", color=3)
        return doc

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x, offset_y=0.0):
        """Disegna il pezzo con l'angolo in alto a sinistra in (offset_x, offset_y); restituisce (larghezza, altezza)."""
        poly, fold = cut_outline(pat, pat.get("tab", 0.0), num_pts=100)
        min_x, max_x = min(p[0] for p in poly), max(p[0] for p in poly)
        min_y, max_y = min(p[1] for p in poly), max(p[1] for p in poly)

        def tr(p):
            return (offset_x + p[0] - min_x, offset_y - (p[1] - min_y))

        ents = [msp.add_lwpolyline([tr(p) for p in poly], close=True, dxfattribs={"layer": "TAGLIO"})]
        if fold:
            ents.append(msp.add_line(tr(fold[0]), tr(fold[1]), dxfattribs={"layer": "PIEGA"}))
        # numero d'ordine di montaggio ben visibile al centro della sagoma
        gx = sum(p[0] for p in poly) / len(poly)
        gy = sum(p[1] for p in poly) / len(poly)
        ents.append(msp.add_text(f"#{pat['num']:02d}", dxfattribs={
            "layer": "TESTO", "height": 8.0}).set_placement(tr((gx, gy)), align=TextEntityAlignment.MIDDLE_CENTER))
        lines = [f"#{pat['num']:02d}  {pat['name']}"] + pattern_notes(pat)
        y_txt = offset_y - (max_y - min_y) - 10.0
        for i, line in enumerate(lines):
            ents.append(msp.add_text(line, dxfattribs={"layer": "TESTO", "height": 4.0 if i == 0 else 2.5,
                                                       "insert": (offset_x, y_txt - i * 5.0)}))
        grp = msp.doc.groups.new(f"PEZZO_{pat['num']:02d}")
        grp.extend(ents)
        text_w = max(len(s) for s in lines[1:]) * 2.5 * 0.6 if len(lines) > 1 else 0.0
        return max(max_x - min_x, text_w), (max_y - min_y) + 10.0 + len(lines) * 5.0

    def export_selected_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Libreria mancante", "Installa ezdxf con: pip install ezdxf")
            return
        pat = self._selected_pattern()
        if pat is None:
            return
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF", "*.dxf")],
                                                initialfile=f"{pat['num']:02d}_{pat['name'].replace(' ', '_')}.dxf")
        if not filepath:
            return
        doc = self._create_dxf_doc()
        self._add_pattern_to_dxf_space(doc.modelspace(), pat, 0)
        doc.saveas(filepath)
        messagebox.showinfo("Esportazione DXF", f"File salvato:\n{filepath}")

    def export_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Libreria mancante", "Installa ezdxf con: pip install ezdxf")
            return
        if not self.flat_patterns:
            return
        name = (self.project_data or {}).get("project_name", "scarico")
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF", "*.dxf")],
                                                initialfile=f"{name}_sagome.dxf")
        if not filepath:
            return
        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        # una riga per sezione, pezzi in ordine di montaggio da sinistra a destra (dalla flangia)
        rows = []
        for pat in self.flat_patterns:
            if not rows or rows[-1][0] != pat["section"]:
                rows.append((pat["section"], []))
            rows[-1][1].append(pat)
        offset_y = 0.0
        for title, pats in rows:
            msp.add_text(f"{title} ({len(pats)} pezzi, #{pats[0]['num']:02d}-#{pats[-1]['num']:02d})",
                         dxfattribs={"layer": "TESTO", "height": 6.0, "insert": (0.0, offset_y + 6.0)})
            offset_x, row_h = 0.0, 0.0
            for pat in pats:
                pw, ph = self._add_pattern_to_dxf_space(msp, pat, offset_x, offset_y)
                offset_x += pw + 30.0
                row_h = max(row_h, ph)
            offset_y -= row_h + 40.0
        doc.saveas(filepath)
        messagebox.showinfo("Esportazione DXF", f"Tutte le sagome esportate in:\n{filepath}\n\n"
                                                f"Una riga per sezione, pezzi numerati #01-#{len(self.flat_patterns):02d} "
                                                "in ordine di montaggio dalla flangia; ogni pezzo \u00e8 un gruppo CAD.")

    def export_pdf_1to1(self):
        if not HAS_REPORTLAB:
            messagebox.showerror("Libreria mancante", "Installa reportlab con: pip install reportlab")
            return
        pat = self._selected_pattern()
        if pat is None:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
            initialfile=f"{pat['num']:02d}_{pat['name'].replace(' ', '_')}_1a1.pdf")
        if not filepath:
            return

        def txt(s):
            return s.replace("\u2192", "->").replace("\u26a0", "!").replace("\u2013", "-")

        mm = 2.83464567
        m_side, m_top, m_bot, ov = 10.0, 30.0, 16.0, 10.0
        poly, fold = cut_outline(pat, pat.get("tab", 0.0), num_pts=200)
        x0c, x1c = min(p[0] for p in poly) - 5.0, max(p[0] for p in poly) + 5.0
        y0c, y1c = min(p[1] for p in poly) - 5.0, max(p[1] for p in poly) + 5.0
        cw, chh = x1c - x0c, y1c - y0c

        # una pagina A4 se ci sta (verticale o orizzontale), altrimenti affiancamento A4 con sovrapposizione
        best = None
        for page in (A4, landscape(A4)):
            rw, rh = page[0] / mm - 2 * m_side, page[1] / mm - m_top - m_bot
            if cw <= rw and chh <= rh:
                cols = rows = 1
            else:
                cols = max(1, math.ceil((cw - ov) / (rw - ov)))
                rows = max(1, math.ceil((chh - ov) / (rh - ov)))
            if best is None or cols * rows < best[1] * best[2]:
                best = (page, cols, rows, rw, rh)
        page, cols, rows, rw, rh = best
        tiled = cols * rows > 1
        pw_mm, ph_mm = page[0] / mm, page[1] / mm
        step_w, step_h = rw - ov, rh - ov
        if tiled:
            org = [[(x0c + ci * step_w, y0c + ri * step_h) for ci in range(cols)] for ri in range(rows)]
        else:
            org = [[(x0c - (rw - cw) / 2.0, y0c - (rh - chh) / 2.0)]]

        marks = []
        if tiled:
            fr = (0.2, 0.5, 0.8)
            for ci in range(1, cols):
                xm = x0c + ci * step_w + ov / 2.0
                marks += [(xm, y0c + ri * step_h + rh * f) for ri in range(rows) for f in fr]
            for ri in range(1, rows):
                ym = y0c + ri * step_h + ov / 2.0
                marks += [(x0c + ci * step_w + rw * f, ym) for ci in range(cols) for f in fr]

        c = pdf_canvas.Canvas(filepath, pagesize=page)
        n_page = 0
        for ri in range(rows):
            for ci in range(cols):
                n_page += 1
                tx, ty = org[ri][ci]

                def P(x, y, tx=tx, ty=ty):
                    return (m_side + x - tx) * mm, (ph_mm - m_top - (y - ty)) * mm

                c.setFont("Helvetica-Bold", 11)
                head = f"Sagoma 2T - scala 1:1 - #{pat['num']:02d} {pat['name']}"
                c.drawString(m_side * mm, (ph_mm - 9) * mm, txt(head))
                if tiled:
                    c.setFont("Helvetica-Bold", 10)
                    c.drawRightString((pw_mm - m_side) * mm, (ph_mm - 9) * mm,
                                      f"foglio {n_page}/{cols * rows} (riga {ri + 1}, col. {ci + 1})")
                c.setFont("Helvetica", 7)
                info = pattern_notes(pat) if n_page == 1 else []
                if tiled:
                    info = info + [f"Ritaglia i margini e sovrapponi i fogli di {ov:.0f} mm facendo coincidere le "
                                   "croci di registro; il bordo tratteggiato indica la zona di sovrapposizione."]
                for i, line in enumerate(info[:6]):
                    c.drawString(m_side * mm, (ph_mm - 13.5 - 2.9 * i) * mm, txt(line))

                c.setFont("Helvetica", 8)
                c.line(m_side * mm, 8 * mm, (m_side + 50) * mm, 8 * mm)
                c.line(m_side * mm, 6 * mm, m_side * mm, 10 * mm)
                c.line((m_side + 50) * mm, 6 * mm, (m_side + 50) * mm, 10 * mm)
                c.drawString((m_side + 53) * mm, 7 * mm, "50 mm - verifica che la stampa sia al 100% (senza adattamento)")

                rx, ry = m_side * mm, m_bot * mm
                c.saveState()
                c.setStrokeColorRGB(0.75, 0.75, 0.75)
                c.setLineWidth(0.3)
                c.rect(rx, ry, rw * mm, rh * mm, stroke=1, fill=0)
                if tiled:
                    c.setDash(3, 2)
                    if ci < cols - 1:
                        c.line(rx + step_w * mm, ry, rx + step_w * mm, ry + rh * mm)
                    if ci > 0:
                        c.line(rx + ov * mm, ry, rx + ov * mm, ry + rh * mm)
                    if ri < rows - 1:
                        c.line(rx, ry + ov * mm, rx + rw * mm, ry + ov * mm)
                    if ri > 0:
                        c.line(rx, ry + step_h * mm, rx + rw * mm, ry + step_h * mm)
                    c.setDash()
                c.restoreState()

                c.saveState()
                clip = c.beginPath()
                clip.rect(rx, ry, rw * mm, rh * mm)
                c.clipPath(clip, stroke=0, fill=0)
                path = c.beginPath()
                for i, (x, y) in enumerate(poly):
                    px, py = P(x, y)
                    if i == 0:
                        path.moveTo(px, py)
                    else:
                        path.lineTo(px, py)
                path.close()
                c.setLineWidth(0.6)
                c.drawPath(path, stroke=1, fill=0)
                if fold:
                    c.setDash(4, 2)
                    c.line(*P(*fold[0]), *P(*fold[1]))
                    c.setDash()
                c.setLineWidth(0.3)
                for xm, ym in marks:
                    px, py = P(xm, ym)
                    c.line(px - 4 * mm, py, px + 4 * mm, py)
                    c.line(px, py - 4 * mm, px, py + 4 * mm)
                    c.circle(px, py, 1.6 * mm, stroke=1, fill=0)
                c.restoreState()
                c.showPage()
        c.save()

        msg = f"PDF in scala 1:1 generato:\n{filepath}"
        if tiled:
            msg += (f"\n\nLa sagoma non sta in un A4: \u00e8 stata divisa su {cols * rows} fogli A4 "
                    f"({rows} {'riga' if rows == 1 else 'righe'} \u00d7 {cols} "
                    f"{'colonna' if cols == 1 else 'colonne'}) con {ov:.0f} mm di sovrapposizione e croci di registro. "
                    "Stampa al 100% e controlla la barra da 50 mm su ogni foglio.")
        messagebox.showinfo("Esportazione PDF 1:1", msg)


# =====================================================================
#  APPLICAZIONE
# =====================================================================
def setup_styles(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 9))
    style.configure("TNotebook.Tab", padding=(14, 6), font=("Segoe UI", 10))
    style.configure("Section.TLabelframe", padding=8)
    style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"), foreground=ACCENT)
    style.configure("Unit.TLabel", foreground="#78909C")
    style.configure("Info.TLabel", foreground="#607D8B", font=("Segoe UI", 8))
    style.configure("Title.TLabel", font=("Segoe UI", 11, "bold"), foreground="#263238")
    style.configure("Treeview", rowheight=24)
    style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
    for name, bg, active in (("Primary", "#1E88E5", "#1565C0"), ("Success", "#43A047", "#2E7D32")):
        style.configure(f"{name}.TButton", background=bg, foreground="white", font=("Segoe UI", 10, "bold"),
                        padding=(10, 7), borderwidth=0)
        style.map(f"{name}.TButton", background=[("disabled", "#B0BEC5"), ("active", active)],
                  foreground=[("disabled", "#ECEFF1")])
    style.configure("TButton", padding=(10, 6))


class CombinedApp:
    def __init__(self, root):
        root.title("2T Exhaust Designer & 2D Pattern Studio Pro")
        root.geometry("1500x940")
        root.minsize(1280, 780)
        setup_styles(root)

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.tab1 = ttk.Frame(self.notebook)
        self.tab2 = ttk.Frame(self.notebook)
        self.notebook.add(self.tab1, text="1. Calcolo espansione")
        self.notebook.add(self.tab2, text="2. Sviluppo sagome ed esportazione")

        self.app2 = ExhaustPatternStudioApp(self.tab2)
        self.app1 = ExhaustCalculatorApp(self.tab1, self.app2)
        self.app2.set_app1_ref(self.app1)


def main():
    parser = argparse.ArgumentParser(description="Predimensionamento espansione 2T e sagome lamiera")
    parser.add_argument("--calc", nargs="?", const="", metavar="PROGETTO.json",
                        help="Calcola senza GUI: esempio predefinito oppure parametri/progetto JSON")
    parser.add_argument("--json", action="store_true", help="Stampa il progetto JSON invece del report")
    args = parser.parse_args()
    if args.json and args.calc is None:
        parser.error("--json richiede --calc")
    if args.calc is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        try:
            params = dict(DEFAULTS)
            if args.calc:
                with open(args.calc, encoding="utf-8-sig") as file:
                    payload = json.load(file)
                if not isinstance(payload, dict):
                    raise InputError("Il file JSON deve contenere un oggetto di parametri o un progetto.")
                values = payload.get("parameters", payload)
                if not isinstance(values, dict):
                    raise InputError("I parametri del progetto devono essere un oggetto JSON.")
                version = payload.get("version", 1) if "parameters" in payload else DATA_VERSION
                if type(version) is not int or not 1 <= version <= DATA_VERSION:
                    raise InputError("Versione progetto non supportata.")
                params = upgrade_params(values, version)
            data = compute_exhaust(params)
        except (InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            parser.exit(2, f"Errore: {error}\n")
        print(json.dumps(data, ensure_ascii=False, allow_nan=False) if args.json else format_report(data))
        return
    if tk is None:
        parser.error("Tkinter non disponibile: usa --calc per il solo calcolo.")
    root = tk.Tk()
    app = CombinedApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

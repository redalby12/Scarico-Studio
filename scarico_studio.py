#!/usr/bin/env python3
"""Scarico Studio 2T: interfaccia sul modello exhaust_model (corretto).
Richiede nella stessa cartella exhaust_model.py, motore_v19_perfect.py, diagramma_fasature.py."""
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import math
import exhaust_model as em
import sim1d
import curve
import officina
import progetto
import diagramma_fasature as fas
import json
import motore_v19_perfect as v19

INK, HOT, REF = "#16232E", "#B4461B", "#C77F00"
KPI = [("l_tuned", "Accordata", "mm", 0), ("l_build", "Dalla flangia", "mm", 0),
       ("belly_d", "Ø pancia", "mm", 1), ("stinger_d", "Ø spillo", "mm", 1),
       ("pipe_dp", "Contropressione", "bar", 3), ("peak", "Accordo", "giri", 0)]


ESSENTIAL = ("cc", "stroke", "rod_len", "ex_dur", "tr_dur", "target_rpm", "flange_d", "int_duct", "character")


def auto_mode(stroke, rpm):
    """Utilizzo scelto dalla velocità media del pistone (soglie pratiche, non una legge)."""
    speed = stroke * rpm / 30000
    for limit, name in zip((11, 14, 16, 18.5, 20.5, 22.5), em.MODES):
        if speed < limit:
            return name, speed
    return em.MODES[-1], speed


def value(data, key):
    return data["derived"]["band"]["rpm_peak"] if key == "peak" else data["derived"][key]


class App:
    def __init__(self, root):
        self.root, self.data, self.ref, self.job, self.stale = root, None, None, None, False
        self.vars = {}
        root.title("Scarico Studio 2T")
        root.geometry("1440x880")
        bar = ttk.Frame(root, padding=4)
        bar.pack(fill="x")
        for text, cmd in (("Apri progetto", self.open), ("Importa fasature", self.fasature),
                          ("Salva ed esporta", self.export), ("Fissa come riferimento", self.pin),
                          ("Togli riferimento", self.unpin)):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=2)
        self.big = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Diametri ×2", variable=self.big, command=self.draw).pack(side="left", padx=10)
        self.status = ttk.Label(root, padding=4, wraplength=1400)
        self.status.pack(side="bottom", fill="x")
        tabs = ttk.Notebook(root)
        tabs.pack(fill="both", expand=True)
        pane = ttk.PanedWindow(tabs, orient="horizontal")
        tabs.add(pane, text="1. Calcolo espansione")
        self.curve = curve.Panel(tabs, lambda: None if self.stale else self.data)
        tabs.add(self.curve, text="2. Curve e sagome")
        self.book = None
        self.ta = fas.TimeAreaPanel(tabs, lambda: self.book,
                                    lambda: self.data["timing"]["rpm"] if self.data else None)
        tabs.add(self.ta, text="3. Time-area (facoltativo)")
        self.shop = officina.Panel(tabs, lambda: None if self.stale else self.data, self.curve)
        tabs.add(self.shop, text="4. Silenziatore e officina")
        self.curve.extra = self.muffler
        self.build_form(pane)
        self.build_output(pane)
        self.compute()
        progetto.attach(self)

    def muffler(self):
        try:
            return self.shop.current()[1]
        except (ValueError, AttributeError):
            return None

    def say(self, text, color=INK):
        self.status.config(text=text, foreground=color)

    def build_form(self, pane):
        outer = ttk.Frame(pane)
        pane.add(outer)
        c = tk.Canvas(outer, width=390, highlightthickness=0)
        sb = ttk.Scrollbar(outer, command=c.yview)
        form = ttk.Frame(c, padding=6)
        c.create_window(0, 0, window=form, anchor="nw")
        form.bind("<Configure>", lambda e: c.config(scrollregion=c.bbox("all"), width=e.width))
        c.config(yscrollcommand=sb.set)
        c.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for seq, step in (("<Button-4>", -3), ("<Button-5>", 3)):
            outer.bind_all(seq, lambda e, s=step: str(e.widget).startswith(str(outer)) and c.yview_scroll(s, "units"))
        outer.bind_all("<MouseWheel>", lambda e: str(e.widget).startswith(str(outer))
                       and c.yview_scroll(-e.delta // 120, "units"))
        self.quick, self.note = tk.BooleanVar(), ""
        ttk.Checkbutton(form, text="Modalità rapida (solo dati essenziali)", variable=self.quick,
                        command=self.toggle_quick).grid(row=0, columnspan=2, sticky="w")
        self.rows, self.titles = {}, []
        row = 1
        for group, title in em.GROUPS:
            head = ttk.Label(form, text=title, font=("TkDefaultFont", 11, "bold"))
            head.grid(row=row, columnspan=2, sticky="w", pady=(10, 4))
            self.titles.append(head)
            row += 1
            for p in (p for p in em.PARAM_SPECS if p.group == group):
                label = ttk.Label(form, text=p.label)
                label.grid(row=row, column=0, sticky="w", pady=1)
                var = self.vars[p.key] = tk.StringVar(value=p.default)
                if p.kind == "combo":
                    w = ttk.Combobox(form, textvariable=var, values=p.choices, state="readonly", width=30)
                else:
                    w = ttk.Entry(form, textvariable=var, width=12)
                    for key, k in (("<Up>", 1), ("<Down>", -1), ("<Shift-Up>", 10), ("<Shift-Down>", -10)):
                        w.bind(key, lambda e, v=var, k=k: self.nudge(v, k))
                w.grid(row=row, column=1, sticky="w", padx=6)
                w.bind("<FocusIn>", lambda e, t=p.tip: self.say(t))
                var.trace_add("write", self.schedule)
                self.rows[p.key] = (label, w)
                row += 1
        self.quick_area = tk.StringVar()
        self.quick_widgets = (ttk.Label(form, text="Area luce scarico (facoltativa)"),
                              ttk.Entry(form, textvariable=self.quick_area, width=12))
        for col, widget in enumerate(self.quick_widgets):
            widget.grid(row=row, column=col, sticky="w", padx=(0, 6))
            widget.grid_remove()
        self.quick_area.trace_add("write", self.schedule)

    def toggle_quick(self):
        quick = self.quick.get()
        for key, widgets in self.rows.items():
            for w in widgets:
                w.grid_remove() if quick and key not in ESSENTIAL else w.grid()
        for w in self.titles[1:]:
            w.grid_remove() if quick else w.grid()
        for w in self.quick_widgets:
            w.grid() if quick else w.grid_remove()
        self.schedule()

    def nudge(self, var, k):
        text = var.get().replace(",", ".")
        try:
            number = float(text)
        except ValueError:
            return "break"
        step = 0.1 if "." in text else 1
        var.set(f"{number + k * step:.{1 if step < 1 else 0}f}")
        return "break"

    def build_output(self, pane):
        right = ttk.Frame(pane, padding=6)
        pane.add(right, weight=1)
        kpis = ttk.Frame(right)
        kpis.pack(fill="x")
        self.kpi = {}
        for i, (key, title, _, _) in enumerate(KPI):
            box = ttk.Frame(kpis)
            box.grid(row=0, column=i, sticky="w", padx=10)
            kpis.columnconfigure(i, weight=1)
            ttk.Label(box, text=title).pack(anchor="w")
            big = ttk.Label(box, font=("TkDefaultFont", 18, "bold"), foreground=INK)
            big.pack(anchor="w")
            delta = ttk.Label(box, foreground=REF)
            delta.pack(anchor="w")
            self.kpi[key] = (big, delta)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="Ritocchi mm (+ allunga):").pack(side="left")
        self.trim = {}
        for name in ("Collettore", "Diffusore", "Pancia", "Controcono", "Spillo"):
            ttk.Label(row, text=name).pack(side="left", padx=(10, 2))
            var = self.trim[name] = tk.StringVar(value="0")
            box = ttk.Entry(row, textvariable=var, width=5)
            box.pack(side="left")
            for key, k in (("<Up>", 1), ("<Down>", -1), ("<Shift-Up>", 10), ("<Shift-Down>", -10)):
                box.bind(key, lambda e, v=var, k=k: self.nudge(v, k))
            var.trace_add("write", self.schedule)
        ttk.Button(row, text="Azzera", command=lambda: [v.set("0") for v in self.trim.values()]).pack(
            side="left", padx=10)
        self.view = tk.Canvas(right, bg="white", height=230, highlightthickness=0)
        self.view.pack(fill="both", expand=True, pady=6)
        self.view.bind("<Configure>", lambda e: self.draw())
        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        cols = ("Sezione", "L mm", "Δ L rif.", "Ø in", "Ø out", "°/lato", "T in °C", "T out °C")
        self.table = ttk.Treeview(nb, columns=cols, show="headings", height=9)
        for col in cols:
            self.table.heading(col, text=col)
            self.table.column(col, width=100, anchor="center")
        self.notes = tk.Text(nb, wrap="word", height=10)
        flat = ttk.Frame(nb)
        top = ttk.Frame(flat)
        top.pack(fill="x")
        ttk.Label(top, text="Spessore lamiera (mm)").pack(side="left")
        self.thick = tk.StringVar(value="0.8")
        ttk.Entry(top, textvariable=self.thick, width=5).pack(side="left", padx=4)
        self.thick.trace_add("write", lambda *a: self.draw_flat())
        self.flat = tk.Canvas(flat, bg="white", height=230, highlightthickness=0)
        self.flat.pack(fill="both", expand=True)
        self.flat.bind("<Configure>", lambda e: self.draw_flat())
        for tab, title in ((self.table, "Sezioni"), (self.notes, "Verifiche")):
            nb.add(tab, text=title)
        self.onde = sim1d.Panel(nb, lambda: None if self.stale else self.data)
        nb.add(self.onde, text="Onde 1D")
        self.onde.get_book = lambda: self.book
        self.onde.hooks = (lambda: em.compute_exhaust(self.params()), self.apply_trim, self.set_trim,
                           self.get_trim)

    def params(self):
        values = {k: v.get().strip() for k, v in self.vars.items()}
        self.note = ""
        if not self.quick.get():
            return values
        full = dict(em.DEFAULTS, **{k: values[k] for k in ESSENTIAL})
        try:
            stroke, rpm, flange = (float(full[k].replace(",", ".")) for k in ("stroke", "target_rpm", "flange_d"))
        except ValueError:
            return full
        given = self.quick_area.get().strip() or (values["ex_area"] if self.book else "")
        area = given or f"{math.pi * flange ** 2 / 4 / 1.15:.0f}"
        mode, speed = auto_mode(stroke, rpm)
        full.update(ex_area=area, mode=mode)
        self.note = (f"Modalità rapida: area scarico {area} mm² ({'inserita' if given else 'stimata dalla flangia'}), "
                     f"utilizzo «{mode}» (pistone {speed:.1f} m/s).")
        return full

    def schedule(self, *_):
        if self.job:
            self.root.after_cancel(self.job)
        self.job = self.root.after(400, self.compute)

    def compute(self):
        self.job = None
        try:
            self.data = self.apply_trim(em.compute_exhaust(self.params()))
        except ValueError as e:
            self.stale = True
            self.say(f"Non calcolabile: {e} Resta visibile l'ultimo risultato valido.", HOT)
            self.draw()
            self.onde.draw()
            return
        self.stale = False
        self.say(self.note or "Aggiornato. Nei campi numerici usa le frecce su/giù (con Maiusc ×10).")
        self.refresh()

    def get_trim(self):
        try:
            return {k: float(v.get().replace(",", ".") or 0) for k, v in self.trim.items()}
        except ValueError:
            raise ValueError("Ritocco non numerico.")

    def set_trim(self, values):
        for k, var in self.trim.items():
            var.set(f"{values[k]:g}")

    def apply_trim(self, data, d=None):
        d = self.get_trim() if d is None else d
        if not any(d.values()):
            return data
        groups = {"Collettore": ["Header"], "Pancia": ["Belly"], "Controcono": ["Baffle"], "Spillo": ["Stinger"],
                  "Diffusore": ["Header Trans", "Diffuser A", "Diffuser B", "Diffuser C"]}
        sec = {s["name"]: s for s in data["sections"]}
        for group, names in groups.items():
            total = sum(sec[n]["len"] for n in names)
            for n in names:
                s = sec[n]
                s["len"] += d[group] * s["len"] / total
                if s["len"] < 5:
                    raise ValueError(f"{group}: con questo ritocco diventa troppo corto.")
                s["angle"] = em.section_angle(s["d1"], s["d2"], s["len"])
        x, cone = data["derived"], sec["Baffle"]
        shift = (d["Collettore"] + d["Diffusore"] + d["Pancia"]
                 + d["Controcono"] * em.cone_reflection_frac(cone["d1"], cone["d2"]))
        x["band"]["rpm_peak"] *= x["l_tuned"] / (x["l_tuned"] + shift)
        x["l_tuned"] += shift
        x["l_build"] += shift
        x["total_len"] += sum(d.values())
        data["warnings"].insert(0, ("warn", "Lunghezze ritoccate a mano: le altre verifiche si riferiscono "
                                            "al tubo calcolato. «Accordo» è una stima."))
        return data

    def refresh(self):
        for key, _, unit, dec in KPI:
            big, delta = self.kpi[key]
            now = value(self.data, key)
            big.config(text=f"{now:.{dec}f} {unit}")
            delta.config(text=f"{now - value(self.ref, key):+.{dec}f} dal riferimento" if self.ref else "")
        self.table.delete(*self.table.get_children())
        old = {s["name"]: s["len"] for s in self.ref["sections"]} if self.ref else {}
        for s in self.data["sections"]:
            diff = f"{s['len'] - old[s['name']]:+.1f}" if s["name"] in old else ""
            self.table.insert("", "end", values=(em.SECTION_LABELS[s["name"]], f"{s['len']:.1f}", diff,
                              f"{s['d1']:.1f}", f"{s['d2']:.1f}", f"{s['angle']:.2f}",
                              f"{s['temp_in_c']:.0f}", f"{s['temp_out_c']:.0f}"))
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", "\n\n".join(("⚠ " if lv == "warn" else "• ") + t
                          for lv, t in sorted(self.data["warnings"], key=lambda w: w[0] != "warn")))
        self.draw()
        self.draw_flat()
        self.onde.draw()
        self.curve.refresh()
        self.ta.refresh()
        self.shop.refresh()

    def draw(self):
        c = self.view
        c.delete("all")
        if not self.data:
            return
        W, H = max(c.winfo_width(), 900), max(c.winfo_height(), 220)
        sets = [d for d in (self.data, self.ref) if d]
        length = max(d["derived"]["int_duct"] + d["derived"]["total_len"] for d in sets)
        dmax = max(d["derived"]["belly_d"] for d in sets)
        k = 2 if self.big.get() else 1
        sc = min((W - 80) / length, (H - 130) / (dmax * k))
        cy = H / 2

        def outline(data, i, s, x):
            a, b = 40 + x * sc, 40 + (x + s["len"]) * sc
            r1, r2 = s["d1"] * sc * k / 2, s["d2"] * sc * k / 2
            return a, b, r1, r2, (a, cy - r1, b, cy - r2, b, cy + r2, a, cy + r1)

        x = self.data["derived"]["int_duct"]
        flange = self.data["derived"]["flange_d"] * sc * k / 2
        c.create_rectangle(40, cy - flange, 40 + x * sc, cy + flange, dash=(4, 3), outline="#6B7A86")
        c.create_text(40, cy + flange + 14, text="condotto nel cilindro", anchor="w", fill="#6B7A86")
        temps = [s["temp_in_c"] for s in self.data["sections"]]
        lo, hi = min(temps), max(temps)
        for i, s in enumerate(self.data["sections"]):
            a, b, r1, r2, pts = outline(self.data, i, s, x)
            f = (s["temp_in_c"] - lo) / max(hi - lo, 1)
            color = "#%02x%02x%02x" % (int(175 + 65 * f), int(198 - 30 * f), int(215 - 85 * f))
            item = c.create_polygon(pts, fill=color, outline=INK, width=1.5)
            info = (f"{em.SECTION_LABELS[s['name']]}: L {s['len']:.1f} mm, Ø {s['d1']:.1f} → {s['d2']:.1f}, "
                    f"{s['angle']:.2f}° per lato, {s['temp_in_c']:.0f} °C")
            c.tag_bind(item, "<Enter>", lambda e, t=info: self.say(t))
            low = cy + dmax * sc * k / 2 + 16 + (i % 3) * 15
            c.create_line(a, cy + r1, a, low, fill="#C5CDD3")
            c.create_text((a + b) / 2, low, text=f"{s['len']:.0f}", fill=INK)
            c.create_text(a, cy - r1 - 10 - (i % 2) * 14, text=f"Ø{s['d1']:.1f}", fill=INK)
            x += s["len"]
        c.create_text(40 + x * sc, cy - r2 - 10, text=f"Ø{s['d2']:.1f}", fill=INK)
        if self.ref:
            x = self.ref["derived"]["int_duct"]
            for i, s in enumerate(self.ref["sections"]):
                c.create_polygon(outline(self.ref, i, s, x)[4], fill="", outline=REF, dash=(6, 4), width=2)
                x += s["len"]
        xr = 40 + self.data["derived"]["l_tuned"] * sc
        c.create_line(xr, 30, xr, H - 25, fill=HOT, dash=(2, 3))
        c.create_text(xr, 18, text="riflessione controcono", fill=HOT)
        c.create_text(40, 18, anchor="w", fill=INK, text="Quote in mm. Colore: temperatura del gas.")
        if self.stale:
            c.create_text(W / 2, 45, text="Disegno non aggiornato ai dati inseriti", fill=HOT,
                          font=("TkDefaultFont", 13, "bold"))

    def draw_flat(self):
        c = self.flat
        c.delete("all")
        if not self.data:
            return
        try:
            t = float(self.thick.get().replace(",", "."))
        except ValueError:
            return
        W, H = max(c.winfo_width(), 800), max(c.winfo_height(), 220)
        pieces = [(s, v19._sviluppo_sezione(s["d1"] + t, s["d2"] + t, s["len"])) for s in self.data["sections"]]
        cw, ch = W / 4, H / 2
        sc = min(min((cw - 16) / w, (ch - 30) / h) for _, (_, w, h) in pieces)
        for i, (s, (pts, w, h)) in enumerate(pieces):
            ox, oy = (i % 4) * cw + 8, (i // 4) * ch + 24
            c.create_polygon([v for px, py in pts for v in (ox + px * sc, oy + py * sc)],
                             fill="#DCE6EE", outline=INK)
            c.create_text(ox, oy - 14, anchor="w",
                          text=f"{em.SECTION_LABELS[s['name']]}  foglio {w:.0f} × {h:.0f} mm")

    def pin(self):
        self.ref = self.data
        self.refresh()

    def unpin(self):
        self.ref = None
        self.refresh()

    def load(self, values):
        for k, v in values.items():
            if k in self.vars:
                self.vars[k].set(f"{v:.6g}" if isinstance(v, float) else str(v))

    def open(self):
        path = filedialog.askopenfilename(filetypes=[("Progetto JSON", "*.json")])
        if path:
            try:
                if self.quick.get():   # il progetto salvato ha gia' tutti i valori
                    self.quick.set(False)
                    self.toggle_quick()
                self.load(v19._load_params(path))
                with open(path, encoding="utf-8-sig") as fh:
                    saved = json.load(fh)
                self.curve.load(saved.get("curve", {}))
                for name, var in self.trim.items():
                    var.set(saved.get("ritocchi", {}).get(name, "0"))
            except (OSError, ValueError) as e:
                messagebox.showerror("Progetto non aperto", str(e))

    def fasature(self):
        path = filedialog.askopenfilename(filetypes=[("Fasature JSON", "*.json")])
        if path:
            try:
                self.load(v19.fasature_to_params(path, self.params())[0])
                self.book = fas.compute_project(fas.load_project(path))
                self.ta.refresh()
                self.onde.draw()
            except Exception as e:
                messagebox.showerror("Fasature non importate", str(e))

    def export(self):
        if self.job:
            self.root.after_cancel(self.job)
            self.compute()
        if not self.data or self.stale:
            messagebox.showerror("Esportazione", "Correggi prima i dati: il disegno non è aggiornato.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Progetto", "*.json")])
        if not path:
            return
        base = path[:-5] if path.endswith(".json") else path
        saved = dict(self.data, curve=self.curve.settings(),
                     ritocchi={k: v.get() for k, v in self.trim.items()})
        v19.export_json(saved, base + ".json")
        v19.export_txt(self.data, base + ".txt")
        v19.export_csv(self.data, base + ".csv")
        try:
            v19.export_dxf(self.data, base + ".dxf")
            self.say("Salvati JSON, TXT, CSV e DXF del profilo. Le sagome si salvano dalla scheda 2.")
        except v19.InputError as e:
            self.say(f"Salvati JSON, TXT e CSV. {e}", HOT)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()

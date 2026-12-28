"""Silenziatore, disposizione delle sagome sul foglio e scheda di stampa."""
import math
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import exhaust_model as em
import curve

PI, T = math.pi, 0.8   # spessore lamiera
FIELDS = (("core", "Ø interno tubo forato mm", ""), ("length", "Lunghezza corpo mm", "250"),
          ("wool", "Spessore lana di roccia mm", "25"), ("hole", "Ø foro mitraglia mm", "3.5"),
          ("open", "Superficie forata %", "25"), ("density", "Densità lana g/litro", "120"),
          ("tip", "Ø interno becco mm", ""), ("tip_len", "Lunghezza becco mm", "40"))


def silencer(stinger_d, v):
    core = v["core"] or round(stinger_d + 2, 1)
    tip = v["tip"] or round(stinger_d + 1, 1)
    L, d, ratio, margin = v["length"], v["hole"], v["open"] / 100, 15.0
    if not (10 <= core <= 80 and 80 <= L <= 800 and 5 <= v["wool"] <= 80 and 1.5 <= d <= 8
            and 0.05 <= ratio <= 0.5 and 5 <= tip <= 80 and 10 <= v["tip_len"] <= 200):
        raise ValueError("Controlla i valori del silenziatore: uno è fuori dai limiti.")
    around = PI * (core + T)
    cols = max(round(around / (d * math.sqrt(0.9069 / ratio))), 3)
    step = around / cols
    row = PI * d * d / 4 / (ratio * step)
    if math.hypot(step / 2, row) < d + 0.8:
        raise ValueError("Fori troppo fitti: riduci la superficie forata.")
    rows = int((L - 2 * margin) // row) + 1
    holes = [((i + 0.25 + 0.5 * (j % 2)) * step, margin + j * row, d / 2) for j in range(rows) for i in range(cols)]
    body = core + 2 * T + 2 * v["wool"]
    litres = PI / 4 * (body ** 2 - (core + 2 * T) ** 2) * L / 1e6
    return dict(core=core, tip=tip, body=body, L=L, tip_len=v["tip_len"], holes=holes, n=len(holes), cols=cols,
                rows=rows, step=step, row=row, d=d, litres=litres, grams=litres * v["density"],
                open=len(holes) * PI * d * d / 4 / (around * rows * row) * 100)


def silencer_items(s):
    rect = lambda w, h: [(0, 0), (w, 0), (w, h), (0, h)]
    disc = lambda D: [(D / 2 + D / 2 * math.cos(a), D / 2 + D / 2 * math.sin(a))
                      for a in (2 * PI * i / 72 for i in range(72))]
    outer = s["body"] + 2 * T
    return [(rect(PI * (s["core"] + T), s["L"]), [], "Tubo forato", s["holes"]),
            (rect(PI * (s["body"] + T), s["L"]), [], "Corpo silenziatore", []),
            (disc(outer), [], "Fondello entrata", [(outer / 2, outer / 2, (s["core"] + 2 * T) / 2)]),
            (disc(outer), [], "Fondello uscita", [(outer / 2, outer / 2, (s["tip"] + 2 * T) / 2)]),
            (rect(PI * (s["tip"] + T), s["tip_len"]), [], "Becco", [])]


def nest(items, W, H, gap=5.0):
    """Disposizione a ripiani; ritorna la lista dei fogli con i pezzi già posizionati."""
    ready = []
    for item in items:
        pts, marks, label = item[:3]
        holes = list(item[3]) if len(item) > 3 else []
        w, h = max(x for x, _ in pts), max(y for _, y in pts)
        if h > w:   # coricato: occupa ripiani più bassi
            turn = lambda q, w=w: (q[1], w - q[0])
            pts, marks = [turn(q) for q in pts], [(turn(a), turn(b)) for a, b in marks]
            holes = [(*turn((x, y)), r) for x, y, r in holes]
            w, h = h, w
        if w > W or h > H:
            raise ValueError(f"«{label}» ({w:.0f} × {h:.0f} mm) non entra nel foglio.")
        ready.append((h, w, pts, marks, label, holes))
    sheets, x, y, shelf = [[]], 0.0, 0.0, 0.0
    for h, w, pts, marks, label, holes in sorted(ready, key=lambda r: -r[0]):
        if x + w > W:
            x, y, shelf = 0.0, y + shelf + gap, 0.0
        if y + h > H:
            sheets.append([])
            x = y = shelf = 0.0
        move = lambda q: (q[0] + x, q[1] + y)
        sheets[-1].append(([move(q) for q in pts], [(move(a), move(b)) for a, b in marks], label,
                           [(cx + x, cy + y, r) for cx, cy, r in holes]))
        x, shelf = x + w + gap, max(shelf, h)
    return sheets


def report(path, data, s):
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import mm
    from reportlab.lib.pagesizes import A4, landscape
    c = canvas.Canvas(path, pagesize=landscape(A4))
    p, d, secs = data["parameters"], data["derived"], data["sections"]
    c.setFont("Helvetica-Bold", 13)
    c.drawString(12 * mm, 198 * mm, f"Scarico 2T - {data['project_name']}")
    c.setFont("Helvetica", 9)
    c.drawString(12 * mm, 191 * mm, f"Cilindrata {p['cc']:g} cc, scarico {p['ex_dur']:g}°, travasi {p['tr_dur']:g}°, "
                                    f"regime {p['target_rpm']:g} giri. Accordata {d['l_tuned']:.0f} mm, dalla flangia "
                                    f"{d['l_build']:.0f} mm. Diametri interni.")
    total = sum(q["len"] for q in secs)
    sc, x = min(270 / total, 45 / d["belly_d"]), 12.0
    for q in secs:
        a, b, r1, r2 = x, x + q["len"] * sc, q["d1"] * sc / 2, q["d2"] * sc / 2
        pts = [(a, 155 + r1), (b, 155 + r2), (b, 155 - r2), (a, 155 - r1)]
        for u, v in zip(pts, pts[1:] + pts[:1]):
            c.line(u[0] * mm, u[1] * mm, v[0] * mm, v[1] * mm)
        c.drawCentredString((a + b) / 2 * mm, 126 * mm, f"{q['len']:.0f}")
        c.drawCentredString(a * mm, (157 + r1) * mm, f"Ø{q['d1']:.0f}")
        x = b
    rows = [("Sezione", "Lunghezza", "Ø entrata", "Ø uscita", "°/lato")] + [
        (em.SECTION_LABELS[q["name"]], f"{q['len']:.1f}", f"{q['d1']:.1f}", f"{q['d2']:.1f}", f"{q['angle']:.2f}")
        for q in secs]
    for i, row in enumerate(rows):
        for col, text in zip((12, 70, 100, 130, 160), row):
            c.drawString(col * mm, (115 - 5.5 * i) * mm, text)
    lines = ["SILENZIATORE", f"Tubo forato Ø{s['core']:.1f}, corpo Ø{s['body']:.1f} x {s['L']:.0f} mm",
             f"{s['n']} fori Ø{s['d']:g}: {s['rows']} file da {s['cols']}, sfalsate",
             f"Lana di roccia {s['litres']:.2f} litri, circa {s['grams']:.0f} g",
             f"Becco Ø{s['tip']:.1f} x {s['tip_len']:.0f} mm"]
    for i, text in enumerate(lines):
        c.drawString(190 * mm, (115 - 6 * i) * mm, text)
    c.save()


class Panel(ttk.Frame):
    def __init__(self, master, get_data, pipe_panel):
        super().__init__(master, padding=8)
        self.get, self.pipe = get_data, pipe_panel
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        self.vars = {}
        extra = (("sheet_w", "Foglio lamiera: larghezza mm", "1000"), ("sheet_h", "Foglio lamiera: altezza mm", "500"))
        for row, (key, text, default) in enumerate(FIELDS + extra):
            ttk.Label(left, text=text).grid(row=row, column=0, sticky="w", pady=2)
            var = self.vars[key] = tk.StringVar(value=default)
            ttk.Entry(left, textvariable=var, width=8).grid(row=row, column=1, padx=6)
            var.trace_add("write", lambda *_: (self.refresh(), self.pipe.schedule()))
        ttk.Label(left, text="Ø vuoti = proposti dallo spillo").grid(row=10, columnspan=2, sticky="w")
        for row, (text, cmd) in enumerate((("Sagome silenziatore (DXF)", self.save_silencer),
                                           ("Tutte le sagome sul foglio (DXF)", self.save_sheets),
                                           ("Scheda di stampa (PDF)", self.save_report)), 11):
            ttk.Button(left, text=text, command=cmd).grid(row=row, columnspan=2, sticky="ew", pady=2)
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=12)
        self.out = ttk.Label(right, justify="left", wraplength=800)
        self.out.pack(fill="x")
        self.cv = tk.Canvas(right, bg="white", highlightthickness=0)
        self.cv.pack(fill="both", expand=True, pady=8)
        self.cv.bind("<Configure>", lambda e: self.refresh())

    def numbers(self):
        return {k: float(v.get().replace(",", ".") or 0) for k, v in self.vars.items()}

    def current(self):
        data = self.get()
        if data is None:
            raise ValueError("Correggi prima i dati nella scheda 1.")
        return data, silencer(data["derived"]["stinger_d"], self.numbers())

    def refresh(self):
        c = self.cv
        c.delete("all")
        try:
            data, s = self.current()
        except ValueError as e:
            self.out.config(text=str(e))
            return
        st = data["derived"]["stinger_d"]
        warn = [t for bad, t in ((s["core"] < st, "il tubo forato è più stretto dello spillo"),
                                 (s["tip"] < st, "il becco è più stretto dello spillo e alza la contropressione"),
                                 (s["open"] > 30, "oltre il 30% il tubo forato si comporta quasi come aperto")) if bad]
        self.out.config(text=(
            f"Tubo forato Ø{s['core']:.1f} mm (spillo Ø{st:.1f}), corpo Ø{s['body']:.1f} mm.\n"
            f"Mitraglia: {s['n']} fori Ø{s['d']:g} mm, {s['rows']} file da {s['cols']} sfalsate, passo "
            f"{s['step']:.1f} mm, fra le file {s['row']:.1f} mm (forato {s['open']:.0f}%).\n"
            f"Lana di roccia: {s['litres']:.2f} litri, circa {s['grams']:.0f} g. Becco Ø{s['tip']:.1f} × "
            f"{s['tip_len']:.0f} mm." + (" Attenzione: " + "; ".join(warn) + "." if warn else "")))
        W, H = max(c.winfo_width(), 500), max(c.winfo_height(), 250)
        sc = min((W - 80) / (s["L"] + s["tip_len"]), (H - 80) / s["body"])
        x0, x1, cy = 40, 40 + s["L"] * sc, H / 2
        half = lambda D: D * sc / 2
        c.create_rectangle(x0, cy - half(s["body"]), x1, cy + half(s["body"]), fill="#E9DFC8", width=2)
        c.create_rectangle(x0, cy - half(s["core"]), x1, cy + half(s["core"]), fill="white", dash=(4, 3))
        c.create_rectangle(x1, cy - half(s["tip"]), x1 + s["tip_len"] * sc, cy + half(s["tip"]), fill="#B9CBD9")
        c.create_text((x0 + x1) / 2, cy + half(s["body"]) + 14, text=f"{s['L']:.0f} mm")
        c.create_text((x0 + x1) / 2, cy - half(s["body"]) - 14, text=f"Ø{s['body']:.0f}  ·  lana di roccia")

    def ask(self, ext):
        return filedialog.asksaveasfilename(defaultextension=ext, filetypes=[(ext[1:].upper(), "*" + ext)])

    def guard(self, action):
        try:
            action()
        except (ValueError, OSError, ImportError) as e:
            messagebox.showerror("Officina", str(e))

    def save_silencer(self):
        def go():
            path = self.ask(".dxf")
            if path:
                curve.write_dxf(path, silencer_items(self.current()[1]))
        self.guard(go)

    def sheets(self):
        self.pipe.refresh()
        if self.pipe.error or not self.pipe.pieces:
            raise ValueError("Correggi prima le curve nella scheda 2.")
        v = self.numbers()
        items = [self.pipe.item(i) for i in range(len(self.pipe.pieces))] + silencer_items(self.current()[1])
        return nest(items, v["sheet_w"], v["sheet_h"])

    def save_sheets(self):
        def go():
            sheets = self.sheets()
            path = self.ask(".dxf")
            if not path:
                return
            names = []
            for i, sheet in enumerate(sheets, 1):
                name = path[:-4] + f"_foglio{i}.dxf"
                curve.write_dxf(name, sheet, placed=True)
                names.append(name)
            messagebox.showinfo("Officina", f"Salvati {len(names)} fogli:\n" + "\n".join(names))
        self.guard(go)

    def save_report(self):
        def go():
            data, s = self.current()
            path = self.ask(".pdf")
            if path:
                report(path, data, s)
        self.guard(go)

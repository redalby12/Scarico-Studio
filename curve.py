"""Curve 3D a spicchi e sagome. Si inclinano solo i giunti fra pezzi dello stesso cono (combaciano
esattamente); i passaggi fra segmenti restano dritti."""
import math
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
import exhaust_model as em

PI = math.pi
NAMES = list(em.DEFAULT_TARGET_LEN)


def add(a, b, k=1.0):
    return tuple(x + k * y for x, y in zip(a, b))


def mix(a, i, b, j):
    return tuple(i * x + j * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def rot(v, axis, ang):
    c, s = math.cos(ang), math.sin(ang)
    dot = sum(i * j for i, j in zip(v, axis))
    return add(add(mix(v, c, cross(axis, v), s), axis, dot * (1 - c)), v, 0)


def z_cut(phi, cut, r1, k):
    zc, tan, psi = cut
    c = math.cos(phi - psi)
    return (zc - r1 * tan * c) / (1 + k * tan * c)


def world(p, z, phi):
    w = phi - PI * p["par"]
    radial = mix(p["u"], math.cos(w), p["v"], math.sin(w))
    return add(add(p["O"], p["d"], z), radial, p["r1"] + p["k"] * z)


def ring(p, end, m):
    return [world(p, z_cut(f, p["cuts"][end], p["r1"], p["k"]), f) for f in (2 * PI * j / m for j in range(m + 1))]


def centre(p, end):
    cut = p["cuts"][end]
    a, b = (world(p, z_cut(f, cut, p["r1"], p["k"]), f) for f in (cut[2], cut[2] + PI))
    return mix(a, 0.5, b, 0.5)


em.SECTION_LABELS.update({"Raccordo in": "Raccordo pancia entrata", "Raccordo out": "Raccordo pancia uscita"})


def raccordi(sections, width):
    """Pezzo di raccordo (metà angolo) fra diffusore e pancia e fra pancia e controcono."""
    if width <= 0:
        return sections
    out = [dict(s) for s in sections]
    b = [s["name"] for s in out].index("Belly")
    diff, belly, baffle, half = out[b - 1], out[b], out[b + 1], width / 2
    if min(diff["len"], baffle["len"], belly["len"] / 2) < half + 5:
        raise ValueError("Raccordi pancia troppo larghi per queste lunghezze.")
    d_in = diff["d2"] - half * (diff["d2"] - diff["d1"]) / diff["len"]
    d_out = baffle["d1"] - half * (baffle["d1"] - baffle["d2"]) / baffle["len"]
    diff["len"], diff["d2"] = diff["len"] - half, d_in
    baffle["len"], baffle["d1"] = baffle["len"] - half, d_out
    belly["len"] -= width
    out.insert(b + 1, dict(name="Raccordo out", d1=belly["d2"], d2=d_out, len=width))
    out.insert(b, dict(name="Raccordo in", d1=d_in, d2=belly["d1"], len=width))
    return out


def square(u, d):
    """Terna (u, v, d) rimessa esattamente ortonormale: senza, l'errore cresce a ogni giunto."""
    d = tuple(x / math.sqrt(sum(y * y for y in d)) for x in d)
    u = add(u, d, -sum(x * y for x, y in zip(u, d)))
    u = tuple(x / math.sqrt(sum(y * y for y in u)) for x in u)
    return u, cross(d, u), d


def build(sections, cfg, joints=None):
    """cfg[segmento] = (lunghezza pezzo, curva°, direzione°). joints = [[angolo°, direzione°], ...] per ogni
    giunto, se si modella pezzo per pezzo. Direzione: 0 alto, 90 destra."""
    parts = []
    for s in sections:
        name, L, r1 = s["name"], s["len"], s["d1"] / 2
        label, k = em.SECTION_LABELS[name], (s["d2"] - s["d1"]) / 2 / L
        plen, bend, psi = cfg.get(name, (1000.0, 0.0, 0.0))
        if not 5 <= plen <= 2000 or not 0 <= bend <= 270:
            raise ValueError(f"{label}: pezzo fra 5 e 2000 mm, curva fra 0 e 270°.")
        n = max(1, round(L / plen))
        if bend:   # al massimo 30° per giunto
            n = max(n, 2, math.ceil(bend / 30 - 1e-9) + 1)
        for i in range(n):
            parts.append((name, f"{label} {i + 1}/{n}", r1, k, i, n, L / n, bend / (n - 1) if bend and i else 0.0, psi))
    U, V, D = (0, 0, 1), (0, -1, 0), (1, 0, 0)   # riferimento trasportato lungo il tubo
    u, v, d, pieces = U, V, D, []
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))
    for j, (name, label, r1, k, i, n, lp, angle, psi) in enumerate(parts):
        if joints is not None and j:
            angle, psi = joints[j - 1] if j - 1 < len(joints) else (0.0, 0.0)
        half, tan, local = math.radians(angle) / 2 if j else 0.0, 0.0, 0.0
        if j:
            prev, tan = pieces[-1], math.tan(half)
            e = mix(U, math.cos(math.radians(psi)), V, math.sin(math.radians(psi)))
            local = math.atan2(dot(e, prev["v"]), dot(e, prev["u"]))
            prev["cuts"][1] = (prev["cuts"][1][0], tan, local)
            normal = mix(prev["d"], math.cos(half), e, math.sin(half))
            u, v, d = square(rot(prev["u"], normal, PI), rot(prev["d"], normal, PI))
            axis = cross(D, e)
            U, V, D = square(rot(U, axis, 2 * half), rot(D, axis, 2 * half))
        p = dict(name=name, label=label, i=i, n=n, r1=r1, k=k, lp=lp, joint=angle, psi=psi, par=0, u=u, v=v, d=d,
                 cuts=[(i * lp, tan, local), ((i + 1) * lp, 0.0, 0.0)], O=(0, 0, 0),
                 ref=math.atan2(dot(U, v), dot(U, u)))
        if j:
            p["O"] = add(centre(pieces[-1], 1), centre(p, 0), -1)
        pieces.append(p)
    for p in pieces:
        radius = max(p["r1"] + p["k"] * cut[0] for cut in p["cuts"])
        if p["lp"] - (p["cuts"][0][1] + p["cuts"][1][1]) * radius < 3:
            raise ValueError(f"{p['label']}: pezzo troppo corto per questo angolo.")
    return pieces


def boundary_gap(pieces):
    """Scarto massimo (mm) sui giunti inclinati fra coni diversi; nello stesso cono combaciano."""
    worst = 0.0
    for a, b in zip(pieces, pieces[1:]):
        if a["name"] != b["name"] and b["joint"] > 0:
            A, B = np.array(ring(a, 1, 60)), np.array(ring(b, 0, 480))
            worst = max(worst, float(np.linalg.norm(A[:, None] - B[None], axis=2).min(1).max()))
    return worst


def flat(p, thick, weld, stagger, first, last, m=90, tab=0.0):
    """Sviluppo sulla mezzeria della lamiera: (contorno, tacche di riferimento)."""
    k = p["k"]
    q = math.sqrt(1 + k * k)
    r1 = p["r1"] + thick / 2 * q
    seam = p["ref"] + PI + (PI if stagger and p["i"] % 2 else 0)
    sign = 1 if k < -1e-5 else -1

    def point(phi, end):
        z = z_cut(phi, p["cuts"][end], r1, k)
        if not (end == 0 and first or end == 1 and last):
            z += weld / 2 if end else -weld / 2
        if abs(k) < 1e-5:
            return -r1 * (phi - seam), z
        s, b = (r1 + k * z) * q / abs(k), (phi - seam - PI) * abs(k) / q
        return sign * s * math.sin(b), s * math.cos(b)

    a, b = ([point(seam + 2 * PI * j / m, end) for j in range(m + 1)] for end in (0, 1))
    ref = seam + (p["ref"] - seam) % (2 * PI)
    marks = []
    for end in (0, 1):
        s, t = point(ref, end), point(ref, 1 - end)
        f = min(6.0 / max(math.dist(s, t), 1e-9), 0.3)
        marks.append((s, mix(s, 1 - f, t, f)))
    pts = a + b[::-1]
    if tab > 0:   # linguetta lungo il bordo della saldatura longitudinale
        am, bm = a[-1], b[-1]
        nx, ny = -(bm[1] - am[1]), bm[0] - am[0]
        if nx * (am[0] - a[-2][0]) + ny * (am[1] - a[-2][1]) < 0:
            nx, ny = -nx, -ny
        k = tab / math.hypot(nx, ny)
        pts = a + [(am[0] + nx * k, am[1] + ny * k), (bm[0] + nx * k, bm[1] + ny * k)] + b[::-1]
    x0, y0 = min(x for x, _ in pts), min(y for _, y in pts)
    move = lambda c: (c[0] - x0, c[1] - y0)
    return [move(c) for c in pts], [(move(s), move(t)) for s, t in marks]


def write_dxf(path, items, placed=False):
    out, x0 = ["0", "SECTION", "2", "ENTITIES"], 0.0

    def line(a, b, layer):
        out.extend(map(str, ["0", "LINE", "8", layer, "10", f"{a[0] + x0:.4f}", "20", f"{-a[1]:.4f}",
                             "11", f"{b[0] + x0:.4f}", "21", f"{-b[1]:.4f}"]))

    for item in items:
        pts, marks, label = item[:3]
        for cx, cy, r in (item[3] if len(item) > 3 else []):
            out.extend(map(str, ["0", "CIRCLE", "8", "TAGLIO", "10", f"{cx + x0:.4f}", "20", f"{-cy:.4f}",
                                 "40", f"{r:.3f}"]))
        for a, b in zip(pts, pts[1:] + pts[:1]):
            line(a, b, "TAGLIO")
        for a, b in marks:
            line(a, b, "TACCHE")
        low, high = min(y for _, y in pts), max(y for _, y in pts)
        out.extend(map(str, ["0", "TEXT", "8", "TESTO", "10", f"{min(x for x, _ in pts) + x0 + 3:.2f}", "20",
                             f"{-(low + high) / 2:.2f}", "40", 4, "1", label]))
        if not placed:
            x0 += max(x for x, _ in pts) + 15
    with open(path, "w", encoding="cp1252", errors="replace") as fh:
        fh.write("\n".join(out + ["0", "ENDSEC", "0", "EOF"]) + "\n")


def write_pdf(path, items):
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import mm
    c = canvas.Canvas(path)
    for pts, marks, label in items:
        W = max(max(x for x, _ in pts) + 20, 110)
        H = max(y for _, y in pts) + 35
        c.setPageSize((W * mm, H * mm))
        at = lambda q: ((q[0] + 10) * mm, (H - 15 - q[1]) * mm)
        for a, b in list(zip(pts, pts[1:] + pts[:1])) + marks:
            c.line(*at(a), *at(b))
        c.drawString(10 * mm, (H - 9) * mm, f"{label} - stampare al 100%")
        c.line(10 * mm, 6 * mm, 60 * mm, 6 * mm)
        c.drawString(62 * mm, 5 * mm, "50 mm")
        c.showPage()
    c.save()


def clearance(pieces, obstacles):
    """Distanza minima (mm) fra pelle del tubo e ingombri: (minimo, pezzo, pezzi che urtano)."""
    worst, where, bad = 1e9, 0, []
    for i, p in enumerate(pieces):
        z0, z1 = p["cuts"][0][0], p["cuts"][1][0]
        for j in range(9):
            z = z0 + (z1 - z0) * j / 8
            q = np.array(add(p["O"], p["d"], z))
            for a, b, diameter in obstacles:
                a, ab = np.array(a, float), np.subtract(b, a).astype(float)
                t = min(max(np.dot(q - a, ab) / max(np.dot(ab, ab), 1e-9), 0), 1)
                gap = np.linalg.norm(q - a - t * ab) - (p["r1"] + p["k"] * z) - diameter / 2
                if gap < worst:
                    worst, where = gap, i
                if gap <= 0 and i not in bad:
                    bad.append(i)
    return float(worst), where, bad


def tail(pieces, s):
    """Silenziatore in coda allo spillo (fondello, corpo, fondello, becco): vista e ingombri."""
    if not s:
        return []
    last = pieces[-1]
    z = last["cuts"][1][0]
    origin, start = add(last["O"], last["d"], z), last["r1"] + last["k"] * z
    body, tip, out = s["body"] / 2 + 0.8, s["tip"] / 2 + 0.8, []
    for length, a, b in ((1.0, start, body), (s["L"], body, body), (1.0, body, tip), (s["tip_len"], tip, tip)):
        out.append(dict(par=0, r1=a, k=(b - a) / length, cuts=[(0.0, 0.0, 0.0), (length, 0.0, 0.0)],
                        u=last["u"], v=last["v"], d=last["d"], O=origin))
        origin = add(origin, last["d"], length)
    return out


def view_matrix(yaw, pitch):
    """Righe: destra, alto, profondità dello schermo."""
    a, b = math.radians(yaw), math.radians(pitch)
    ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    return np.array([[ca, -sa, 0], [sa * sb, ca * sb, cb], [sa * cb, ca * cb, -sb]])


class Panel(ttk.Frame):
    def __init__(self, master, get_data):
        super().__init__(master, padding=6)
        self.error = None
        self.get, self.pieces, self.sel, self.job, self.yaw, self.pitch, self.drag = get_data, [], 0, None, 0.0, 25.0, None
        left = self.seg_frame = ttk.Frame(self)
        left.pack(side="left", fill="y")
        for col, text in enumerate(("Segmento", "Pezzo mm", "Curva °", "Direzione °")):
            ttk.Label(left, text=text).grid(row=0, column=col, padx=3)
        self.vars = {}
        for row, name in enumerate(NAMES, 1):
            ttk.Label(left, text=em.SECTION_LABELS[name]).grid(row=row, column=0, sticky="w")
            self.vars[name] = [tk.StringVar(value=f"{em.DEFAULT_TARGET_LEN[name]:g}"), tk.StringVar(value="0"),
                               tk.StringVar(value="0")]
            for col, (var, step) in enumerate(zip(self.vars[name], (1, 5, 15)), 1):
                e = ttk.Entry(left, textvariable=var, width=7)
                e.grid(row=row, column=col, padx=3, pady=1)
                e.bind("<Up>", lambda ev, v=var, k=step: self.nudge(v, k))
                e.bind("<Down>", lambda ev, v=var, k=-step: self.nudge(v, k))
                var.trace_add("write", self.schedule)
        ttk.Label(left, text="Direzione: 0 alto, 90 destra, 180 basso, 270 sinistra\n(visto dalla flangia)").grid(
            row=10, columnspan=4, sticky="w", pady=4)
        self.thick, self.weld, self.stagger = tk.StringVar(value="0.8"), tk.StringVar(value="0.5"), tk.BooleanVar()
        for row, (text, var) in enumerate((("Spessore lamiera", self.thick), ("Ritiro saldatura", self.weld)), 11):
            ttk.Label(left, text=text).grid(row=row, column=0, sticky="w")
            ttk.Entry(left, textvariable=var, width=7).grid(row=row, column=1)
            var.trace_add("write", self.schedule)
        self.lap, self.tab, self.obstacles, self.bad = tk.StringVar(value="0"), 0.0, [], []
        ttk.Label(left, text="Linguetta mm").grid(row=11, column=2, sticky="e")
        ttk.Entry(left, textvariable=self.lap, width=7).grid(row=11, column=3)
        self.lap.trace_add("write", self.schedule)
        self.blend = tk.StringVar(value="0")
        ttk.Label(left, text="Raccordi pancia").grid(row=12, column=2, sticky="e")
        ttk.Entry(left, textvariable=self.blend, width=7).grid(row=12, column=3)
        self.blend.trace_add("write", self.schedule)
        ttk.Checkbutton(left, text="Saldature lunghe sfalsate 180°", variable=self.stagger,
                        command=self.schedule).grid(row=13, columnspan=4, sticky="w")
        self.list = tk.Listbox(left, height=10, exportselection=False)
        self.list.grid(row=14, columnspan=4, sticky="nsew", pady=4)
        self.list.bind("<<ListboxSelect>>", lambda e: self.list.curselection() and self.select(self.list.curselection()[0]))
        left.rowconfigure(14, weight=1)
        for row, (text, cmd) in enumerate((("Sagoma scelta in PDF 1:1", lambda: self.save(".pdf", False)),
                                           ("Tutte le sagome in PDF 1:1", lambda: self.save(".pdf", True)),
                                           ("Tutte le sagome in DXF", lambda: self.save(".dxf", True))), 15):
            ttk.Button(left, text=text, command=cmd).grid(row=row, columnspan=4, sticky="ew")
        ttk.Label(left, text="Ingombri dalla flangia, mm (uno per riga)\ntubo: avanti destra alto, avanti destra alto, Ø\n"
                  "punto: avanti destra alto Ø").grid(row=18, columnspan=4, sticky="w", pady=(6, 0))
        self.frame_text = tk.Text(left, height=4, width=36)
        self.frame_text.grid(row=19, columnspan=4, sticky="ew")
        self.frame_text.bind("<KeyRelease>", self.schedule)
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        bar = ttk.Frame(right)
        bar.pack(fill="x")
        for text, yaw, pitch in (("Di lato", 0, 0), ("Dall'alto", 0, 90), ("Dalla flangia", 90, 0), ("3D", 35, 25)):
            ttk.Button(bar, text=text, command=lambda y=yaw, p=pitch: self.view(y, p)).pack(side="left")
        ttk.Button(bar, text="Adatta", command=self.refit).pack(side="left")
        self.extra, self.tail, self.muffler = lambda: None, [], tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Silenziatore", variable=self.muffler, command=self.schedule).pack(side="left", padx=(10, 0))
        self.big = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Vista grande", variable=self.big, command=self.toggle_big).pack(side="left", padx=10)
        self.per_piece, self.joints, self.loading, self.keep = tk.BooleanVar(), None, False, False
        self.mode_row = ttk.Frame(right)
        self.mode_row.pack(fill="x", pady=(3, 0))
        ttk.Checkbutton(self.mode_row, text="Modifica pezzo per pezzo", variable=self.per_piece,
                        command=self.toggle_mode).pack(side="left")
        self.extra_buttons = (ttk.Button(self.mode_row, text="Raddrizza tutto", command=self.straighten),
                              ttk.Button(self.mode_row, text="Riparti dai segmenti", command=self.restart))
        self.tools = ttk.Frame(right)
        for text, step in (("◀", -1), ("▶", 1)):
            ttk.Button(self.tools, text=text, width=3, command=lambda k=step: self.select(self.sel + k)).pack(side="left")
        self.which = ttk.Label(self.tools, width=20)
        self.which.pack(side="left", padx=6)
        self.angle, self.dir = tk.DoubleVar(), tk.DoubleVar()
        for text, var, top, inc in (("Angolo °", self.angle, 30, 1), ("Direzione °", self.dir, 360, 5)):
            ttk.Label(self.tools, text=text).pack(side="left", padx=(8, 2))
            ttk.Scale(self.tools, from_=0, to=top, variable=var, length=170,
                      command=lambda _: self.edit()).pack(side="left")
            box = ttk.Spinbox(self.tools, from_=0, to=top, increment=inc, textvariable=var, width=6, command=self.edit)
            box.pack(side="left", padx=2)
            box.bind("<Return>", lambda _: self.edit())
        self.info = ttk.Label(right, wraplength=850)
        self.info.pack(fill="x", pady=3)
        self.c3 = tk.Canvas(right, bg="white", height=340, highlightthickness=0)
        self.c3.pack(fill="both", expand=True)
        self.c2 = tk.Canvas(right, bg="white", height=230, highlightthickness=0)
        self.c2.pack(fill="x", pady=(6, 0))
        self.zoom, self.pan, self.fit, self.pending, self.press = 1.0, [0, 0], None, None, (0, 0)
        self.items, self.shown = [], []
        self.M = view_matrix(0, 25)
        self.c3.bind("<Shift-B1-Motion>", self.roll)
        self.c3.bind("<Double-Button-1>", self.centre_on)
        self.c3.bind("<Enter>", lambda e: self.c3.focus_set())   # su Windows la rotella segue il focus
        for n in (1, 3):
            self.c3.bind(f"<ButtonPress-{n}>", self.start)
        self.c3.bind("<B1-Motion>", self.rotate)
        self.c3.bind("<B3-Motion>", self.move)
        self.c3.bind("<ButtonRelease-1>", self.click)
        self.c3.bind("<MouseWheel>", lambda e: self.wheel(e, e.delta > 0))
        self.c3.bind("<Button-4>", lambda e: self.wheel(e, True))
        self.c3.bind("<Button-5>", lambda e: self.wheel(e, False))
        self.c3.bind("<Configure>", lambda e: self.draw3())
        self.c2.bind("<Configure>", lambda e: self.draw2())

    def nudge(self, var, k):
        try:
            var.set(f"{max(0, float(var.get().replace(',', '.')) + k):g}")
        except ValueError:
            pass
        return "break"

    def schedule(self, *_):
        if self.job:
            self.after_cancel(self.job)
        self.job = self.after(250, self.refresh)

    def settings(self):
        return dict({n: [v.get() for v in self.vars[n]] for n in NAMES},
                    ingombri=self.frame_text.get("1.0", "end").strip(),
                    per_pezzo=self.per_piece.get(), giunti=self.joints)

    def load(self, values):
        self.joints = values.get("giunti")
        self.per_piece.set(bool(values.get("per_pezzo", False)))
        self.after_idle(self.toggle_mode)
        self.frame_text.delete("1.0", "end")
        self.frame_text.insert("end", values.get("ingombri", ""))
        for n, row in values.items():
            if n in ("ingombri", "per_pezzo", "giunti"):
                continue
            for var, value in zip(self.vars.get(n, []), row):
                var.set(value)

    def numbers(self):
        num = lambda v: float(v.get().replace(",", ".") or 0)
        return {n: tuple(map(num, self.vars[n])) for n in NAMES}, num(self.thick), num(self.weld)

    def refresh(self):
        self.job, data = None, self.get()
        self.error = None
        try:
            if data is None:
                raise ValueError("Correggi prima i dati nella scheda 1.")
            cfg, self.t, self.w = self.numbers()
            self.tab = float(self.lap.get().replace(",", ".") or 0)
            self.obstacles = []
            for line in self.frame_text.get("1.0", "end").splitlines():
                v = [float(q.replace(",", ".")) for q in line.split()]
                if v and len(v) not in (4, 7):
                    raise ValueError("Ingombri: ogni riga vuole 4 oppure 7 numeri.")
                if v:
                    a = (v[0], -v[1], v[2])
                    self.obstacles.append((a, (v[3], -v[4], v[5]) if len(v) == 7 else a, v[-1]))
            self.pieces = build(raccordi(data["sections"], float(self.blend.get().replace(",", ".") or 0)), cfg,
                                self.joints if self.per_piece.get() else None)
        except ValueError as e:
            self.error = str(e)
        self.list.delete(0, "end")
        for i, p in enumerate(self.pieces):
            self.list.insert("end", f"#{i + 1:02d} {p['label']}")
        self.sel = min(self.sel, max(len(self.pieces) - 1, 0))
        if self.pieces:
            self.list.selection_set(self.sel)
            last = self.pieces[-1]
            end = add(last["O"], last["d"], last["cuts"][1][0])
            belly = [p for p in self.pieces if p["name"] == "Belly"]
            mid = add(belly[0]["O"], belly[-1]["O"])
            mid = add(mix(mid, 0.5, mid, 0), belly[len(belly) // 2]["d"], 0)
            total = sum(p["lp"] for p in self.pieces)
            self.info.config(foreground="#16232E", text=(
                f"{len(self.pieces)} pezzi, asse {total:.0f} mm. Fine spillo rispetto alla flangia: avanti "
                f"{end[0]:.0f}, destra {-end[1]:.0f}, alto {end[2]:.0f} mm."))
        if self.error:
            self.info.config(foreground="#B4461B",
                             text=self.error + (" Resta visibile l'ultima forma valida." if self.pieces else ""))
        self.tail = tail(self.pieces, self.extra()) if self.pieces and self.muffler.get() else []
        self.bad = []
        if self.obstacles and self.pieces and not self.error:
            gap, index, self.bad = clearance(self.pieces + self.tail, self.obstacles)
            text = f" Spazio minimo dal telaio {gap:.0f} mm ({'pezzo #' + str(index + 1) if index < len(self.pieces) else 'silenziatore'})." if gap > 0 else \
                f" URTA il telaio: {len(self.bad)} pezzi in rosso."
            self.info.config(text=self.info.cget("text") + text)
        gap = boundary_gap(self.pieces) if self.pieces and not self.error else 0.0
        if gap > 0.1:
            self.info.config(text=self.info.cget("text") + f" Scarto sui giunti fra segmenti diversi: {gap:.1f} mm.")
        view = self.fit, getattr(self, "mid", None)
        self.prepare()
        if self.keep and view[0] is not None:   # mentre modelli, la vista non si sposta
            self.fit, self.mid = view
        self.keep = False
        self.draw3()
        self.draw2()

    def current_joints(self):
        return [[p["joint"], p["psi"]] for p in self.pieces[1:]]

    def toggle_mode(self):
        on = self.per_piece.get()
        for child in self.seg_frame.winfo_children():
            if str(child.grid_info().get("row")) in [str(r) for r in range(1, len(NAMES) + 1)] \
                    and isinstance(child, ttk.Entry):
                child.state(["disabled"] if on else ["!disabled"])
        if on:
            if self.joints is None:
                self.refresh()
                self.joints = self.current_joints()
            self.tools.pack(fill="x", after=self.mode_row, pady=3)
            for b in self.extra_buttons:
                b.pack(side="left", padx=(10, 0))
        else:
            self.tools.pack_forget()
            for b in self.extra_buttons:
                b.pack_forget()
        self.refresh()
        self.load_joint()

    def straighten(self):
        self.joints = [[0.0, 0.0] for _ in self.pieces[1:]]
        self.refresh()
        self.load_joint()

    def restart(self):
        self.joints = None
        self.refresh()
        self.joints = self.current_joints()
        self.load_joint()

    def load_joint(self):
        if not (self.per_piece.get() and self.pieces and self.joints is not None):
            return
        angle, psi = self.joints[self.sel - 1] if 0 < self.sel <= len(self.joints) else (0.0, 0.0)
        self.loading = True
        self.angle.set(round(angle, 1))
        self.dir.set(round(psi))
        self.loading = False
        self.which.config(text=f"Pezzo #{self.sel + 1}" if self.sel else "#1: fisso alla flangia")

    def edit(self):
        """Piega il giunto all'inizio del pezzo scelto: si muove da lì in poi."""
        if self.loading or not self.per_piece.get() or not self.sel or self.joints is None:
            return
        try:
            angle, psi = round(self.angle.get() * 2) / 2, round(self.dir.get())
        except tk.TclError:
            return
        self.joints += [[0.0, 0.0] for _ in range(len(self.pieces) - 1 - len(self.joints))]
        self.joints[self.sel - 1] = [min(max(angle, 0), 30), psi % 360]
        self.keep = True
        if not self.job:
            self.job = self.after(40, self.refresh)

    def view(self, yaw, pitch):
        self.M = view_matrix(yaw, pitch)
        self.refit()

    def refit(self):
        """Tutto il tubo in vista, senza cambiare l'orientamento."""
        self.zoom, self.pan, self.fit = 1.0, [0, 0], None
        if self.pieces:
            pts = self.Q.reshape(-1, 3)
            self.mid = (pts.max(0) + pts.min(0)) / 2
        self.draw3()

    def toggle_big(self):
        if self.big.get():
            self.c2.pack_forget()
        else:
            self.c2.pack(fill="x", pady=(6, 0))
        self.fit = None
        self.later()

    def turn(self, rotation):
        """Rotazione riferita allo schermo: nessun limite di angolo."""
        u, _, vt = np.linalg.svd(rotation @ self.M)
        self.M = u @ vt
        self.later()

    def start(self, e):
        self.drag = self.press = (e.x, e.y)

    def step(self, e):
        dx, dy = e.x - self.drag[0], e.y - self.drag[1]
        self.drag = (e.x, e.y)
        return dx, dy

    def later(self):
        """Un solo ridisegno per volta: gli eventi del mouse non si accodano."""
        if not self.pending:
            self.pending = self.after(12, self.draw3)

    def rotate(self, e):
        dx, dy = self.step(e)
        a, b = dx * 0.008, dy * 0.008
        around_vertical = np.array([[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]])
        around_horizontal = np.array([[1, 0, 0], [0, math.cos(b), math.sin(b)], [0, -math.sin(b), math.cos(b)]])
        self.turn(around_horizontal @ around_vertical)

    def roll(self, e):
        a = self.step(e)[0] * 0.008
        self.turn(np.array([[math.cos(a), math.sin(a), 0], [-math.sin(a), math.cos(a), 0], [0, 0, 1]]))

    def piece_under_mouse(self):
        hit = self.c3.find_withtag("current")
        if hit and hit[0] in self.items:
            k = self.items.index(hit[0])
            if k < len(self.shown):
                return self.shown[k]
        return None

    def centre_on(self, e):
        i = self.piece_under_mouse()
        if i is not None:   # il pezzo diventa il centro di rotazione
            self.mid = self.Q[self.owner == i].reshape(-1, 3).mean(0)
            self.pan, self.zoom = [0, 0], max(self.zoom, 2.5)
            self.later()

    def move(self, e):
        dx, dy = self.step(e)
        self.pan = [self.pan[0] + dx, self.pan[1] + dy]
        self.later()

    def wheel(self, e, up):
        """Zoom verso il puntatore."""
        new = max(0.3, min(12, self.zoom * (1.2 if up else 1 / 1.2)))
        f = new / self.zoom
        at = (e.x - self.c3.winfo_width() / 2, e.y - self.c3.winfo_height() / 2)
        self.pan = [at[n] - f * (at[n] - self.pan[n]) for n in (0, 1)]
        self.zoom = new
        self.later()

    def click(self, e):
        if abs(e.x - self.press[0]) + abs(e.y - self.press[1]) < 5:
            i = self.piece_under_mouse()
            if i is not None and i < len(self.pieces):
                self.select(i)
        elif self.zoom == 1 and self.pan == [0, 0]:
            self.fit = None   # dopo la rotazione il tubo torna tutto dentro il riquadro
            self.later()

    def prepare(self):
        """Geometria calcolata una volta sola; ruotando si fa solo la proiezione."""
        self.fit, M = None, 20
        quads, normals, owner = [], [], []
        for i, p in enumerate(self.pieces + self.tail):
            a, b = ring(p, 0, M), ring(p, 1, M)
            for j in range(M):
                f = 2 * PI * (j + 0.5) / M - PI * p["par"]
                quads.append((a[j], a[j + 1], b[j + 1], b[j]))
                n = add(mix(p["u"], math.cos(f), p["v"], math.sin(f)), p["d"], -p["k"])
                normals.append(tuple(q / math.sqrt(1 + p["k"] ** 2) for q in n))
                owner.append(i)
        if not quads:
            return
        self.Q, self.N, self.owner = np.array(quads), np.array(normals), np.array(owner)
        flat_pts = self.Q.reshape(-1, 3)
        self.mid = (flat_pts.max(0) + flat_pts.min(0)) / 2

    def draw3(self):
        self.pending = None
        c = self.c3
        if not self.pieces:
            c.delete("all")
            self.items = []
            return
        if len(self.items) != len(self.Q):
            c.delete("all")
            self.items = [c.create_polygon(0, 0, 0, 0, 0, 0, state="hidden") for _ in range(len(self.Q))]
        M = self.M
        P = (self.Q - self.mid) @ M.T
        W, H = max(c.winfo_width(), 600), max(c.winfo_height(), 250)
        if self.fit is None:
            span = np.abs(P.reshape(-1, 3)).max(0)
            self.fit = min((W - 50) / (2 * max(span[0], 1)), (H - 50) / (2 * max(span[1], 1)))
        sc = self.fit * self.zoom
        facing = -(self.N @ M[2])
        visible = np.nonzero(facing > -0.15)[0]
        order = visible[np.argsort(-P[visible, :, 2].mean(1))]
        xy = np.empty((len(order), 8))
        xy[:, 0::2] = W / 2 + self.pan[0] + P[order, :, 0] * sc
        xy[:, 1::2] = H / 2 + self.pan[1] - P[order, :, 1] * sc
        own = self.owner[order]
        base = np.where((own % 2 == 0)[:, None], (150, 185, 215), (122, 160, 193))
        base[own >= len(self.pieces)] = (105, 112, 122)
        base[np.isin(own, self.bad)] = (215, 70, 55)
        base[own == self.sel] = (242, 160, 70)
        rgb = (base * (0.55 + 0.45 * np.clip(facing[order], 0, 1))[:, None]).astype(int).tolist()
        for item, pts, col in zip(self.items, xy.tolist(), rgb):
            color = "#%02x%02x%02x" % tuple(col)
            c.coords(item, *pts)
            c.itemconfigure(item, fill=color, outline=color, state="normal")
        for item in self.items[len(order):len(self.shown)]:
            c.itemconfigure(item, state="hidden")
        self.shown = own.tolist()
        c.delete("aid")
        c.create_text(8, 8, anchor="nw", tags="aid", fill="#555555", font=("TkDefaultFont", 8),
                      text="Trascina: ruota  ·  Maiusc+trascina: inclina  ·  destro: sposta  ·  "
                           "rotella: zoom  ·  doppio clic: centra sul pezzo")
        for a0, b0, diameter in self.obstacles:
            ends = (np.array((a0, b0)) - self.mid) @ M.T
            xa, ya, xb, yb = (v for e in ends for v in (W / 2 + self.pan[0] + e[0] * sc, H / 2 + self.pan[1] - e[1] * sc))
            c.create_line(xa, ya, xb + 0.1, yb, width=max(2, diameter * sc), capstyle="round", fill="#6E6E6E",
                          stipple="gray50", tags="aid")
        for vec, name in (((1, 0, 0), "avanti"), ((0, -1, 0), "destra"), ((0, 0, 1), "alto")):
            x, y, _ = M @ vec
            c.create_line(55, H - 50, 55 + 34 * x, H - 50 - 34 * y, arrow="last", tags="aid")
            c.create_text(55 + 46 * x, H - 50 - 46 * y, text=name, tags="aid", font=("TkDefaultFont", 8))
        x, y, _ = M @ (np.array((0.0, 0.0, 0.0)) - self.mid)
        c.create_text(W / 2 + self.pan[0] + x * sc, H / 2 + self.pan[1] - y * sc - 18, text="flangia",
                      fill="#B4461B", tags="aid")

    def select(self, i):
        i = self.sel = max(0, min(i, len(self.pieces) - 1))
        self.load_joint()
        self.list.selection_clear(0, "end")
        self.list.selection_set(i)
        self.list.see(i)
        self.draw3()
        self.draw2()

    def item(self, i):
        p = self.pieces[i]
        pts, marks = flat(p, self.t, self.w, self.stagger.get(), i == 0, i == len(self.pieces) - 1, tab=self.tab)
        return pts, marks, f"#{i + 1:02d} {p['label']}"

    def draw2(self):
        c = self.c2
        c.delete("all")
        if not self.pieces:
            return
        pts, marks, label = self.item(self.sel)
        p = self.pieces[self.sel]
        bw, bh = max(x for x, _ in pts), max(y for _, y in pts)
        W, H = max(c.winfo_width(), 600), max(c.winfo_height(), 200)
        sc = min((W - 40) / bw, (H - 50) / bh)
        at = lambda q: ((W - bw * sc) / 2 + q[0] * sc, 35 + q[1] * sc)
        c.create_polygon([v for q in pts for v in at(q)], fill="#FFF8E1", outline="#5D4037", width=1.5)
        for a, b in marks:
            c.create_line(*at(a), *at(b), fill="#B4461B", width=2)
        c.create_text(10, 12, anchor="w", text=(
            f"{label}: foglio {bw:.1f} × {bh:.1f} mm, giunto iniziale {p['joint']:.1f}°. Lato visibile = "
            "esterno; allinea tutte le tacche rosse."))

    def save(self, ext, everything):
        self.refresh()
        if self.error or not self.pieces:
            return
        path = filedialog.asksaveasfilename(defaultextension=ext, filetypes=[(ext[1:].upper(), "*" + ext)])
        if not path:
            return
        items = [self.item(i) for i in (range(len(self.pieces)) if everything else [self.sel])]
        try:
            (write_pdf if ext == ".pdf" else write_dxf)(path, items)
        except (ImportError, OSError) as e:
            messagebox.showerror("File non salvato", f"{e}\nPer il PDF serve: pip install reportlab")

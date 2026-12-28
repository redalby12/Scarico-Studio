"""Gasdinamica 1D nel tubo calcolato: Eulero quasi-1D, volumi finiti MUSCL-Hancock + HLL,
cilindro 0D con luci a efflusso isentropico, uscita spillo in atmosfera.
Non usa ritardi d'onda né regole di Jennings/Bell/Blair. La temperatura media del gas è richiamata
(in due giri) sul profilo di exhaust_model."""
import copy
import math
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import numpy as np
import exhaust_model as em
import diagramma_fasature as fas

G, R = 1.33, 289.0
CP, CV, P0 = G * R / (G - 1), R / (G - 1), em.P_AMB


def cons(r, u, p, y):
    U = np.array([r, r * u, p / (G - 1) + 0.5 * r * u * u, r * y])
    F = np.array([r * u, r * u * u + p, u * (U[2] + p), r * u * y])
    return U, F


def slope(q):
    d = np.diff(q)
    s = np.zeros_like(q)
    a, b = d[:-1], d[1:]
    s[1:-1] = np.where(a * b > 0, np.where(np.abs(a) < np.abs(b), a, b), 0.0)
    return s


def advance(W, Af, A, h, dt, F0):
    """Un passo: W = (rho, u, p, frazione fresca); F0 = flusso alla faccia sinistra."""
    r, u, p, y = W
    dr, du, dp, dy = (slope(q) for q in W)
    k = dt / (2 * h)
    half = (r - k * (u * dr + r * du), u - k * (u * du + dp / r),
            p - k * (u * dp + G * p * du), y - k * u * dy)
    d = (dr, du, dp, dy)
    L = [q + 0.5 * s for q, s in zip(half, d)]
    out = [r[-1], u[-1], P0 if u[-1] < math.sqrt(G * p[-1] / r[-1]) else p[-1], y[-1]]
    Rr = [np.append(q[1:] - 0.5 * s[1:], o) for q, s, o in zip(half, d, out)]
    UL, FL = cons(*L)
    UR, FR = cons(*Rr)
    aL, aR = np.sqrt(G * L[2] / L[0]), np.sqrt(G * Rr[2] / Rr[0])
    sl = np.minimum(np.minimum(L[1] - aL, Rr[1] - aR), 0)
    sr = np.maximum(np.maximum(L[1] + aL, Rr[1] + aR), 0)
    F = np.column_stack([F0, (sr * FL - sl * FR + sl * sr * (UR - UL)) / (sr - sl)])
    U = cons(*W)[0] - dt / (A * h) * (F[:, 1:] * Af[1:] - F[:, :-1] * Af[:-1])
    U[1] += dt * p * (Af[1:] - Af[:-1]) / (A * h)
    r = np.maximum(U[0], 0.03)
    u = U[1] / r
    p = np.maximum((G - 1) * (U[2] - 0.5 * r * u * u), 0.1 * P0)
    return r, u, p, np.clip(U[3] / r, 0, 1)


def nozzle(area, p0, t0, p):
    pr = min(1.0, max(p / p0, (2 / (G + 1)) ** (G / (G - 1))))
    return area * p0 * math.sqrt(max(0.0, 2 * G / ((G - 1) * R * t0) * (pr ** (2 / G) - pr ** ((G + 1) / G))))


def pipe(data, dx):
    d = data["derived"]
    xs, ds = [0.0], [d["d_port_eq"] if d["int_duct"] > 0 else d["flange_d"]]
    x = d["int_duct"]
    if x > 0:
        xs.append(x)
        ds.append(d["flange_d"])
    for s in data["sections"]:
        x += s["len"]
        xs.append(x)
        ds.append(s["d2"])
    n = int(round(x / dx))
    faces = np.linspace(0, x, n + 1)
    mid = 0.5 * (faces[1:] + faces[:-1])
    area = lambda q: math.pi / 4 * (np.interp(q, xs, ds) / 1000) ** 2
    prof = np.array(data["profile"])
    return (mid, x / n / 1000, area(faces), area(mid), np.interp(mid, xs, ds) / 1000,
            np.interp(mid, prof[:, 0], prof[:, 2]) + 273.15)


def port_tables(book, samples=90):
    """Area efficace (m2) di scarico e travasi in funzione della discesa del pistone, dalle luci reali."""
    cyl = book["cilindro"]
    xs = np.linspace(0, cyl["corsa"], samples)
    out = {"x": xs}
    for key, kinds in (("ex", ("scarico", "ausiliario")), ("tr", ("travaso", "booster"))):
        ports = [p for p in book["luci"] if p["tipo"] in kinds]
        if not ports:
            raise ValueError("Nelle fasature servono almeno uno scarico e un travaso.")
        total = np.zeros(samples)
        for p in ports:
            factor = (p["area_proiezione_mm2"] / p["area_mm2"] * math.cos(math.radians(p["salita"]))
                      * math.cos(math.radians(p["direzione"])))
            area = np.array([fas.open_area_at_depth(p, cyl["piano_cielo"] + x) for x in xs]) * factor
            total += np.minimum(area, p["sez_min"]) if p["sez_min"] > 0 else area
        out[key], out[key + "_dur"] = total * 1e-6, max(p["durata"] for p in ports)
    return out


def simulate(data, rpm, p_eo=5.5e5, dx=7.0, cycles=10, ports=None, crank=None):
    """crank = (rapporto di precompressione, diametro carburatore mm) oppure None."""
    d, prm = data["derived"], data["parameters"]
    x, h, Af, A, D, Tw = pipe(data, dx)
    stroke, rod = prm["stroke"], prm["rod_len"]
    ex, tr = prm["ex_dur"], prm["tr_dur"]
    if ports:
        ex, tr = ports["ex_dur"], ports["tr_dur"]
    px = lambda th: em.piston_x(th, stroke, rod)
    x_eo, x_to = px(180 - ex / 2), px(180 - tr / 2)
    amax = prm["ex_area"] * 1e-6
    vol = lambda th: d["v_clear"] * 1e-6 + d["piston_area"] * px(th) * 1e-9
    m_ref = P0 / (287.0 * 293.15) * prm["cc"] * 1e-6
    t_eo = (d["egt_port"] + 273.15) * (p_eo / P0) ** ((G - 1) / G)
    W = (P0 / (R * Tw), np.zeros_like(Tw), np.full_like(Tw, P0), np.zeros_like(Tw))
    belly = int(np.argmax(D))
    history = []
    if crank:
        v_bdc, carb = prm["cc"] * 1e-6 / (crank[0] - 1), math.pi / 4 * (crank[1] / 1000) ** 2
        vk = lambda th: v_bdc + d["piston_area"] * 1e-6 * (stroke - px(th)) / 1000
        mk, Tk, yk = P0 * vk(180 - ex / 2) / (R * 320.0), 320.0, 1.0
    for cycle in range(cycles):
        th, start = 180 - ex / 2, 180 - ex / 2
        T, pc, fresh = t_eo, p_eo, 0.0
        aspirated = 0.0
        m = pc * vol(th) / (R * T)
        result, trace, xt, mean_p, mean_t, next_snap = None, [], [], 0.0, 0.0, start
        while th < start + 360:
            r, u, p, y = W
            a = np.sqrt(G * p / r)
            dt = 0.7 * h / float(np.max(np.abs(u) + a))
            dth = 6 * rpm * dt
            r1, u1, p1, a1 = float(r[0]), float(u[0]), float(p[0]), float(a[0])
            is_open = result is None
            mdot = h0 = yb = area = 0.0
            if is_open:
                lift = max(0.0, min(px(th) - x_eo, stroke - x_eo))
                full = np.interp(px(th), ports["x"], ports["ex"]) if ports else amax * lift / (stroke - x_eo)
                area = min(0.8 * float(full), Af[0])
            face = lambda m: max(p1 + a1 * (m / Af[0] - r1 * u1), 0.2 * P0)
            t1 = p1 / (r1 * R)
            if area > 0:
                def flow(m):
                    q = face(m)
                    return nozzle(area, pc, T, q) if pc >= q else -nozzle(area, q, t1, pc)
                lo, hi = sorted((0.0, flow(0.0)))
                for _ in range(30):
                    c = 0.5 * (lo + hi)
                    lo, hi = (c, hi) if flow(c) > c else (lo, c)
                mdot = 0.5 * (lo + hi)
                h0, yb = (CP * T, fresh / m) if mdot > 0 else (CP * t1, float(y[0]))
            u_in = mdot / (r1 * Af[0])
            pf = face(mdot)
            F0 = np.array([mdot, mdot * u_in + pf * Af[0], mdot * h0, mdot * yb]) / Af[0]
            mt, tt, yt, pk = 0.0, 330.0, 1.0, 0.0
            if crank:
                pk, tt, yt = mk * R * Tk / vk(th), Tk, yk
            if is_open and x_to < px(th):
                full = np.interp(px(th), ports["x"], ports["tr"]) if ports else amax * (px(th) - x_to) / (stroke - x_to)
                if not crank:
                    pk = P0 * (1 + 0.4 * max(0.0, 1 - (th - (180 - tr / 2)) / tr))
                if pk > pc:
                    mt = nozzle(0.7 * float(full), pk, tt, pc)
                elif crank:   # riflusso dal cilindro al carter
                    mt, tt, yt = -nozzle(0.7 * float(full), pc, T, pk), T, fresh / m
            if crank:   # lamellare a senso unico + bilancio di massa ed energia del carter
                mi = nozzle(0.7 * carb, P0, 293.0, pk) if pk < P0 else 0.0
                energy_k = mk * CV * Tk - pk * (vk(th + dth) - vk(th)) + (mi * CP * 293.0 - mt * CP * tt) * dt
                new_mk = max(mk + (mi - mt) * dt, 1e-7)
                yk = min(max((yk * mk + (mi - mt * yt) * dt) / new_mk, 0.0), 1.0)
                mk, Tk = new_mk, max(energy_k / (new_mk * CV), 250.0)
                aspirated += mi * dt
            if is_open:
                energy = m * CV * T - pc * (vol(th + dth) - vol(th)) + (mt * CP * tt - mdot * h0) * dt
                m = max(m + (mt - mdot) * dt, 1e-8)
                fresh = min(max(fresh + (mt * yt - mdot * yb) * dt, 0.0), m)
                T = max(energy / (m * CV), 250.0)
                pc = m * R * T / vol(th + dth)
            r, u, p, y = advance(W, Af, A, h, dt, F0)
            u = u - dt * 0.022 / (2 * D) * u * np.abs(u)
            temp = p / (r * R)
            temp += (Tw - temp) * min(1.0, dt * rpm / 120.0)
            W = (r, u, r * R * temp, y)
            th += dth
            if result is None and th >= 180 + ex / 2:
                result = dict(trapped=fresh / m_ref, purity=fresh / m, p_ec=(pc - P0) / 1e5)
            trace.append((th - start, (p[0] - P0) / 1e5))
            mean_p += (p[belly] - P0) * dt
            mean_t += dt
            if th >= next_snap:
                xt.append((W[2] - P0) / 1e5)
                next_snap += 2.0
        history.append(result["trapped"])
    trace = np.array(trace)
    blow = tr and (ex - tr) / 2
    window = trace[(trace[:, 0] >= ex / 2 - 25) & (trace[:, 0] <= ex / 2 + 25), 1]
    plug = trace[(trace[:, 0] >= ex - blow) & (trace[:, 0] <= ex), :]
    peak = plug[np.argmax(plug[:, 1])]
    result["delivery"] = aspirated / m_ref if crank else None
    result.update(rpm=rpm, trace=trace, xt=np.array(xt), to=blow, tc=ex - blow, ec=ex,
                  suction=float(window.mean()), peak=float(peak[1]), peak_deg=float(peak[0]),
                  back=mean_p / mean_t / 1e5, drift=abs(history[-1] - history[-2]))
    return result


class Panel(ttk.Frame):
    def __init__(self, master, get_data):
        super().__init__(master)
        self.get, self.last, self.old, self.curve, self.job = get_data, None, None, [], None
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Button(top, text="Simula al regime target", command=lambda: self.run([1.0])).pack(side="left")
        ttk.Button(top, text="Curva 70–115 %", command=lambda: self.run(
            [0.7, 0.8, 0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15])).pack(side="left", padx=4)
        ttk.Label(top, text="p scarico (bar ass.)").pack(side="left")
        self.p_eo = tk.StringVar(value="5.5")
        ttk.Entry(top, textvariable=self.p_eo, width=5).pack(side="left", padx=4)
        ttk.Label(top, text="Giri").pack(side="left")
        self.rpm = tk.StringVar()
        ttk.Entry(top, textvariable=self.rpm, width=7).pack(side="left", padx=4)
        self.real = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Aree reali", variable=self.real, command=lambda: self.draw()).pack(side="left")
        self.get_book, self.src_book = lambda: None, None
        self.src, self.geo = None, None
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.use_crank, self.ratio, self.carb = tk.BooleanVar(), tk.StringVar(), tk.StringVar()
        ttk.Checkbutton(row, text="Carter reale", variable=self.use_crank).pack(side="left")
        for text, var in (("precompr. (vuoto = scheda 1)", self.ratio), ("Ø carb. mm (vuoto = stima)", self.carb)):
            ttk.Label(row, text=text).pack(side="left", padx=(8, 2))
            ttk.Entry(row, textvariable=var, width=5).pack(side="left")
        self.opt_button = ttk.Button(row, text="Ottimizza (facoltativo)", command=self.optimize)
        self.opt_button.pack(side="left", padx=12)
        self.hooks, self.stop = None, False
        self.info = ttk.Label(self, wraplength=880)
        self.info.pack(fill="x")
        self.cv = tk.Canvas(self, bg="white", height=300, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Motion>", self.hover)

    def run(self, factors):
        data = self.get()
        if data is None or (self.job and self.job.is_alive()):
            return
        try:
            p_eo = float(self.p_eo.get().replace(",", ".")) * 1e5
            if not 2e5 <= p_eo <= 1e6:
                raise ValueError
        except ValueError:
            self.info.config(text="La pressione deve essere fra 2 e 10 bar assoluti.")
            return
        try:
            rpm = float(self.rpm.get() or data["timing"]["rpm"])
            if not 2000 <= rpm <= 30000:
                raise ValueError
        except ValueError:
            self.info.config(text="I giri devono essere un numero fra 2000 e 30000.")
            return
        book = self.get_book() if self.real.get() else None
        try:
            ports = port_tables(book) if book else None
        except ValueError as e:
            self.info.config(text=str(e))
            return
        note = " Aree travasi stimate."
        if ports:
            note = f" Aree reali dalle fasature (scarico {ports['ex_dur']:.0f}°, travasi {ports['tr_dur']:.0f}°)."
            prm = data["parameters"]
            if abs(ports["ex_dur"] - prm["ex_dur"]) > 0.5 or abs(ports["tr_dur"] - prm["tr_dur"]) > 0.5:
                note += " Attenzione: la scheda 1 ha fasature diverse, il tubo è calcolato su quelle."
        try:
            crank = self.crank(data)
        except ValueError:
            self.info.config(text="Carter: precompressione fra 1.1 e 2, carburatore fra 8 e 60 mm.")
            return
        done, error = [], []

        def work():
            try:
                for f in factors:
                    done.append(simulate(data, rpm * f, p_eo, ports=ports, crank=crank))
            except Exception as e:
                error.append(str(e))

        def poll():
            if self.job.is_alive():
                self.info.config(text=f"Simulo… {len(done)}/{len(factors)}")
                self.after(300, poll)
                return
            if error:
                self.info.config(text=f"Simulazione non riuscita: {error[0]}")
                return
            if len(factors) > 1:
                self.curve = done
            self.old, self.last = self.last, min(done, key=lambda s: abs(s["rpm"] - rpm))
            d = data["derived"]
            x, self.parts = d["int_duct"], [("condotto", 0, d["int_duct"], d["d_port_eq"], d["flange_d"])]
            for q in data["sections"]:
                self.parts.append((em.SECTION_LABELS[q["name"]], x, x + q["len"], q["d1"], q["d2"]))
                x += q["len"]
            self.src, self.src_book = data, book
            s = self.last
            self.info.config(text=(
                f"{s['rpm']:.0f} giri: depressione media al PMI {s['suction']:+.2f} bar; picco di tappo "
                f"{s['peak']:+.2f} bar a {s['peak_deg']:.0f}° (chiusura {s['ec']:.0f}°); carica fresca "
                f"trattenuta {s['trapped'] * 100:.0f}%; pressione media in pancia {s['back']:.2f} bar."
                + (" Non ancora convergente." if s["drift"] > 0.03 else "") + note + (f" Carter reale: aria aspirata {s['delivery'] * 100:.0f}%." if s["delivery"] is not None else "")))
            self.draw()

        self.job = threading.Thread(target=work, daemon=True)
        self.job.start()
        poll()

    def crank(self, data):
        if not self.use_crank.get():
            return None
        prm = data["parameters"]
        base = {"Bassa": 1.25, "Media": 1.35, "Alta": 1.5}[prm["crank_comp"].split()[0]]
        ratio = float(self.ratio.get().replace(",", ".") or base)
        carb = float(self.carb.get().replace(",", ".") or 2.4 * math.sqrt(prm["cc"]))
        if not (1.1 <= ratio <= 2 and 8 <= carb <= 60):
            raise ValueError
        return ratio, carb

    def optimize(self):
        """Prova varianti delle lunghezze; applica solo se l'utente conferma."""
        if self.job and self.job.is_alive():
            self.stop = True
            return
        data = self.get()
        if data is None or not self.hooks:
            return
        make, apply_trim, set_trim, get_trim = self.hooks
        try:
            base, start, crank = make(), get_trim(), self.crank(data)
            p_eo = float(self.p_eo.get().replace(",", ".")) * 1e5
            rpm = float(self.rpm.get() or data["timing"]["rpm"])
            book = self.get_book() if self.real.get() else None
            ports = port_tables(book) if book else None
        except ValueError:
            self.info.config(text="Controlla i dati prima di ottimizzare.")
            return
        sec = {q["name"]: q for q in base["sections"]}
        # peso = quanto 1 mm della sezione sposta il punto di riflessione (cioè il regime di accordo)
        weight = {"Collettore": 1.0, "Diffusore": 1.0, "Pancia": 1.0,
                  "Controcono": em.cone_reflection_frac(sec["Baffle"]["d1"], sec["Baffle"]["d2"])}
        limit = {"Collettore": 0.15 * sec["Header"]["len"], "Pancia": 0.25 * sec["Belly"]["len"],
                 "Controcono": 0.15 * sec["Baffle"]["len"],
                 "Diffusore": 0.15 * sum(q["len"] for n, q in sec.items() if n.startswith("Diff") or n == "Header Trans")}
        zero = dict({k: 0.0 for k in start}, Spillo=start["Spillo"])   # si parte dal tubo calcolato
        shifted = sum(start[k] * w for k, w in weight.items())
        out, self.stop = {"n": 0}, False

        def score(trim, pressure):
            if self.stop:
                raise InterruptedError
            pipe_data = apply_trim(copy.deepcopy(base), trim)
            for q in pipe_data["sections"]:
                if q["name"].startswith("Diff") and q["angle"] > max(em.MAX_STAGE_ANGLE, sec[q["name"]]["angle"]) + 0.01:
                    raise ValueError("diffusore troppo ripido")
            out["n"] += 1
            return [100 * simulate(pipe_data, rpm * f, pressure, dx=10.0, cycles=8, ports=ports, crank=crank)
                    ["trapped"] for f in (0.92, 1.0, 1.06)]

        def mean(v):
            return (v[0] + 2 * v[1] + v[2]) / 4

        def work():
            try:
                best = dict(zero)
                first = now = score(best, p_eo)
                for step in (16, 8):
                    for _ in range(3):
                        improved = False
                        # ogni mossa toglie a una sezione e dà a un'altra: l'accordo resta fermo
                        for a, b in [(a, b) for a in weight for b in weight if a != b]:
                            trial = dict(best)
                            trial[a] += step / weight[a]
                            trial[b] -= step / weight[b]
                            if abs(trial[a]) > limit[a] or abs(trial[b]) > limit[b]:
                                continue
                            try:
                                value = score(trial, p_eo)
                            except ValueError:
                                continue
                            if mean(value) > mean(now) + 0.15 and value[1] >= first[1] - 0.1:
                                best, now, improved = trial, value, True
                        if not improved:
                            break
                best = {k: round(v, 1) for k, v in best.items()}
                checks = [mean(score(best, q)) - mean(score(zero, q)) for q in (4.5e5, 7e5)]
                out["result"] = best, first, now, checks
            except InterruptedError:
                out["error"] = "Ottimizzazione interrotta."
            except Exception as e:
                out["error"] = f"Ottimizzazione non riuscita: {e}"

        def poll():
            if self.job.is_alive():
                self.info.config(text=f"Ottimizzo… {out['n']} varianti provate.")
                self.after(400, poll)
                return
            self.opt_button.config(text="Ottimizza (facoltativo)")
            if "error" in out:
                self.info.config(text=out["error"])
                return
            best, first, now, checks = out["result"]
            tuned = base["derived"]["l_tuned"]
            if mean(now) - mean(first) < 0.5:
                text = f"A parità di accordo ({tuned:.0f} mm) non trovo un guadagno apprezzabile."
                self.info.config(text=text)
                if abs(shifted) > 1 and messagebox.askyesno("Ottimizzazione", text + (
                        f"\n\nI ritocchi attuali però spostano l'accordo di {shifted:+.0f} mm. "
                        "Torno al tubo calcolato?")):
                    set_trim(zero)
                return
            changes = ", ".join(f"{k} {best[k]:+.0f} mm" for k in weight if abs(best[k]) > 0.5)
            solid = "il guadagno resta" if min(checks) > 0 else "il guadagno NON resta: risultato poco affidabile"
            text = (f"Rispetto al tubo calcolato: {changes}. Lunghezza accordata invariata ({tuned:.0f} mm), "
                    f"totale {sum(best[k] for k in weight):+.0f} mm. Carica al target da {first[1]:.1f}% a "
                    f"{now[1]:.1f}%. Con 4,5 e 7 bar: {checks[0]:+.1f} e {checks[1]:+.1f} punti, {solid}.")
            self.info.config(text=text)
            if messagebox.askyesno("Ottimizzazione", text + "\n\nApplico i ritocchi?"):
                set_trim(best)

        self.job = threading.Thread(target=work, daemon=True)
        self.opt_button.config(text="Interrompi")
        self.job.start()
        poll()

    def hover(self, e):
        if self.last and self.geo:
            mx, my, mw, mh = self.geo[:4]
            if mx <= e.x <= mx + mw and my <= e.y <= my + mh:
                self.cursor((e.y - my) / mh * 360, (e.x - mx) / mw)

    def cursor(self, deg, frac=0.0):
        """Fotografia della pressione lungo il tubo all'angolo scelto, legata al grafico di sinistra."""
        c, (mx, my, mw, mh, X, H) = self.cv, self.geo
        xt = self.last["xt"]
        row = xt[min(int(deg / 360 * len(xt)), len(xt) - 1)]
        top = max(float(np.abs(xt).max()), 1e-6)
        c.delete("cur")
        y = my + deg / 360 * mh
        c.create_line(mx, y, mx + mw, y, fill="black", width=2, tags="cur")
        c.create_line(X(deg), 20, X(deg), H - 20, fill="black", tags="cur")
        c.create_line(mx, 52, mx + mw, 52, fill="#999999", tags="cur")
        c.create_line([v for i, p in enumerate(row) for v in (mx + i / (len(row) - 1) * mw, 52 - p / top * 28)],
                      fill="#B4461B", width=2, tags="cur")
        L = self.parts[-1][2]
        name = next(p[0] for p in self.parts if frac * L <= p[2] + 1e-6)
        value = row[min(int(frac * len(row)), len(row) - 1)]
        c.create_text(mx, 10, anchor="w", tags="cur",
                      text=f"Mappa a {deg:.0f}°: {name} ({frac * L:.0f} mm) {value:+.2f} bar")

    def draw(self):
        c, s = self.cv, self.last
        c.delete("all")
        W, H = max(c.winfo_width(), 700), max(c.winfo_height(), 220)
        if not s:
            c.create_text(W / 2, H / 2, text="Premi «Simula» per vedere le onde nel tubo.")
            return
        w = W * 0.30
        top = max(float(np.abs(q["trace"][:, 1]).max()) for q in (s, self.old) if q)
        X = lambda deg: 30 + deg / 360 * (w - 40)
        Y = lambda bar: H / 2 - bar / top * (H / 2 - 30)
        c.create_rectangle(X(s["to"]), 20, X(s["tc"]), H - 20, fill="#EEF3F7", outline="")
        c.create_line(X(s["ec"]), 20, X(s["ec"]), H - 20, fill="#B4461B", dash=(3, 3))
        c.create_line(30, Y(0), w - 10, Y(0), fill="#999999")
        c.create_text(30, H - 8, anchor="w", text="0–360°: grigio travasi, rosso chiusura")
        for q, color, dash in ((self.old, "#C77F00", (4, 3)), (s, "#16232E", None)):
            if q:
                step = max(1, len(q["trace"]) // 500)
                c.create_line([v for a, b in q["trace"][::step] for v in (X(a), Y(b))], fill=color, dash=dash)
        c.create_text(8, 10, anchor="w", text=f"Pressione alla luce (±{top:.1f} bar)")
        mx, my = int(w) + 34, 82
        mw, mh = int(W * 0.44) - 44, int(H) - my - 18
        self.geo = (mx, my, mw, mh, X, H)
        xt, L = s["xt"], self.parts[-1][2]
        grid = xt[np.ix_(np.arange(mh) * len(xt) // mh, np.arange(mw) * xt.shape[1] // mw)]
        v = np.sqrt(np.clip(np.abs(grid) / max(np.abs(grid).max(), 1e-6), 0, 1))
        fade = (255 - 200 * v).astype(np.uint8)
        rgb = np.dstack([np.where(grid > 0, 255, fade), fade, np.where(grid > 0, fade, 255)]).astype(np.uint8)
        self.image = tk.PhotoImage(data=f"P6 {mw} {mh} 255\n".encode() + rgb.tobytes(), format="PPM")
        c.create_image(mx, my, anchor="nw", image=self.image)
        small = ("TkDefaultFont", 8)
        for deg in (0, s["to"], s["tc"], s["ec"], 360):
            y = my + deg / 360 * mh
            c.create_line(mx, y, mx + mw, y, dash=(2, 4), fill="#B4461B" if deg == s["ec"] else "#555555")
            c.create_text(mx - 3, y, anchor="e", text=f"{deg:.0f}°", font=small)
        dmax = max(p[4] for p in self.parts)
        for name, a, b, d1, d2 in self.parts:
            xa, xb = mx + a / L * mw, mx + b / L * mw
            c.create_polygon(xa, 52 - 24 * d1 / dmax, xb, 52 - 24 * d2 / dmax, xb, 52 + 24 * d2 / dmax,
                             xa, 52 + 24 * d1 / dmax, fill="#E8EDF1", outline="#8A99A5")
        for name, at in (("collettore", 0.1), ("diffusore", 0.3), ("pancia", 0.52), ("controcono", 0.68),
                         ("spillo", 0.9)):
            c.create_text(mx + at * mw, H - 8, text=name, font=small)
        self.cursor(20.0)
        if self.curve:
            x0, rpms = W * 0.74 + 20, [q["rpm"] for q in self.curve]
            best = max(q["trapped"] for q in self.curve)
            pts = [(x0 + (q["rpm"] - rpms[0]) / (rpms[-1] - rpms[0]) * (W - x0 - 20),
                    H - 30 - q["trapped"] / best * (H - 70)) for q in self.curve]
            c.create_line([v for p in pts for v in p], fill="#16232E", width=2)
            for i, ((a, b), q) in enumerate(zip(pts, self.curve)):
                c.create_text(a, b - 10, text=f"{q['trapped'] * 100:.0f}")
                if i % 2 == 0:
                    c.create_text(a, H - 12, text=f"{q['rpm'] / 1000:.1f}")
            c.create_text(x0 - 10, 10, anchor="w", text="Carica trattenuta % / giri×1000")
        if self.get() is not self.src or (self.get_book() if self.real.get() else None) is not self.src_book:
            c.create_rectangle(W / 2 - 230, H / 2 - 14, W / 2 + 230, H / 2 + 14, fill="white", outline="#B4461B")
            c.create_text(W / 2, H / 2, fill="#B4461B", text="Dati o lunghezze cambiati: premi di nuovo «Simula».")

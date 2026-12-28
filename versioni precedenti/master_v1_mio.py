import json
import math
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    import ezdxf
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False

try:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas as pdf_canvas
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


# =====================================================================
#  MODELLO FISICO
# =====================================================================
#
#  L'onda di pressione parte dalla luce, viaggia fino al punto di
#  riflessione e torna indietro. Il tempo di andata/ritorno viene
#  integrato tratto per tratto: in ogni tratto la temperatura del gas
#  (e quindi la velocità del suono) dipende da quanto calore il gas ha
#  già perso lungo le sezioni precedenti, e la velocità media del flusso
#  dipende dall'area locale.
#
#  Raffreddamento (Dittus-Boelter, h ~ Re^0.8 / D):
#      dT/dx = -k(D) * (T - T_amb),   k ~ D^-0.8 * mdot^-0.2
#  quindi le sezioni strette (collettore, spillo) raffreddano più in
#  fretta per millimetro, la pancia meno.

T_AMB_K = 298.15
R_EXH = 289.0             # J/(kg K) costante gas combusti
P_PIPE = 1.10e5           # Pa, pressione media nell'espansione
RHO_AIR = 1.18            # kg/m^3
DELIVERY_RATIO = 0.85
AFR = 13.0
HEAT_K_REF = 8.0e-4       # 1/mm, calibrato: ~650°C flangia -> ~450°C spillo
HEAT_D_REF = 40.0         # mm
HEAT_MDOT_REF = 0.020     # kg/s
STEP_MM = 2.0

HEADER_TAPER_DEG = 2.2
HORN_EXP = 1.35
DIFF_STAGES = (("Header Trans", 0.15), ("Diffuser A", 0.25), ("Diffuser B", 0.30), ("Diffuser C", 0.30))
MAX_DIFF_ANGLE = 16.0
STINGER_T_REF_K = 723.15

DEFAULT_TARGET_LEN = {
    "Header": 30.0, "Header Trans": 15.0, "Diffuser A": 34.0, "Diffuser B": 35.0,
    "Diffuser C": 50.0, "Belly": 80.0, "Baffle": 60.0, "Stinger": 100.0,
}

SECTION_LABELS = {
    "Header": "Collettore", "Header Trans": "Raccordo diffusore", "Diffuser A": "Diffusore A",
    "Diffuser B": "Diffusore B", "Diffuser C": "Diffusore C", "Belly": "Pancia",
    "Baffle": "Controcono", "Stinger": "Spillo",
}

MODES = {
    "Strada Sportiva":      {"belly_ratio": 2.80, "stinger_ratio": 0.62, "stinger_mult": 13.5, "suction_frac": 0.47},
    "Pista / Racing":       {"belly_ratio": 3.00, "stinger_ratio": 0.65, "stinger_mult": 12.5, "suction_frac": 0.45},
    "Pista Extreme / Drag": {"belly_ratio": 3.15, "stinger_ratio": 0.62, "stinger_mult": 11.5, "suction_frac": 0.44},
}

CHARACTERS = {
    "Tiro Ai Medi (Volume Maggiorato)": {"belly_delta": 0.10, "baffle_angle": 18.0, "suction_delta": 0.015},
    "Bilanciato / Standard":            {"belly_delta": 0.00, "baffle_angle": 20.0, "suction_delta": 0.0},
    "Allungo Estremo (Volume Ridotto)": {"belly_delta": -0.10, "baffle_angle": 22.0, "suction_delta": -0.015},
}

CRANK_COMP = {
    "Bassa / Originale (~1.25:1)":  {"egt": -12.0, "belly_mult": 0.985},
    "Media / Sport (~1.35:1)":      {"egt": 0.0, "belly_mult": 1.0},
    "Alta / Spalle Piene (~1.50:1)": {"egt": 18.0, "belly_mult": 1.035},
}

MATERIALS = ["Alluminio", "Ghisa"]
COOLINGS = ["Liquido (LC)", "Aria (AC)"]
PISTONS = ["Monofascia", "Bifascia"]


def exhaust_gamma(t_k):
    return min(1.38, max(1.30, 1.385 - 7.0e-5 * (t_k - 300.0)))


def sound_speed(t_k):
    return math.sqrt(exhaust_gamma(t_k) * R_EXH * t_k)


def cooling_rate(d_mm, mdot):
    return HEAT_K_REF * (HEAT_D_REF / d_mm) ** 0.8 * (HEAT_MDOT_REF / mdot) ** 0.2


def estimate_flange_egt(p):
    blowdown = (p["ex_dur"] - p["tr_dur"]) / 2.0
    egt = 580.0 + 3.2 * blowdown
    if p["material"] == "Ghisa":
        egt += 20.0
    if p["cooling"] == "Aria (AC)":
        egt += 25.0
    if p["piston"] == "Monofascia":
        egt += 10.0
    egt += CRANK_COMP[p["crank_comp"]]["egt"]
    egt += max(-20.0, min(40.0, (p["squish"] - 0.8) * 40.0))
    egt += (p["target_rpm"] - 12000.0) * 0.005
    return egt


def march_cone(t_k, t_s, d1, d2, length, mdot, samples=None, x0=0.0):
    """Avanza nel tronco di cono: ritorna (T uscita, tempo andata+ritorno accumulato)."""
    if length <= 0:
        return t_k, t_s
    n = max(1, int(math.ceil(length / STEP_MM)))
    ds = length / n
    for i in range(n):
        d = d1 + (d2 - d1) * (i + 0.5) / n
        a = sound_speed(t_k)
        area = math.pi * (d * 1e-3) ** 2 / 4.0
        u = min(0.5 * a, mdot * R_EXH * t_k / (P_PIPE * area))
        t_s += ds * 1e-3 * (1.0 / (a + u) + 1.0 / (a - u))
        t_k = T_AMB_K + (t_k - T_AMB_K) * math.exp(-cooling_rate(d, mdot) * ds)
        if samples is not None:
            samples.append((x0 + (i + 1) * ds, d1 + (d2 - d1) * (i + 1) / n, t_k))
    return t_k, t_s


def march_path(cones, t0_k, mdot, stop=None):
    t_k, t_s, x = t0_k, 0.0, 0.0
    for c in cones:
        length = c["len"]
        if stop is not None and x + length >= stop:
            part = max(0.0, stop - x)
            d_end = c["d1"] + (c["d2"] - c["d1"]) * (part / length if length > 0 else 0.0)
            return march_cone(t_k, t_s, c["d1"], d_end, part, mdot)
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], length, mdot)
        x += length
    return t_k, t_s


def build_pipe(g, l_header, l_belly, diff_angle, stinger_d):
    d_hend = g["flange_d"] + 2.0 * l_header * math.tan(math.radians(HEADER_TAPER_DEG / 2.0))
    delta = g["belly_d"] - d_hend
    l_diff = delta / (2.0 * math.tan(math.radians(diff_angle / 2.0)))

    cones = [
        {"name": "Duct", "d1": g["d_port"], "d2": g["flange_d"], "len": g["int_duct"]},
        {"name": "Header", "d1": g["flange_d"], "d2": d_hend, "len": l_header},
    ]
    f_cum, d_prev = 0.0, d_hend
    for name, frac in DIFF_STAGES:
        f_cum += frac
        d_next = d_hend + delta * f_cum ** HORN_EXP
        cones.append({"name": name, "d1": d_prev, "d2": d_next, "len": l_diff * frac})
        d_prev = d_next

    l_baffle = (g["belly_d"] - stinger_d) / (2.0 * math.tan(math.radians(g["baffle_angle"] / 2.0)))
    cones.append({"name": "Belly", "d1": g["belly_d"], "d2": g["belly_d"], "len": l_belly})
    cones.append({"name": "Baffle", "d1": g["belly_d"], "d2": stinger_d, "len": l_baffle})
    cones.append({"name": "Stinger", "d1": stinger_d, "d2": stinger_d, "len": stinger_d * g["stinger_mult"]})
    return cones


def _pos_after(cones, last_name):
    x = 0.0
    for c in cones:
        x += c["len"]
        if c["name"] == last_name:
            return x
    return x


def diffuser_mid_pos(cones):
    start = _pos_after(cones, "Header")
    return start + (_pos_after(cones, "Diffuser C") - start) / 2.0


def baffle_mid_pos(cones):
    baffle = next(c for c in cones if c["name"] == "Baffle")
    return _pos_after(cones, "Belly") + baffle["len"] / 2.0


def _bisect(func, lo, hi, iters=40):
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        if func(mid) < 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_monotonic(func, start_hi=200.0, limit=6000.0):
    """Radice di func crescente su [0, inf). None se func(0) >= 0."""
    if func(0.0) >= 0:
        return None
    hi = start_hi
    while func(hi) < 0:
        hi *= 2.0
        if hi > limit:
            return None
    return _bisect(func, 0.0, hi)


def design_exhaust(p):
    mode = MODES[p["mode"]]
    char = CHARACTERS[p["character"]]
    crank = CRANK_COMP[p["crank_comp"]]
    notes, warnings = [], []

    rpm = p["target_rpm"]
    t_ex = p["ex_dur"] / (6.0 * rpm)
    bore = math.sqrt(4.0 * p["cc"] * 1000.0 / (math.pi * p["stroke"]))
    piston_speed = 2.0 * p["stroke"] * 1e-3 * rpm / 60.0
    blowdown = (p["ex_dur"] - p["tr_dur"]) / 2.0
    mdot = p["cc"] * 1e-6 * RHO_AIR * DELIVERY_RATIO * rpm / 60.0 * (1.0 + 1.0 / AFR)

    egt_auto = estimate_flange_egt(p)
    egt_flange = p["egt_override"] if p["egt_override"] is not None else egt_auto
    t_flange_k = egt_flange + 273.15

    d_port = math.sqrt(4.0 * p["ex_area"] / math.pi)
    duct_decay = sum(
        cooling_rate(d_port + (p["flange_d"] - d_port) * (i + 0.5) / 50.0, mdot) * p["int_duct"] / 50.0
        for i in range(50)
    )
    t_port_k = T_AMB_K + (t_flange_k - T_AMB_K) * math.exp(duct_decay)

    g = {
        "d_port": d_port,
        "flange_d": p["flange_d"],
        "int_duct": p["int_duct"],
        "belly_d": p["flange_d"] * (mode["belly_ratio"] + char["belly_delta"]) * crank["belly_mult"],
        "baffle_angle": char["baffle_angle"],
        "stinger_mult": mode["stinger_mult"],
    }
    suction_frac = mode["suction_frac"] + char["suction_delta"]
    lh_min = 2.0 * p["flange_d"]
    lb_min = max(40.0, 0.5 * g["belly_d"])

    def solve(diff_angle, stinger_d):
        def f_header(lh):
            cones = build_pipe(g, lh, 0.0, diff_angle, stinger_d)
            return march_path(cones, t_port_k, mdot, diffuser_mid_pos(cones))[1] - suction_frac * t_ex

        lh = _solve_monotonic(f_header)
        header_clamped = lh is None or lh < lh_min
        if header_clamped:
            lh = lh_min

        def f_belly(lb):
            cones = build_pipe(g, lh, lb, diff_angle, stinger_d)
            return march_path(cones, t_port_k, mdot, baffle_mid_pos(cones))[1] - t_ex

        lb = _solve_monotonic(f_belly)
        return lh, lb, header_clamped

    stinger_d = p["flange_d"] * mode["stinger_ratio"]
    diff_angle = p["target_diff_angle"]
    for _ in range(6):
        while True:
            lh, lb, header_clamped = solve(diff_angle, stinger_d)
            if lb is not None and lb >= lb_min:
                break
            if diff_angle >= MAX_DIFF_ANGLE:
                raise ValueError(
                    "L'espansione non ci sta nella lunghezza accordata: il regime è troppo alto "
                    "per questa fasatura/flangia. Abbassa il regime target o il diametro flangia."
                )
            diff_angle = min(MAX_DIFF_ANGLE, diff_angle + 0.25)

        cones = build_pipe(g, lh, lb, diff_angle, stinger_d)
        t_stinger_k = march_path(cones, t_port_k, mdot, _pos_after(cones, "Baffle"))[0]
        new_stinger_d = p["flange_d"] * mode["stinger_ratio"] * (t_stinger_k / STINGER_T_REF_K) ** 0.25
        if abs(new_stinger_d - stinger_d) < 0.01:
            break
        stinger_d = new_stinger_d

    cones = build_pipe(g, lh, lb, diff_angle, stinger_d)

    # Passata finale: profilo termico per sezione
    samples = []
    t_k, t_s, x = t_port_k, 0.0, 0.0
    samples.append((0.0, cones[0]["d1"], t_k))
    sections = []
    for c in cones:
        t_in = t_k
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], c["len"], mdot, samples, x)
        x += c["len"]
        if c["name"] == "Duct":
            continue
        angle = 2.0 * math.degrees(math.atan(abs(c["d2"] - c["d1"]) / (2.0 * c["len"]))) if c["len"] > 0 else 0.0
        sections.append({
            "name": c["name"],
            "d1": c["d1"],
            "d2": c["d2"],
            "len": c["len"],
            "target_len": DEFAULT_TARGET_LEN[c["name"]],
            "bend": 0.0,
            "angle": angle,
            "temp_in_c": t_in - 273.15,
            "temp_out_c": t_k - 273.15,
            "sound_speed": sound_speed(0.5 * (t_in + t_k)),
        })

    tuned_len = baffle_mid_pos(cones)
    sec = {s["name"]: s for s in sections}
    l_diff_total = sum(sec[n]["len"] for n, _ in DIFF_STAGES)
    d_hend = sec["Header"]["d2"]
    diff_mean_angle = 2.0 * math.degrees(math.atan((g["belly_d"] - d_hend) / (2.0 * l_diff_total)))
    l_const_t = sound_speed(t_flange_k) * t_ex / 2.0 * 1000.0
    volume_cc = sum(
        math.pi * s["len"] * (s["d1"] ** 2 + s["d1"] * s["d2"] + s["d2"] ** 2) / 12.0
        for s in sections if s["name"] != "Stinger"
    ) / 1000.0
    flange_port_ratio = (math.pi * p["flange_d"] ** 2 / 4.0) / p["ex_area"]

    # --- note e verifiche ---
    if p["egt_override"] is not None:
        notes.append(f"EGT flangia impostata manualmente ({egt_flange:.0f} °C, la stima sarebbe {egt_auto:.0f} °C).")
    if abs(diff_angle - p["target_diff_angle"]) > 1e-6:
        warnings.append(
            f"Angolo diffusore portato da {p['target_diff_angle']:.2f}° a {diff_angle:.2f}°: con l'angolo richiesto "
            f"la pancia sarebbe risultata più corta del minimo ({lb_min:.0f} mm)."
        )
    if header_clamped:
        warnings.append(
            f"Collettore portato al minimo costruttivo ({lh_min:.0f} mm): l'onda di aspirazione del diffusore "
            "arriverà leggermente in ritardo. Riduci il condotto cilindro o aumenta l'angolo diffusore."
        )
    if diff_mean_angle < 5.0:
        warnings.append("Angolo medio diffusore molto chiuso (< 5°): onda di depressione debole.")
    elif diff_mean_angle > 12.0:
        warnings.append(f"Angolo medio diffusore {diff_mean_angle:.1f}° elevato: rischio di distacco del flusso.")
    if lb > 2.5 * g["belly_d"]:
        warnings.append("Pancia molto lunga: puoi ridurre l'angolo del diffusore per allungarlo e guadagnare banda.")
    if flange_port_ratio < 1.0:
        warnings.append(f"Area flangia minore dell'area luce (rapporto {flange_port_ratio:.2f}): il collettore strozza la luce.")
    elif flange_port_ratio > 1.35:
        warnings.append(f"Area flangia molto maggiore della luce (rapporto {flange_port_ratio:.2f}): onda di uscita indebolita.")
    if piston_speed > 22.0:
        warnings.append(f"Velocità media pistone {piston_speed:.1f} m/s: oltre i limiti tipici (20-22 m/s).")

    return {
        "derived": {
            "bore": bore,
            "piston_speed": piston_speed,
            "blowdown": blowdown,
            "t_ex_ms": t_ex * 1000.0,
            "mdot_gs": mdot * 1000.0,
            "egt_flange": egt_flange,
            "egt_auto": egt_auto,
            "egt_port": t_port_k - 273.15,
            "egt_stinger": sec["Stinger"]["temp_in_c"],
            "d_port_eq": d_port,
            "flange_port_ratio": flange_port_ratio,
            "suction_frac": suction_frac,
            "mean_wave_speed": 2.0 * tuned_len * 1e-3 / t_ex,
            "tuned_len_const_t": l_const_t,
            "volume_cc": volume_cc,
            "diff_angle_used": diff_angle,
        },
        "results": {
            "tuned_length_theory": tuned_len,
            "tuned_length_build": tuned_len - p["int_duct"],
            "belly_diameter": g["belly_d"],
            "stinger_diameter": stinger_d,
            "diffuser_angle": diff_mean_angle,
        },
        "sections": sections,
        "profile": [(xx - p["int_duct"], d, tk_ - 273.15) for xx, d, tk_ in samples if xx >= p["int_duct"] - 1e-6],
        "notes": notes,
        "warnings": warnings,
    }


def temp_color(frac):
    stops = [(0.0, (44, 123, 182)), (0.5, (255, 230, 120)), (1.0, (215, 25, 28))]
    frac = max(0.0, min(1.0, frac))
    for (f0, c0), (f1, c1) in zip(stops, stops[1:]):
        if frac <= f1:
            k = (frac - f0) / (f1 - f0)
            return "#%02x%02x%02x" % tuple(int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
    return "#%02x%02x%02x" % stops[-1][1]


def parse_float(text, label, lo=None, hi=None):
    try:
        value = float(str(text).strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"'{label}' non è un numero valido.") from None
    if lo is not None and value < lo or hi is not None and value > hi:
        raise ValueError(f"'{label}' deve essere compreso tra {lo:g} e {hi:g}.")
    return value


# =====================================================================
#  TAB 1 - CALCOLATORE
# =====================================================================

class ExhaustCalculatorApp:
    def __init__(self, parent, app2_ref=None):
        self.parent = parent
        self.app2_ref = app2_ref
        self.calculated_data = None
        self.profile = []
        self._init_vars()
        self._build_ui()

    def _init_vars(self):
        self.var_cc = tk.StringVar(value="77.0")
        self.var_stroke = tk.StringVar(value="39.2")
        self.var_ex_dur = tk.StringVar(value="194")
        self.var_tr_dur = tk.StringVar(value="128")
        self.var_target_rpm = tk.StringVar(value="12500")
        self.var_ex_area = tk.StringVar(value="510")
        self.var_flange_d = tk.StringVar(value="28.0")
        self.var_mode = tk.StringVar(value="Pista / Racing")
        self.var_character = tk.StringVar(value="Bilanciato / Standard")
        self.var_squish = tk.StringVar(value="0.8")
        self.var_material = tk.StringVar(value="Alluminio")
        self.var_cooling = tk.StringVar(value="Liquido (LC)")
        self.var_piston = tk.StringVar(value="Monofascia")
        self.var_crank_comp = tk.StringVar(value="Media / Sport (~1.35:1)")
        self.var_int_duct = tk.StringVar(value="40.0")
        self.var_target_diff_angle = tk.StringVar(value="8.5")
        self.var_egt = tk.StringVar(value="auto")

    # ---------------- layout ----------------
    def _build_ui(self):
        self.parent.columnconfigure(1, weight=1)
        self.parent.rowconfigure(0, weight=1)

        left = ttk.Frame(self.parent, padding=(12, 10, 6, 10))
        left.grid(row=0, column=0, sticky="ns")
        right = ttk.Frame(self.parent, padding=(6, 10, 12, 10))
        right.grid(row=0, column=1, sticky="nsew")

        s = self._form_section(left, "Motore")
        self._row_entry(s, 0, "Cilindrata", self.var_cc, "cc")
        self._row_entry(s, 1, "Corsa", self.var_stroke, "mm")
        self._row_entry(s, 2, "Altezza squish", self.var_squish, "mm")
        self._row_combo(s, 3, "Materiale cilindro", self.var_material, MATERIALS)
        self._row_combo(s, 4, "Raffreddamento", self.var_cooling, COOLINGS)
        self._row_combo(s, 5, "Pistone", self.var_piston, PISTONS)
        self._row_combo(s, 6, "Precompressione carter", self.var_crank_comp, list(CRANK_COMP))

        s = self._form_section(left, "Luce di scarico e fasature")
        self._row_entry(s, 0, "Durata scarico", self.var_ex_dur, "°")
        self._row_entry(s, 1, "Durata travasi", self.var_tr_dur, "°")
        self._row_entry(s, 2, "Area luce scarico", self.var_ex_area, "mm²")
        self._row_entry(s, 3, "Condotto nel cilindro", self.var_int_duct, "mm")
        self._row_entry(s, 4, "Diametro flangia", self.var_flange_d, "mm")

        s = self._form_section(left, "Obiettivo e termodinamica")
        self._row_entry(s, 0, "Regime di picco", self.var_target_rpm, "rpm")
        self._row_combo(s, 1, "Utilizzo", self.var_mode, list(MODES))
        self._row_combo(s, 2, "Carattere", self.var_character, list(CHARACTERS))
        self._row_entry(s, 3, "Angolo medio diffusore", self.var_target_diff_angle, "°")
        self._row_entry(s, 4, "EGT flangia (auto = stima)", self.var_egt, "°C")

        ttk.Button(left, text="CALCOLA ESPANSIONE", style="Primary.TButton",
                   command=self.calculate_exhaust).pack(fill=tk.X, pady=(6, 4))
        self.btn_export = ttk.Button(left, text="Esporta progetto (.json)", style="Success.TButton",
                                     command=self.export_json, state=tk.DISABLED)
        self.btn_export.pack(fill=tk.X, pady=4)

        # --- destra: KPI ---
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        kpi = ttk.Frame(right)
        kpi.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.kpi = {}
        kpi_defs = [
            ("tuned", "Lunghezza accordata (luce → ½ controcono)"),
            ("build", "Lunghezza costruttiva (flangia → ½ controcono)"),
            ("belly", "Ø pancia"),
            ("stinger", "Ø spillo"),
            ("egt", "EGT flangia → spillo"),
            ("wave", "Vel. onda media effettiva"),
        ]
        for i, (key, title) in enumerate(kpi_defs):
            card = ttk.Frame(kpi, style="Card.TFrame", padding=(10, 6))
            card.grid(row=i // 3, column=i % 3, sticky="nsew", padx=4, pady=4)
            kpi.columnconfigure(i % 3, weight=1)
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
            lbl = ttk.Label(card, text="—", style="CardValue.TLabel")
            lbl.pack(anchor="w")
            self.kpi[key] = lbl

        # --- profilo ---
        prof = ttk.LabelFrame(right, text=" Profilo e temperatura dei gas ", style="Section.TLabelframe", padding=6)
        prof.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        self.canvas_profile = tk.Canvas(prof, bg="white", height=200, highlightthickness=0)
        self.canvas_profile.pack(fill=tk.BOTH, expand=True)
        self.canvas_profile.bind("<Configure>", lambda e: self._draw_profile())

        # --- tabella ---
        tab = ttk.LabelFrame(right, text=" Sezioni ", style="Section.TLabelframe", padding=6)
        tab.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        cols = [("sez", "Sezione", 150, "w"), ("d1", "Ø inizio [mm]", 95, "e"), ("d2", "Ø fine [mm]", 95, "e"),
                ("len", "Lunghezza [mm]", 105, "e"), ("ang", "Angolo [°]", 80, "e"),
                ("tin", "T ingresso [°C]", 105, "e"), ("tout", "T uscita [°C]", 100, "e"),
                ("a", "Vel. suono [m/s]", 110, "e")]
        self.tree = ttk.Treeview(tab, columns=[c[0] for c in cols], show="headings", height=8)
        for key, title, width, anchor in cols:
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, stretch=True)
        self.tree.tag_configure("odd", background="#F4F7FB")
        self.tree.pack(fill=tk.X)

        # --- note ---
        notes = ttk.LabelFrame(right, text=" Dati motore, note e verifiche ", style="Section.TLabelframe", padding=6)
        notes.grid(row=3, column=0, sticky="ew")
        self.txt_notes = tk.Text(notes, height=8, wrap="word", font=("Segoe UI", 9), bd=0,
                                 bg="#FAFAFA", padx=8, pady=6)
        self.txt_notes.tag_configure("warn", foreground="#C62828")
        self.txt_notes.tag_configure("ok", foreground="#2E7D32")
        self.txt_notes.tag_configure("head", font=("Segoe UI", 9, "bold"))
        self.txt_notes.pack(fill=tk.X)
        self.txt_notes.config(state=tk.DISABLED)

    def _form_section(self, parent, title):
        lf = ttk.LabelFrame(parent, text=f" {title} ", style="Section.TLabelframe", padding=(10, 4, 10, 8))
        lf.pack(fill=tk.X, pady=(0, 10))
        lf.columnconfigure(1, weight=1)
        return lf

    def _row_entry(self, parent, row, label, var, unit):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
        e = ttk.Entry(parent, textvariable=var, width=10, justify="right")
        e.grid(row=row, column=1, sticky="ew", padx=(10, 4), pady=3)
        ttk.Label(parent, text=unit, style="Unit.TLabel", width=4).grid(row=row, column=2, sticky="w")
        e.bind("<Return>", lambda ev: self.calculate_exhaust())

    def _row_combo(self, parent, row, label, var, values):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
        cb = ttk.Combobox(parent, textvariable=var, values=values, state="readonly", width=28)
        cb.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=3)
        cb.bind("<<ComboboxSelected>>", lambda ev: self.calculate_exhaust())

    # ---------------- dati ----------------
    def _read_params(self):
        egt_txt = self.var_egt.get().strip().lower()
        p = {
            "cc": parse_float(self.var_cc.get(), "Cilindrata", 10, 1000),
            "stroke": parse_float(self.var_stroke.get(), "Corsa", 10, 150),
            "squish": parse_float(self.var_squish.get(), "Altezza squish", 0.3, 3.0),
            "ex_dur": parse_float(self.var_ex_dur.get(), "Durata scarico", 120, 230),
            "tr_dur": parse_float(self.var_tr_dur.get(), "Durata travasi", 90, 160),
            "ex_area": parse_float(self.var_ex_area.get(), "Area luce scarico", 20, 10000),
            "int_duct": parse_float(self.var_int_duct.get(), "Condotto nel cilindro", 0, 200),
            "flange_d": parse_float(self.var_flange_d.get(), "Diametro flangia", 10, 100),
            "target_rpm": parse_float(self.var_target_rpm.get(), "Regime di picco", 2000, 25000),
            "target_diff_angle": parse_float(self.var_target_diff_angle.get(), "Angolo medio diffusore", 3, MAX_DIFF_ANGLE),
            "egt_override": None if egt_txt in ("", "auto") else parse_float(egt_txt, "EGT flangia", 300, 1000),
            "mode": self.var_mode.get(),
            "character": self.var_character.get(),
            "material": self.var_material.get(),
            "cooling": self.var_cooling.get(),
            "piston": self.var_piston.get(),
            "crank_comp": self.var_crank_comp.get(),
        }
        if p["ex_dur"] <= p["tr_dur"]:
            raise ValueError("La durata di scarico deve essere maggiore di quella dei travasi.")
        return p

    def set_parameters_from_data(self, data):
        params = data.get("parameters", {})
        if not params:
            return
        mapping = {
            "cc": self.var_cc, "stroke": self.var_stroke, "ex_dur": self.var_ex_dur, "tr_dur": self.var_tr_dur,
            "target_rpm": self.var_target_rpm, "ex_area": self.var_ex_area, "flange_d": self.var_flange_d,
            "int_duct": self.var_int_duct, "mode": self.var_mode, "character": self.var_character,
            "squish": self.var_squish, "material": self.var_material, "cooling": self.var_cooling,
            "piston": self.var_piston, "crank_comp": self.var_crank_comp,
            "target_diff_angle": self.var_target_diff_angle, "egt_flange": self.var_egt,
        }
        for key, var in mapping.items():
            if key in params:
                var.set("auto" if params[key] is None else str(params[key]))
        self.calculate_exhaust(sync_to_app2=False)

    def calculate_exhaust(self, sync_to_app2=True):
        try:
            p = self._read_params()
            res = design_exhaust(p)
        except (ValueError, KeyError) as e:
            messagebox.showerror("Errore di calcolo", str(e))
            return

        params_out = {k: v for k, v in p.items() if k != "egt_override"}
        params_out["egt_flange"] = p["egt_override"]
        self.calculated_data = {
            "project_name": f"{p['cc']:.0f}cc_{p['target_rpm']:.0f}rpm_{p['mode'].split(' ')[0]}",
            "parameters": params_out,
            "results": res["results"],
            "derived": res["derived"],
            "sections": res["sections"],
        }
        self.profile = res["profile"]
        self._show_results(p, res)
        self.btn_export.config(state=tk.NORMAL)

        if sync_to_app2 and self.app2_ref:
            self.app2_ref.load_project_from_data(self.calculated_data, sync_app1=False)

    # ---------------- output ----------------
    def _show_results(self, p, res):
        r, d = res["results"], res["derived"]
        self.kpi["tuned"].config(text=f"{r['tuned_length_theory']:.1f} mm")
        self.kpi["build"].config(text=f"{r['tuned_length_build']:.1f} mm")
        self.kpi["belly"].config(text=f"{r['belly_diameter']:.1f} mm")
        self.kpi["stinger"].config(text=f"{r['stinger_diameter']:.1f} mm")
        self.kpi["egt"].config(text=f"{d['egt_flange']:.0f} → {d['egt_stinger']:.0f} °C")
        self.kpi["wave"].config(text=f"{d['mean_wave_speed']:.0f} m/s")

        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(res["sections"]):
            self.tree.insert("", tk.END, tags=("odd",) if i % 2 else (), values=(
                SECTION_LABELS.get(s["name"], s["name"]), f"{s['d1']:.2f}", f"{s['d2']:.2f}", f"{s['len']:.1f}",
                f"{s['angle']:.2f}", f"{s['temp_in_c']:.0f}", f"{s['temp_out_c']:.0f}", f"{s['sound_speed']:.0f}",
            ))

        t = self.txt_notes
        t.config(state=tk.NORMAL)
        t.delete("1.0", tk.END)
        t.insert(tk.END, "Motore  ", "head")
        t.insert(tk.END, f"alesaggio {d['bore']:.1f} mm · vel. media pistone {d['piston_speed']:.1f} m/s · "
                         f"blowdown {d['blowdown']:.1f}° · portata gas {d['mdot_gs']:.1f} g/s · "
                         f"Ø equivalente luce {d['d_port_eq']:.1f} mm (flangia/luce {d['flange_port_ratio']:.2f})\n")
        t.insert(tk.END, "Onda  ", "head")
        t.insert(tk.END, f"tempo scarico aperto {d['t_ex_ms']:.3f} ms · EGT luce {d['egt_port']:.0f} °C · "
                         f"angolo diffusore {r['diffuser_angle']:.2f}° · volume espansione {d['volume_cc']:.0f} cm³ "
                         f"({d['volume_cc'] / p['cc']:.1f}× cilindrata)\n")
        t.insert(tk.END, "Confronto  ", "head")
        t.insert(tk.END, f"con EGT costante pari alla flangia la lunghezza accordata sarebbe "
                         f"{d['tuned_len_const_t']:.0f} mm (errore {d['tuned_len_const_t'] - r['tuned_length_theory']:+.0f} mm)\n")
        for n in res["notes"]:
            t.insert(tk.END, f"• {n}\n")
        for w in res["warnings"]:
            t.insert(tk.END, f"⚠ {w}\n", "warn")
        if not res["warnings"]:
            t.insert(tk.END, "✔ Geometria coerente con gli input, nessuna anomalia rilevata.\n", "ok")
        t.config(state=tk.DISABLED)

        self._draw_profile()

    def _draw_profile(self):
        c = self.canvas_profile
        c.delete("all")
        if not self.profile or not self.calculated_data:
            return
        w = max(200, c.winfo_width())
        h = max(120, c.winfo_height())
        pad_l, pad_r, pad_t, pad_b = 20, 80, 22, 26
        x_max = self.profile[-1][0]
        d_max = max(s[1] for s in self.profile)
        scale = min((w - pad_l - pad_r) / x_max, (h - pad_t - pad_b) / d_max)
        cy = pad_t + (h - pad_t - pad_b) / 2.0
        temps = [s[2] for s in self.profile]
        t_min, t_max = min(temps), max(temps)
        span = max(1.0, t_max - t_min)

        def X(x):
            return pad_l + x * scale

        for (x0, d0, t0), (x1, d1, _) in zip(self.profile, self.profile[1:]):
            col = temp_color((t0 - t_min) / span)
            c.create_polygon(X(x0), cy - d0 / 2 * scale, X(x1), cy - d1 / 2 * scale,
                             X(x1), cy + d1 / 2 * scale, X(x0), cy + d0 / 2 * scale, fill=col, outline=col)
        top = [(X(x), cy - dd / 2 * scale) for x, dd, _ in self.profile]
        bot = [(X(x), cy + dd / 2 * scale) for x, dd, _ in self.profile]
        c.create_line(*[v for pt in top for v in pt], fill="#263238", width=1.5)
        c.create_line(*[v for pt in bot for v in pt], fill="#263238", width=1.5)
        c.create_line(X(0), cy, X(x_max), cy, fill="#607D8B", dash=(6, 4))

        x = 0.0
        for i, s in enumerate(self.calculated_data["sections"]):
            x += s["len"]
            xp = X(x)
            c.create_line(xp, pad_t - 4, xp, h - pad_b + 4, fill="#90A4AE", dash=(2, 3))
            xm = X(x - s["len"] / 2)
            label = SECTION_LABELS.get(s["name"], s["name"]).replace("Diffusore ", "Diff. ").replace("Raccordo diffusore", "Racc.")
            c.create_text(xm, h - pad_b + 12 if i % 2 == 0 else pad_t - 12, text=label, font=("Segoe UI", 8), fill="#37474F")

        tuned_x = X(self.calculated_data["results"]["tuned_length_build"])
        c.create_line(tuned_x, pad_t, tuned_x, h - pad_b, fill="#D81B60", width=1.5)

        # legenda temperatura
        lx, ly0, ly1 = w - pad_r + 30, pad_t + 5, h - pad_b - 5
        steps = 40
        for i in range(steps):
            ya = ly0 + (ly1 - ly0) * i / steps
            yb = ly0 + (ly1 - ly0) * (i + 1) / steps
            c.create_rectangle(lx, ya, lx + 14, yb, fill=temp_color(1 - i / steps), outline="")
        c.create_text(lx + 7, ly0 - 10, text=f"{t_max:.0f}°C", font=("Segoe UI", 8))
        c.create_text(lx + 7, ly1 + 10, text=f"{t_min:.0f}°C", font=("Segoe UI", 8))

    def export_json(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("Progetto JSON", "*.json")],
            initialfile=f"{self.calculated_data['project_name']}.json",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(self.calculated_data, f, indent=4)
            messagebox.showinfo("Esportazione completata", f"File di progetto salvato:\n{filepath}")


# =====================================================================
#  TAB 2 - SAGOME
# =====================================================================

def pattern_outline(pat, num_pts=120):
    """Contorno chiuso dello sviluppo in mm (x a destra, y verso il basso)."""
    miter = pat["miter_rad"]
    if pat["is_cylinder"]:
        R, L = pat["r1"], pat["seg_len"]
        if miter == 0.0:
            return [(0, 0), (2 * math.pi * R, 0), (2 * math.pi * R, L), (0, L)]
        top, bot = [], []
        for i in range(num_pts + 1):
            theta = (i / num_pts - 0.5) * 2.0 * math.pi
            x = theta * R + math.pi * R
            off = R * math.tan(miter) * math.cos(theta)
            top.append((x, -L / 2.0 - off))
            bot.append((x, L / 2.0 + off))
        return top + list(reversed(bot))

    phi = math.radians(pat["angle_deg"])
    sin_half = pat["sin_half"]
    slant_k = pat["seg_len"] / pat["axial_len"]
    outer, inner = [], []
    for i in range(num_pts + 1):
        theta_dev = -phi / 2.0 + phi * i / num_pts
        theta_3d = theta_dev / sin_half
        r_o = pat["R_outer"] + pat["r_big"] * math.tan(miter) * math.cos(theta_3d) * slant_k
        r_i = pat["R_inner"] - pat["r_small"] * math.tan(miter) * math.cos(theta_3d) * slant_k
        outer.append((r_o * math.sin(theta_dev), -r_o * math.cos(theta_dev)))
        inner.append((r_i * math.sin(theta_dev), -r_i * math.cos(theta_dev)))
    return outer + list(reversed(inner))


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

        self._build_ui()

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

    def load_project_from_data(self, data, sync_app1=True):
        self.project_data = data
        self.sections_raw = data.get("sections", [])
        self.lbl_project_info.config(text=f"Progetto attivo: {data.get('project_name', 'Progetto 2T')}",
                                     foreground="#2E7D32")
        self.user_inputs.clear()
        self.control_vars = []
        if sync_app1 and self.app1_ref:
            self.app1_ref.set_parameters_from_data(data)
        self.rebuild_sections_list()
        self.draw_2d_preview()

    def load_json_project(self):
        filepath = filedialog.askopenfilename(filetypes=[("Progetto JSON", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.load_project_from_data(data, sync_app1=True)
            self.lbl_project_info.config(text=f"Progetto caricato: {data.get('project_name', '')}  ·  {filepath}")
        except Exception as e:
            messagebox.showerror("Errore caricamento", f"Impossibile leggere il file: {e}")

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
        self.canvas_controls.bind("<Enter>", lambda e: self.canvas_controls.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas_controls.bind("<Leave>", lambda e: self.canvas_controls.unbind_all("<MouseWheel>"))

        right = ttk.Frame(self.tab_bend, padding=6)
        right.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH)
        ttk.Label(right, text="Anteprima 2D di segmenti e curve", style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        self.canvas_2d = tk.Canvas(right, bg="#ffffff", highlightthickness=1, highlightbackground="#CFD8DC")
        self.canvas_2d.pack(expand=True, fill=tk.BOTH)
        self.canvas_2d.bind("<Configure>", lambda e: self.draw_2d_preview())

    def _on_wheel(self, event):
        self.canvas_controls.yview_scroll(int(-event.delta / 120), "units")

    def save_current_user_inputs(self):
        for item in self.control_vars:
            self.user_inputs[item["sec"]["name"]] = {"tlen": item["var_tlen"].get(), "bend": item["var_bend"].get()}

    def rebuild_sections_list(self):
        if not self.sections_raw:
            return
        self.save_current_user_inputs()

        add_start, add_end = self.var_bevel_start.get(), self.var_bevel_end.get()
        try:
            w_start = float(self.var_bevel_start_w.get().replace(",", "."))
        except ValueError:
            w_start = 20.0
        try:
            w_end = float(self.var_bevel_end_w.get().replace(",", "."))
        except ValueError:
            w_end = 20.0

        self.active_sections = []
        belly_raw = next((s for s in self.sections_raw if s["name"] == "Belly"), None)
        orig_belly_len = belly_raw["len"] if belly_raw else 100.0

        for sec in self.sections_raw:
            if sec["name"] != "Belly":
                self.active_sections.append(dict(sec))
                continue
            sub_len = (w_start if add_start else 0.0) + (w_end if add_end else 0.0)
            if add_start:
                diff_c = next((s for s in self.sections_raw if s["name"] == "Diffuser C"), sec)
                self.active_sections.append({"name": "Belly Start Bevel", "d1": diff_c["d2"], "d2": sec["d1"],
                                             "len": w_start, "target_len": 20.0, "bend": 0.0, "angle": 0.0})
            belly_copy = dict(sec)
            belly_copy["len"] = max(10.0, orig_belly_len - sub_len)
            self.active_sections.append(belly_copy)
            if add_end:
                baffle_sec = next((s for s in self.sections_raw if s["name"] == "Baffle"), sec)
                self.active_sections.append({"name": "Belly End Bevel", "d1": sec["d2"], "d2": baffle_sec["d1"],
                                             "len": w_end, "target_len": 20.0, "bend": 0.0, "angle": 0.0})

        self._build_sidebar_controls()

    def _build_sidebar_controls(self):
        for child in self.panel_controls.winfo_children():
            child.destroy()

        fb = ttk.LabelFrame(self.panel_controls, text=" Raccordi pancia ", style="Section.TLabelframe", padding=(8, 4))
        fb.pack(fill=tk.X, pady=(0, 8))
        fb.columnconfigure(3, weight=1)
        ttk.Checkbutton(fb, text="Raccordo iniziale (diffusore C → pancia)", variable=self.var_bevel_start,
                        command=self.on_bevel_change).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(fb, text="Larghezza").grid(row=1, column=0, sticky="w", padx=(20, 0))
        e1 = ttk.Entry(fb, textvariable=self.var_bevel_start_w, width=7, justify="right")
        e1.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(fb, text="mm", style="Unit.TLabel").grid(row=1, column=2, sticky="w")
        e1.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        ttk.Checkbutton(fb, text="Raccordo finale (pancia → controcono)", variable=self.var_bevel_end,
                        command=self.on_bevel_change).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(fb, text="Larghezza").grid(row=3, column=0, sticky="w", padx=(20, 0))
        e2 = ttk.Entry(fb, textvariable=self.var_bevel_end_w, width=7, justify="right")
        e2.grid(row=3, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(fb, text="mm", style="Unit.TLabel").grid(row=3, column=2, sticky="w")
        e2.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        self.control_vars = []
        for sec in self.active_sections:
            name = sec["name"]
            title = SECTION_LABELS.get(name, name.replace("Belly Start Bevel", "Raccordo iniziale pancia")
                                       .replace("Belly End Bevel", "Raccordo finale pancia"))
            sf = ttk.LabelFrame(self.panel_controls, text=f" {title} ", style="Section.TLabelframe", padding=(8, 2, 8, 4))
            sf.pack(fill=tk.X, pady=3)

            saved = self.user_inputs.get(name, {})
            var_tlen = tk.StringVar(value=saved.get("tlen", f"{sec.get('target_len', sec['len'] / 2):.1f}"))
            var_bend = tk.StringVar(value=saved.get("bend", f"{sec.get('bend', 0.0):.1f}"))

            ttk.Label(sf, text="Lungh. pezzo").grid(row=0, column=0, sticky="w")
            ttk.Entry(sf, textvariable=var_tlen, width=7, justify="right").grid(row=0, column=1, padx=(6, 2), pady=2)
            ttk.Label(sf, text="mm", style="Unit.TLabel").grid(row=0, column=2, sticky="w", padx=(0, 10))
            ttk.Label(sf, text="Curva").grid(row=0, column=3, sticky="w")
            ttk.Entry(sf, textvariable=var_bend, width=6, justify="right").grid(row=0, column=4, padx=(6, 2), pady=2)
            ttk.Label(sf, text="°", style="Unit.TLabel").grid(row=0, column=5, sticky="w")

            lbl_info = ttk.Label(sf, text="", style="Info.TLabel")
            lbl_info.grid(row=1, column=0, columnspan=6, sticky="w")

            self.control_vars.append({"sec": sec, "var_tlen": var_tlen, "var_bend": var_bend, "lbl_info": lbl_info})
            var_tlen.trace_add("write", lambda *a: self.draw_2d_preview())
            var_bend.trace_add("write", lambda *a: self.draw_2d_preview())

    def on_bevel_change(self):
        self.rebuild_sections_list()
        self.draw_2d_preview()

    def _compute_exhaust_geometry(self):
        pieces_meta = []
        total_pre_belly_bend = 0.0
        for item in self.control_vars:
            if item["sec"]["name"] == "Belly":
                break
            try:
                total_pre_belly_bend += float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                pass

        for item in self.control_vars:
            sec = item["sec"]
            try:
                t_len = max(2.0, float(item["var_tlen"].get().replace(",", ".")))
            except ValueError:
                t_len = 30.0
            try:
                bend_deg = float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                bend_deg = 0.0

            total_len = sec["len"]
            pcs = max(1, round(total_len / t_len))
            seg_len = total_len / pcs
            d1, d2 = sec["d1"], sec["d2"]
            piece_bend = bend_deg / pcs
            item["lbl_info"].config(text=f"Totale {total_len:.1f} mm · {pcs} pezzi da {seg_len:.1f} mm · {piece_bend:.1f}°/pezzo")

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
            (cxs, cys), (cxe, cye) = joint_centers[i], joint_centers[i + 1]
            (n1x, n1y), (n2x, n2y) = joint_normals[i], joint_normals[i + 1]
            r1, r2 = pm["r1"], pm["r2"]
            segments.append({
                "sec_name": pm["sec_name"],
                "p1_top": (cxs + n1x * r1, cys + n1y * r1), "p1_bot": (cxs - n1x * r1, cys - n1y * r1),
                "p2_top": (cxe + n2x * r2, cye + n2y * r2), "p2_bot": (cxe - n2x * r2, cye - n2y * r2),
                "center_start": (cxs, cys), "center_end": (cxe, cye), "r1": r1, "r2": r2,
                "seg_len": pm["seg_len"], "miter_rad": math.radians(pm["bend_deg"]) / 2.0, "pcs": pm["pcs"],
            })
        return segments

    def draw_2d_preview(self):
        if not self.control_vars:
            return
        self.canvas_2d.delete("all")
        w = self.canvas_2d.winfo_width() or 950
        h = self.canvas_2d.winfo_height() or 650

        segments = self._compute_exhaust_geometry()
        if not segments:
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
        belly_pt = map_pt(belly_segs[len(belly_segs) // 2]["center_start"]) if belly_segs else map_pt(segments[-1]["center_end"])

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
        self.canvas_2d.create_text(flange_pt[0] + 20, flange_pt[1] - 50, text=f"{total_bend_deg:.1f}°",
                                   fill="#FB8C00", font=("Segoe UI", 9, "bold"))

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(16, 14, text=f"Sviluppo totale asse: {total_mm:.1f} mm  ·  {len(segments)} pezzi",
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
                                     selectbackground="#90CAF9", bd=1, width=30, exportselection=False)
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.lst_pieces.yview)
        self.lst_pieces.configure(yscrollcommand=sb.set)
        self.lst_pieces.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.lst_pieces.bind("<<ListboxSelect>>", lambda e: self._redraw_selected_pattern())

        ttk.Button(left, text="Stampa sagoma selezionata (PDF 1:1)", style="Primary.TButton",
                   command=self.export_pdf_1to1).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta sagoma selezionata (.dxf)", command=self.export_selected_dxf).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta tutte le sagome (.dxf)", style="Success.TButton",
                   command=self.export_dxf).pack(fill=tk.X, pady=3)

        self.canvas_pattern = tk.Canvas(right, bg="#ffffff", highlightthickness=1, highlightbackground="#CFD8DC")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind("<Configure>", lambda e: self._redraw_selected_pattern())

    def _generate_flat_patterns_from_segments(self, segments):
        prev_sel = self.lst_pieces.curselection()
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)

        counts = {}
        for seg in segments:
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            r1, r2, axial, miter = seg["r1"], seg["r2"], seg["seg_len"], seg["miter_rad"]
            diff_r = abs(r2 - r1)
            pat = {"name": f"{SECTION_LABELS.get(name, name)} - pezzo {counts[name]}",
                   "r1": r1, "r2": r2, "miter_rad": miter, "axial_len": axial, "is_cylinder": diff_r < 0.01}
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
            self.flat_patterns.append(pat)
            self.lst_pieces.insert(tk.END, pat["name"])

        if self.flat_patterns:
            idx = prev_sel[0] if prev_sel and prev_sel[0] < len(self.flat_patterns) else 0
            self.lst_pieces.selection_set(idx)
            self._redraw_selected_pattern()

    def _selected_pattern(self):
        sel = self.lst_pieces.curselection()
        if not sel or not self.flat_patterns:
            return None
        return self.flat_patterns[sel[0]]

    def _redraw_selected_pattern(self):
        pat = self._selected_pattern()
        if pat is None:
            return
        c = self.canvas_pattern
        c.delete("all")
        w = c.winfo_width() or 700
        h = c.winfo_height() or 550

        poly = pattern_outline(pat)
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
            info = (f"Sviluppo cilindro\n• Circonferenza: {2 * math.pi * pat['r1']:.2f} mm\n"
                    f"• Lunghezza asse: {pat['seg_len']:.2f} mm\n• Angolo taglio (miter): {math.degrees(pat['miter_rad']):.2f}°")
        else:
            c.create_polygon(flat, fill="#FEFBE9", outline="#6D4C41", width=2)
            info = (f"Sviluppo tronco di cono\n• Angolo di sviluppo: {pat['angle_deg']:.2f}°\n"
                    f"• Raggio interno: {pat['R_inner']:.2f} mm   • Raggio esterno: {pat['R_outer']:.2f} mm\n"
                    f"• Ø {2 * pat['r1']:.2f} → {2 * pat['r2']:.2f} mm, generatrice {pat['seg_len']:.2f} mm\n"
                    f"• Angolo taglio (miter): {math.degrees(pat['miter_rad']):.2f}°")
        c.create_text(20, 14, text=pat["name"], anchor="nw", font=("Segoe UI", 11, "bold"), fill="#1565C0")
        c.create_text(20, 40, text=info, anchor="nw", font=("Segoe UI", 9), fill="#37474F")

    def _create_dxf_doc(self):
        doc = ezdxf.new("R2010")
        doc.header["$MEASUREMENT"] = 1
        doc.header["$INSUNITS"] = 4
        return doc

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x):
        poly = pattern_outline(pat, num_pts=100)
        min_x = min(p[0] for p in poly)
        pts = [(offset_x + x - min_x, -y) for x, y in poly]
        msp.add_lwpolyline(pts, close=True)
        return max(p[0] for p in poly) - min_x

    def export_selected_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Libreria mancante", "Installa ezdxf con: pip install ezdxf")
            return
        pat = self._selected_pattern()
        if pat is None:
            return
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF", "*.dxf")],
                                                initialfile=f"{pat['name'].replace(' ', '_')}.dxf")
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
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF", "*.dxf")])
        if not filepath:
            return
        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        offset_x = 0.0
        for pat in self.flat_patterns:
            offset_x += self._add_pattern_to_dxf_space(msp, pat, offset_x) + 30.0
        doc.saveas(filepath)
        messagebox.showinfo("Esportazione DXF", f"Tutte le sagome esportate in:\n{filepath}")

    def export_pdf_1to1(self):
        if not HAS_REPORTLAB:
            messagebox.showerror("Libreria mancante", "Installa reportlab con: pip install reportlab")
            return
        pat = self._selected_pattern()
        if pat is None:
            return
        filepath = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                                initialfile=f"{pat['name'].replace(' ', '_')}_1a1.pdf")
        if not filepath:
            return

        mm = 2.83464567
        poly = pattern_outline(pat, num_pts=200)
        min_x, max_x = min(p[0] for p in poly), max(p[0] for p in poly)
        min_y, max_y = min(p[1] for p in poly), max(p[1] for p in poly)
        need_w, need_h = (max_x - min_x + 30) * mm, (max_y - min_y + 60) * mm

        page = A4
        if need_w > A4[0] or need_h > A4[1]:
            page = landscape(A4)
        oversize = need_w > page[0] or need_h > page[1]
        if oversize:
            page = (max(A4[0], need_w), max(A4[1], need_h))

        c = pdf_canvas.Canvas(filepath, pagesize=page)
        pw, ph = page
        c.setFont("Helvetica-Bold", 11)
        c.drawString(15 * mm, ph - 12 * mm, f"Sagoma scarico 2T - scala 1:1 - {pat['name']}")
        c.setFont("Helvetica", 9)
        if pat["is_cylinder"]:
            c.drawString(15 * mm, ph - 17 * mm,
                         f"Circonferenza {2 * math.pi * pat['r1']:.2f} mm | Lunghezza {pat['seg_len']:.2f} mm")
        else:
            c.drawString(15 * mm, ph - 17 * mm,
                         f"R interno {pat['R_inner']:.2f} mm | R esterno {pat['R_outer']:.2f} mm | Angolo {pat['angle_deg']:.2f}°")

        # barra di controllo 50 mm per verificare la stampa al 100%
        c.line(15 * mm, 10 * mm, 65 * mm, 10 * mm)
        c.line(15 * mm, 8 * mm, 15 * mm, 12 * mm)
        c.line(65 * mm, 8 * mm, 65 * mm, 12 * mm)
        c.drawString(68 * mm, 9 * mm, "50 mm - verifica scala di stampa")

        cx = pw / 2.0 - (min_x + max_x) / 2.0 * mm
        cy = (ph - 10 * mm) / 2.0 + (min_y + max_y) / 2.0 * mm
        path = c.beginPath()
        for i, (x, y) in enumerate(poly):
            px, py = cx + x * mm, cy - y * mm
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        c.drawPath(path, stroke=1, fill=0)
        c.showPage()
        c.save()

        msg = f"PDF in scala 1:1 generato:\n{filepath}"
        if oversize:
            msg += "\n\nLa sagoma è più grande di un A4: la pagina è stata ingrandita, stampala con un plotter o in modalità poster."
        messagebox.showinfo("Esportazione PDF 1:1", msg)


# =====================================================================
#  APPLICAZIONE
# =====================================================================

def setup_styles(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    base = ("Segoe UI", 9)
    style.configure(".", font=base)
    style.configure("TNotebook.Tab", padding=(14, 6), font=("Segoe UI", 10))
    style.configure("Section.TLabelframe", padding=8)
    style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"), foreground="#1565C0")
    style.configure("Unit.TLabel", foreground="#78909C")
    style.configure("Info.TLabel", foreground="#607D8B", font=("Segoe UI", 8))
    style.configure("Title.TLabel", font=("Segoe UI", 11, "bold"), foreground="#263238")
    style.configure("Card.TFrame", background="#ECEFF1", relief="flat")
    style.configure("CardTitle.TLabel", background="#ECEFF1", foreground="#607D8B", font=("Segoe UI", 8))
    style.configure("CardValue.TLabel", background="#ECEFF1", foreground="#0D47A1", font=("Segoe UI", 15, "bold"))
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
        root.geometry("1400x900")
        root.minsize(1200, 780)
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
        root.after(50, self.app1.calculate_exhaust)


if __name__ == "__main__":
    root = tk.Tk()
    app = CombinedApp(root)
    root.mainloop()

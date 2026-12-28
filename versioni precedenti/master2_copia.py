"""
2T Exhaust Designer & 2D Pattern Studio Pro
-------------------------------------------
Tab 1: calcolo dell'espansione per motori 2 tempi (motore di calcolo + GUI)
Tab 2: sviluppo sagome lamiera, export DXF / PDF 1:1

Il motore di calcolo (compute_exhaust) NON dipende dalla GUI: si puo' provare
anche da terminale con   python master.py --calc

Dipendenze opzionali:  pip install ezdxf reportlab
"""
import json
import math
import sys
from collections import namedtuple

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # permette di usare il solo motore di calcolo senza tkinter
    tk = filedialog = messagebox = ttk = None

try:
    import ezdxf
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdf_canvas
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


# ======================================================================
#  TABELLE, COSTANTI E SPECIFICA DEI PARAMETRI
# ======================================================================
R_GAS = 289.0        # J/(kg K) gas di scarico 2T (miscela ricca)
P_AMB = 101325.0     # Pa
AFR = 12.5           # rapporto aria/benzina medio a pieno carico (solo per la portata)

MODES = ["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"]
CHARACTERS = ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato / Standard", "Allungo Estremo (Volume Ridotto)"]
CRANKS = ["Bassa / Originale (~1.25:1)", "Media / Sport (~1.35:1)", "Alta / Spalle Piene (~1.50:1)"]
SILENCERS = ["Nessuno (scarico libero)", "Silenziatore Race corto", "Silenziatore Strada / Omologato"]
MATERIALS = ["Alluminio", "Ghisa"]
COOLINGS = ["Liquido (LC)", "Aria (AC)"]
PISTONS = ["Monofascia", "Bifascia"]

# rpm_off  : l'espansione viene accordata a target*(1+rpm_off) cosi' che al regime target
#            il picco di pressione di ritorno arrivi qualche grado PRIMA della chiusura scarico
# hdr_pct  : lunghezza header in % della lunghezza costruttiva
# beta     : lunghezza pancia / diametro pancia
# mach     : numero di Mach medio di progetto nello spillo
MODE_DATA = {
    "Strada Sportiva":      dict(rpm_off=0.00, hdr_pct=0.25, hdr_angle=2.5, baffle=22.0, mach=0.36,
                                 st_len=12.0, beta=0.60, egt=-35.0, k_belly=6900.0),
    "Pista / Racing":       dict(rpm_off=0.02, hdr_pct=0.22, hdr_angle=2.0, baffle=25.0, mach=0.45,
                                 st_len=10.5, beta=0.55, egt=0.0, k_belly=7500.0),
    "Pista Extreme / Drag": dict(rpm_off=0.05, hdr_pct=0.20, hdr_angle=1.5, baffle=28.0, mach=0.52,
                                 st_len=9.5, beta=0.45, egt=35.0, k_belly=8100.0),
}
CHAR_DATA = {
    CHARACTERS[0]: dict(baffle_d=-3.0, beta_mult=1.25, st_area=0.93, belly_mult=1.05),
    CHARACTERS[1]: dict(baffle_d=0.0, beta_mult=1.00, st_area=1.00, belly_mult=1.00),
    CHARACTERS[2]: dict(baffle_d=3.0, beta_mult=0.80, st_area=1.07, belly_mult=0.95),
}
CRANK_DATA = {"Bassa": dict(dr=0.90, egt=-12.0, k=0.985),
              "Media": dict(dr=0.95, egt=0.0, k=1.000),
              "Alta": dict(dr=1.00, egt=18.0, k=1.035)}
SILENCER_K = {"Nessuno": 1.00, "Race": 1.08, "Strada": 1.22}

# Suddivisione del diffusore: Header Trans, Diffuser A, B, C
STAGE_NAMES = ["Header Trans", "Diffuser A", "Diffuser B", "Diffuser C"]
STAGE_FRAC = [0.12, 0.26, 0.31, 0.31]   # frazione di lunghezza del diffusore
STAGE_MULT = [0.45, 0.80, 1.10, 1.40]   # angoli progressivi rispetto alla media

Param = namedtuple("Param", "key label default kind choices group tip")

GROUPS = [
    ("engine", "Motore & Distribuzione"),
    ("use", "Utilizzo & Carattere"),
    ("thermo", "Termodinamica reale"),
    ("geom", "Geometria & Taratura  (campi vuoti = calcolo automatico)"),
]

PARAM_SPECS = [
    Param("cc", "Cilindrata (cc)", "77.0", "entry", None, "engine",
          "Cilindrata totale. L'alesaggio viene ricavato da cilindrata e corsa."),
    Param("stroke", "Corsa albero (mm)", "39.2", "entry", None, "engine",
          "Corsa dell'albero motore. Serve per alesaggio e altezza reale delle luci."),
    Param("rod_len", "Interasse biella (mm)", "85.0", "entry", None, "engine",
          "Interasse della biella (AM6 ~85 mm). Serve per convertire la fasatura in altezza luce."),
    Param("comp_ratio", "Rapp. compress. geom. (:1)", "13.0", "entry", None, "engine",
          "Rapporto di compressione geometrico (dal PMS). Serve per il rapporto di espansione "
          "effettivo allo scarico, che influenza la temperatura dei gas."),
    Param("ex_dur", "Fasatura scarico (\u00b0)", "194", "entry", None, "engine",
          "Durata totale apertura luce di scarico in gradi albero."),
    Param("tr_dur", "Fasatura travasi (\u00b0)", "128", "entry", None, "engine",
          "Durata totale apertura travasi in gradi albero. Blowdown = (scarico - travasi) / 2."),
    Param("ex_area", "Area luce scarico (mm\u00b2)", "510", "entry", None, "engine",
          "Area massima della finestra di scarico (larghezza x altezza)."),
    Param("target_rpm", "Regime picco target (RPM)", "12500", "entry", None, "engine",
          "Regime a cui vuoi il picco di potenza."),
    Param("flange_d", "Diametro flangia (mm)", "28.0", "entry", None, "engine",
          "Diametro interno all'attacco cilindro-espansione. Di norma 1.0-1.25 volte l'area della luce."),
    Param("int_duct", "Lung. condotto int. (mm)", "40.0", "entry", None, "engine",
          "Distanza dal bordo alto della luce alla flangia. Viene sottratta alla lunghezza accordata."),

    Param("mode", "Tipologia utilizzo", MODES[1], "combo", MODES, "use",
          "Cambia regime di accordo, angolo cono di ritorno, Mach nello spillo, lunghezza header."),
    Param("character", "Carattere erogazione", CHARACTERS[1], "combo", CHARACTERS, "use",
          "Tiro ai medi: cono di ritorno piu' dolce, pancia piu' lunga, spillo piu' piccolo. "
          "Allungo: il contrario."),
    Param("silencer", "Silenziatore", SILENCERS[1], "combo", SILENCERS, "use",
          "Un silenziatore restrittivo richiede uno spillo piu' grande a parita' di contropressione."),
    Param("crank_comp", "Precompress. carter", CRANKS[1], "combo", CRANKS, "use",
          "Piu' precompressione = maggiore portata di gas (rapporto di lavaggio) e EGT piu' alta."),

    Param("squish", "Altezza squish (mm)", "0.8", "entry", None, "thermo",
          "Non cambia le misure dell'espansione: usato solo come controllo di plausibilita'."),
    Param("material", "Materiale cilindro", MATERIALS[0], "combo", MATERIALS, "thermo",
          "La ghisa trattiene piu' calore: EGT leggermente piu' alta."),
    Param("cooling", "Raffreddamento", COOLINGS[0], "combo", COOLINGS, "thermo",
          "Raffreddamento ad aria: EGT piu' alta."),
    Param("piston", "Tipo pistone", PISTONS[0], "combo", PISTONS, "thermo",
          "Pistone monofascia: EGT leggermente piu' alta."),
    Param("ambient_t", "Temp. aria ambiente (\u00b0C)", "20", "entry", None, "thermo",
          "Temperatura dell'aria: serve per la densita' (portata) e il raffreddamento dei gas lungo il tubo."),
    Param("egt_meas", "EGT misurata (\u00b0C)", "", "entry", None, "thermo",
          "OPZIONALE. Se hai una termocoppia in flangia inserisci qui il valore misurato: "
          "e' molto piu' affidabile della stima."),

    Param("target_diff_angle", "Angolo medio diffusore (\u00b0)", "8.5", "entry", None, "geom",
          "Angolo incluso medio del diffusore (header escluso). Tipico 7-10\u00b0. "
          "E' un VINCOLO: le lunghezze e il Ø pancia vengono calcolati per rispettarlo."),
    Param("hdr_angle", "Angolo header (\u00b0)", "", "entry", None, "geom",
          "Conicita' dell'header (angolo incluso). Vuoto = automatico secondo la tipologia."),
    Param("baffle_angle", "Angolo cono ritorno (\u00b0)", "", "entry", None, "geom",
          "Angolo incluso del cono di ritorno (baffle). Vuoto = automatico."),
    Param("stinger_d", "\u00d8 spillo (mm)", "", "entry", None, "geom",
          "Diametro interno dello spillo. Vuoto = calcolato dalla portata dei gas (Mach di progetto)."),
    Param("stinger_len", "Lung. spillo (mm)", "", "entry", None, "geom",
          "Lunghezza dello spillo. Vuoto = multiplo del diametro secondo la tipologia."),
    Param("calib", "Taratura lunghezza (%)", "0", "entry", None, "geom",
          "Correzione empirica della lunghezza accordata. Se il banco ti dice che l'espansione "
          "lavora troppo in alto: +%, troppo in basso: -%."),
]
SPEC_BY_KEY = {p.key: p for p in PARAM_SPECS}
DEFAULTS = {p.key: p.default for p in PARAM_SPECS}


# ======================================================================
#  FUNZIONI DI SUPPORTO
# ======================================================================
class InputError(ValueError):
    """Errore nei dati di ingresso (messaggio gia' leggibile dall'utente)."""


def piston_x(theta_deg, stroke, rod):
    """Distanza (mm) del cielo del pistone dal PMS a theta gradi dopo il PMS."""
    r = stroke / 2.0
    th = math.radians(theta_deg)
    s = r * math.sin(th)
    return r * (1.0 - math.cos(th)) + rod - math.sqrt(max(rod * rod - s * s, 0.0))


def gamma_exh(t_k):
    """Rapporto dei calori specifici del gas di scarico in funzione della temperatura."""
    return min(1.40, max(1.25, 1.36 - 5.0e-5 * (t_k - 300.0)))


def sound_speed(t_k, gamma=None):
    g = gamma_exh(t_k) if gamma is None else gamma
    return math.sqrt(g * R_GAS * t_k)


def _tan_half(deg):
    return math.tan(math.radians(deg) / 2.0)


def section_angle(d1, d2, length):
    """Angolo incluso (gradi) di un tronco di cono."""
    if length <= 0:
        return 0.0
    return 2.0 * math.degrees(math.atan(abs(d2 - d1) / (2.0 * length)))


def frustum_volume(d1, d2, length):
    """Volume in mm3 di un tronco di cono."""
    return math.pi * length / 12.0 * (d1 * d1 + d1 * d2 + d2 * d2)


def _num(params, key, lo=None, hi=None, optional=False):
    label = SPEC_BY_KEY[key].label
    raw = params.get(key, DEFAULTS[key])
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if optional:
            return None
        raise InputError(f"Manca il valore di \u00ab{label}\u00bb")
    try:
        val = float(str(raw).replace(",", "."))
    except ValueError:
        raise InputError(f"Valore non numerico per \u00ab{label}\u00bb: {raw!r}")
    if lo is not None and val < lo:
        raise InputError(f"\u00ab{label}\u00bb deve essere almeno {lo:g}")
    if hi is not None and val > hi:
        raise InputError(f"\u00ab{label}\u00bb deve essere al massimo {hi:g}")
    return val


def normalize_params(params):
    """Parametri 'puliti' da salvare nel progetto (numeri dove possibile)."""
    out = {}
    for p in PARAM_SPECS:
        raw = params.get(p.key, p.default)
        if p.kind == "entry":
            if raw is None or str(raw).strip() == "":
                out[p.key] = ""
            else:
                try:
                    out[p.key] = float(str(raw).replace(",", "."))
                except ValueError:
                    out[p.key] = str(raw)
        else:
            out[p.key] = str(raw)
    return out


def diffuser_stages(d_start, length, th_avg):
    """
    Divide il diffusore in 4 coni ad angolo progressivo (piccolo vicino all'header,
    piu' aperto verso la pancia) mantenendo ESATTAMENTE l'angolo medio richiesto.
    Ritorna lista di (nome, d1, d2, lunghezza, angolo_incluso).
    """
    target = _tan_half(th_avg)

    def f(s):
        return sum(fr * math.tan(math.radians(s * m * th_avg) / 2.0)
                   for fr, m in zip(STAGE_FRAC, STAGE_MULT)) - target

    lo, hi = 0.2, 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
    s = 0.5 * (lo + hi)

    stages = []
    d = d_start
    for name, fr, m in zip(STAGE_NAMES, STAGE_FRAC, STAGE_MULT):
        ang = s * m * th_avg
        seg_len = fr * length
        d2 = d + 2.0 * seg_len * _tan_half(ang)
        stages.append([name, d, d2, seg_len, ang])
        d = d2
    return stages


# ======================================================================
#  MOTORE DI CALCOLO
# ======================================================================
def compute_exhaust(params):
    """
    Calcola la geometria dell'espansione.
    params: dict {chiave: valore} (stringhe o numeri). Ritorna il dict del progetto
    (stesso formato JSON usato dallo Studio Sagoma 2D) piu' 'derived', 'timing', 'warnings'.
    Solleva InputError se i dati non sono validi o la geometria non e' realizzabile.
    """
    warns = []

    def add(level, text):
        warns.append((level, text))

    # ---------------- ingressi ----------------
    cc = _num(params, "cc", 5, 2000)
    stroke = _num(params, "stroke", 10, 200)
    rod_len = _num(params, "rod_len", 20, 400)
    cr_geo = _num(params, "comp_ratio", 4, 30)
    ex_dur = _num(params, "ex_dur", 120, 260)
    tr_dur = _num(params, "tr_dur", 80, 250)
    ex_area = _num(params, "ex_area", 20, 10000)
    target_rpm = _num(params, "target_rpm", 2000, 30000)
    flange_d = _num(params, "flange_d", 8, 150)
    int_duct = _num(params, "int_duct", 0, 300)
    squish = _num(params, "squish", 0.05, 10)
    amb_c = _num(params, "ambient_t", -30, 60)
    egt_meas = _num(params, "egt_meas", 200, 1100, optional=True)
    th_target = _num(params, "target_diff_angle", 3, 16)
    hdr_ovr = _num(params, "hdr_angle", 0, 8, optional=True)
    baf_ovr = _num(params, "baffle_angle", 10, 45, optional=True)
    st_d_ovr = _num(params, "stinger_d", 4, 80, optional=True)
    st_len_ovr = _num(params, "stinger_len", 5, 600, optional=True)
    calib = _num(params, "calib", -30, 30)

    mode = str(params.get("mode", MODES[1]))
    character = str(params.get("character", CHARACTERS[1]))
    silencer = str(params.get("silencer", SILENCERS[1]))
    crank = str(params.get("crank_comp", CRANKS[1]))
    mat = str(params.get("material", MATERIALS[0]))
    cooling = str(params.get("cooling", COOLINGS[0]))
    piston = str(params.get("piston", PISTONS[0]))

    if tr_dur >= ex_dur:
        raise InputError("La fasatura dei travasi deve essere minore di quella di scarico.")
    if rod_len < stroke * 0.9:
        raise InputError("L'interasse biella e' troppo corto rispetto alla corsa.")

    md = MODE_DATA.get(mode, MODE_DATA[MODES[1]])
    ch = CHAR_DATA.get(character, CHAR_DATA[CHARACTERS[1]])
    ck = CRANK_DATA["Bassa" if "Bassa" in crank else ("Alta" if "Alta" in crank else "Media")]
    sil_k = SILENCER_K["Nessuno" if "Nessuno" in silencer else ("Strada" if "Strada" in silencer else "Race")]

    # ---------------- geometria cilindro e luci ----------------
    bore = math.sqrt(4.0 * cc * 1000.0 / (math.pi * stroke))
    a_piston = math.pi * bore * bore / 4.0                       # mm2
    x_eo = piston_x(180.0 - ex_dur / 2.0, stroke, rod_len)       # mm dal PMS al bordo alto luce
    h_port = stroke - x_eo                                       # altezza luce sopra il PMI
    if h_port < 2.0:
        raise InputError("Fasatura di scarico troppo bassa: la luce risulta quasi inesistente.")
    w_port = ex_area / h_port
    blowdown = (ex_dur - tr_dur) / 2.0

    v_clear = cc / (cr_geo - 1.0)                                # cc
    cr_eff = 1.0 + (a_piston * x_eo / 1000.0) / v_clear          # rapporto di compress. dopo chiusura scarico

    # ---------------- temperatura gas ----------------
    if egt_meas is not None:
        egt = egt_meas
        egt_estimated = False
    else:
        egt = 548.0 + 3.2 * blowdown + md["egt"] + ck["egt"] - 12.0 * (cr_eff - 7.5)
        if mat == "Ghisa":
            egt += 20.0
        if cooling.startswith("Aria"):
            egt += 25.0
        if piston == "Monofascia":
            egt += 10.0
        egt = min(900.0, max(350.0, egt))
        egt_estimated = True

    t0 = egt + 273.15
    t_amb = amb_c + 273.15
    t1 = t_amb + (t0 - t_amb) * 0.62          # temperatura a fine cono di ritorno (il tubo cede calore)
    gm = gamma_exh(0.5 * (t0 + t1))

    def t_of_s(s):                              # profilo lineare lungo l'espansione (s = x / Lt)
        return max(t_amb + 100.0, t0 - (t0 - t1) * s)

    def a_of_s(s):
        return math.sqrt(gm * R_GAS * t_of_s(s))

    def inv_a_integral(s_end, n=200):
        if s_end <= 0:
            return 0.0
        h = s_end / n
        tot = 0.5 * (1.0 / a_of_s(0.0) + 1.0 / a_of_s(s_end))
        for i in range(1, n):
            tot += 1.0 / a_of_s(i * h)
        return tot * h

    a_h = 1.0 / inv_a_integral(1.0)             # velocita' media (armonica) lungo il percorso dell'onda
    a_flange = sound_speed(t0, gm)

    # ---------------- lunghezza accordata ----------------
    rpm_eff = target_rpm * (1.0 + md["rpm_off"])
    l_raw = ex_dur * a_h * 1000.0 / (12.0 * rpm_eff)
    l_tuned = l_raw * (1.0 + calib / 100.0)
    l_build = l_tuned - int_duct
    if l_build < 150.0:
        raise InputError(f"Lunghezza costruttiva troppo corta ({l_build:.0f} mm): controlla regime, fasatura e condotto interno.")

    # ---------------- spillo (da portata dei gas) ----------------
    rho_amb = P_AMB / (287.0 * t_amb)
    m_dot = rho_amb * (cc * 1e-6) * (target_rpm / 60.0) * ck["dr"] * (1.0 + 1.0 / AFR)   # kg/s
    t_st = t_of_s(1.15)
    a_st = sound_speed(t_st)
    rho_st = 1.12 * P_AMB / (R_GAS * t_st)
    a_flange_area = math.pi * flange_d * flange_d / 4.0
    a_st_mm2 = m_dot / (rho_st * md["mach"] * a_st) * 1e6 * sil_k * ch["st_area"]
    a_st_mm2 = min(max(a_st_mm2, 0.14 * a_flange_area), 0.32 * a_flange_area)
    d_st = math.sqrt(4.0 * a_st_mm2 / math.pi)
    st_auto = st_d_ovr is None
    if not st_auto:
        d_st = st_d_ovr
    l_st = st_len_ovr if st_len_ovr is not None else md["st_len"] * d_st
    mach_st = m_dot / (rho_st * (math.pi * d_st * d_st / 4.0 * 1e-6) * a_st)

    # ---------------- angoli ----------------
    hdr_angle = hdr_ovr if hdr_ovr is not None else md["hdr_angle"]
    baf_angle = baf_ovr if baf_ovr is not None else min(45.0, max(12.0, md["baffle"] + ch["baffle_d"]))
    t_b = _tan_half(baf_angle)
    t_h = _tan_half(hdr_angle) if hdr_angle > 0 else 1e-6

    # ---------------- limiti sul diametro pancia (regola empirica sul volume) ----------------
    k_belly = md["k_belly"] * ck["k"] * ch["belly_mult"]
    a_rule = cc * k_belly / (l_tuned / 10.0)
    d_rule = math.sqrt(4.0 * a_rule / math.pi)
    d_max = max(1.12 * d_rule, 3.0 * flange_d)
    d_min = min(max(3.0 * flange_d, 0.88 * d_rule), d_max)

    # ---------------- chiusura della geometria sulla lunghezza accordata ----------------
    # Lt = L_header + L_diffusore + L_pancia + L_baffle/2     (L_pancia = beta * D)
    beta = md["beta"] * ch["beta_mult"]
    l_h = md["hdr_pct"] * l_build

    def solve_d(l_h_, th_, beta_):
        d_he_ = flange_d + 2.0 * l_h_ * t_h
        t_d = _tan_half(th_)
        num = l_build - l_h_ + d_he_ / (2.0 * t_d) + d_st / (4.0 * t_b)
        den = 1.0 / (2.0 * t_d) + 1.0 / (4.0 * t_b) + beta_
        return num / den, d_he_

    th = th_target
    big_d, d_he = solve_d(l_h, th, beta)

    if big_d > d_max:
        big_d = d_max
        l_baf_tmp = (big_d - d_st) / (2.0 * t_b)
        l_d_needed = l_build - l_h - l_baf_tmp / 2.0 - beta * big_d
        th = th_target
        if l_d_needed > 1.0 and big_d > d_he:
            th_new = 2.0 * math.degrees(math.atan((big_d - d_he) / 2.0 / l_d_needed))
            th = max(th_new, 0.75 * th_target)
        # se avanza ancora lunghezza, la pancia non deve diventare lunghissima: l'eccesso va sull'header
        for _ in range(8):
            d_he = flange_d + 2.0 * l_h * t_h
            l_d_try = (big_d - d_he) / (2.0 * _tan_half(th))
            residual = l_build - l_h - l_d_try - l_baf_tmp / 2.0
            excess = residual - 1.0 * big_d
            if excess <= 1.0 or l_h >= 0.38 * l_build - 0.5:
                break
            l_h = min(l_h + excess, 0.38 * l_build)
        add("info", f"Pancia limitata a \u00d8{big_d:.1f} mm (regola sul volume): "
                    f"angolo diffusore ricalcolato a {th:.1f}\u00b0 (target {th_target:.1f}\u00b0).")
    elif big_d < d_min:
        big_d = d_min
        l_h = min(l_h, 0.14 * l_build)
        d_he = flange_d + 2.0 * l_h * t_h
        beta = min(beta, 0.30)
        l_baf_tmp = (big_d - d_st) / (2.0 * t_b)
        l_d_needed = l_build - l_h - l_baf_tmp / 2.0 - beta * big_d
        if l_d_needed > 1.0 and big_d > d_he:
            th = min(16.0, 2.0 * math.degrees(math.atan((big_d - d_he) / 2.0 / l_d_needed)))
        else:
            th = 16.0
        add("warn" if abs(th - th_target) > 0.6 else "info",
            f"Con l'angolo target di {th_target:.1f}\u00b0 la geometria non chiude con una pancia adeguata: "
            f"pancia portata a \u00d8{big_d:.1f} mm, header accorciato, angolo diffusore ricalcolato a {th:.1f}\u00b0.")

    if big_d <= d_he * 1.3 or d_st >= big_d * 0.6:
        raise InputError("Geometria non realizzabile con questi dati (pancia troppo piccola rispetto a header/spillo).")

    l_d = (big_d - d_he) / (2.0 * _tan_half(th))
    l_baf = (big_d - d_st) / (2.0 * t_b)
    l_belly = l_build - l_h - l_d - l_baf / 2.0
    if l_belly < 10.0:
        add("warn", f"La pancia risulta di soli {max(l_belly, 0):.0f} mm: portata a 10 mm, "
                    f"la lunghezza accordata reale supera di {10.0 - l_belly:.0f} mm quella teorica.")
        l_belly = 10.0

    stages = diffuser_stages(d_he, l_d, th)
    stages[-1][2] = big_d
    stage_angles = [s_[4] for s_ in stages]

    # ---------------- sezioni (compatibili con lo Studio Sagoma 2D) ----------------
    sections = [{"name": "Header", "d1": flange_d, "d2": d_he, "len": l_h, "target_len": 30.0,
                 "bend": 0.0, "angle": section_angle(flange_d, d_he, l_h)}]
    target_len_map = {"Header Trans": 15.0, "Diffuser A": 34.0, "Diffuser B": 35.0, "Diffuser C": 50.0}
    for name, d1, d2, seg_len, ang in stages:
        sections.append({"name": name, "d1": d1, "d2": d2, "len": seg_len,
                         "target_len": target_len_map[name], "bend": 0.0,
                         "angle": section_angle(d1, d2, seg_len)})
    sections += [
        {"name": "Belly", "d1": big_d, "d2": big_d, "len": l_belly, "target_len": 80.0, "bend": 0.0, "angle": 0.0},
        {"name": "Baffle", "d1": big_d, "d2": d_st, "len": l_baf, "target_len": 60.0, "bend": 0.0,
         "angle": section_angle(big_d, d_st, l_baf)},
        {"name": "Stinger", "d1": d_st, "d2": d_st, "len": l_st, "target_len": 100.0, "bend": 0.0, "angle": 0.0},
    ]

    # ---------------- diagramma di fase (al regime target) ----------------
    def theta_at(x_mm, rpm):
        s = x_mm / l_tuned
        t_one_way = (l_tuned / 1000.0 / (1.0 + calib / 100.0)) * inv_a_integral(s)
        return 12.0 * rpm * t_one_way

    x_ds = int_duct + l_h                  # inizio diffusore
    x_be = x_ds + l_d                      # inizio pancia
    x_bend = x_be + l_belly                # inizio cono di ritorno
    x_mid = x_bend + l_baf / 2.0           # centro cono di ritorno (= Lt)
    x_end = x_bend + l_baf
    timing = {
        "eo": 0.0, "to": blowdown, "bdc": ex_dur / 2.0, "tc": ex_dur - blowdown, "ec": ex_dur,
        "suction_start": theta_at(x_ds, target_rpm), "suction_end": theta_at(x_be, target_rpm),
        "plug_start": theta_at(x_bend, target_rpm), "plug_mid": theta_at(x_mid, target_rpm),
        "plug_end": theta_at(x_end, target_rpm),
    }

    # ---------------- grandezze derivate ----------------
    vol_mm3 = sum(frustum_volume(s_["d1"], s_["d2"], s_["len"]) for s_ in sections)
    area_ratio = (big_d / flange_d) ** 2
    total_len = sum(s_["len"] for s_ in sections)
    derived = {
        "bore": bore, "piston_area": a_piston, "x_eo": x_eo, "port_height": h_port, "port_width": w_port,
        "port_width_ratio": w_port / bore, "port_height_ratio": h_port / stroke, "blowdown": blowdown,
        "cr_eff": cr_eff, "v_clear": v_clear, "egt": egt, "egt_estimated": egt_estimated,
        "t_flange_k": t0, "t_end_k": t1, "gamma": gm, "a_flange": a_flange, "a_mean": a_h,
        "rpm_eff": rpm_eff, "rpm_off_pct": md["rpm_off"] * 100.0, "l_raw": l_raw, "l_tuned": l_tuned,
        "l_build": l_build, "int_duct": int_duct, "header_len": l_h, "header_angle": hdr_angle,
        "d_header_end": d_he, "diff_len": l_d, "diff_angle": th, "diff_angle_target": th_target,
        "stage_angles": stage_angles, "belly_d": big_d, "belly_len": l_belly, "belly_area_ratio": area_ratio,
        "belly_rule_d": d_rule, "baffle_angle": baf_angle, "baffle_len": l_baf, "stinger_d": d_st,
        "stinger_len": l_st, "stinger_area_ratio": (math.pi * d_st * d_st / 4.0) / a_flange_area,
        "stinger_mach": mach_st, "m_dot": m_dot, "total_len": total_len, "volume_l": vol_mm3 / 1e6,
        "volume_ratio": vol_mm3 / 1e3 / cc, "flange_to_port_area": a_flange_area / ex_area,
        "x_marks": {"diffuser_start": x_ds, "belly_start": x_be, "belly_end": x_bend,
                    "tuned": x_mid, "baffle_end": x_end},
    }

    # ---------------- verifiche ----------------
    r_fp = derived["flange_to_port_area"]
    if r_fp < 0.9:
        add("warn", f"Flangia piccola: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Strozza lo scarico.")
    elif r_fp > 1.4:
        add("warn", f"Flangia molto grande: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Riduce l'intensita' dell'onda.")
    else:
        add("ok", f"Flangia/luce: rapporto aree {r_fp:.2f} (ideale 1.0-1.25).")

    pw = derived["port_width_ratio"]
    if pw > 0.72:
        add("warn", f"Luce di scarico larga {w_port:.1f} mm = {pw*100:.0f}% dell'alesaggio ({bore:.1f} mm): "
                    f"oltre ~70% e' difficile da realizzare. Controlla area e fasatura.")
    else:
        add("ok", f"Luce scarico: {h_port:.1f} mm di altezza x {w_port:.1f} mm di larghezza ({pw*100:.0f}% dell'alesaggio).")

    if blowdown < 20 or blowdown > 45:
        add("warn", f"Blowdown di {blowdown:.0f}\u00b0 fuori dal campo tipico (25-40\u00b0).")
    else:
        add("ok", f"Blowdown {blowdown:.0f}\u00b0 nel campo tipico.")

    if abs(th - th_target) > 0.25:
        add("info", f"Angolo medio diffusore {th:.1f}\u00b0 (target {th_target:.1f}\u00b0): adattato per chiudere la lunghezza.")
    else:
        add("ok", f"Angolo medio diffusore {th:.1f}\u00b0 come richiesto; coni a {', '.join(f'{a:.1f}' for a in stage_angles)}\u00b0.")
    if stage_angles[-1] > 14.0:
        add("warn", f"L'ultimo cono del diffusore e' a {stage_angles[-1]:.1f}\u00b0: oltre ~14\u00b0 il flusso tende a staccarsi.")

    if 9.0 <= area_ratio <= 15.0:
        add("ok", f"Rapporto aree pancia/flangia {area_ratio:.1f} (tipico 9-15).")
    else:
        add("warn", f"Rapporto aree pancia/flangia {area_ratio:.1f} fuori dal campo tipico 9-15.")

    add("info", f"Spillo \u00d8{d_st:.1f} mm ({'calcolato' if st_auto else 'impostato'}): Mach medio {mach_st:.2f}, "
                f"area = {derived['stinger_area_ratio']*100:.0f}% della flangia.")
    if mach_st > 0.65:
        add("warn", "Spillo molto piccolo per la portata: rischio di strozzatura e contropressione eccessiva.")
    if l_belly < 0.2 * big_d:
        add("warn", f"Pancia molto corta ({l_belly:.0f} mm, {l_belly/big_d:.2f} x \u00d8).")

    t = timing
    add("info", f"Al regime target la depressione riflessa rientra da {t['suction_start']:.0f}\u00b0 a {t['suction_end']:.0f}\u00b0 "
                f"dopo l'apertura scarico (travasi a {t['to']:.0f}\u00b0).")
    add("info", f"Picco di pressione del cono di ritorno a {t['plug_mid']:.0f}\u00b0, chiusura scarico a {t['ec']:.0f}\u00b0 "
                f"(anticipo {t['ec'] - t['plug_mid']:.0f}\u00b0; l'espansione e' accordata a {rpm_eff:.0f} RPM).")

    if egt_estimated:
        add("info", f"EGT stimata {egt:.0f} \u00b0C (empirica). Con una misura reale in flangia il calcolo migliora.")
    if squish < 0.5:
        add("warn", f"Squish {squish:.2f} mm molto stretto: rischio contatto pistone-testa.")
    elif squish > 1.8:
        add("info", f"Squish {squish:.2f} mm piuttosto aperto (non influenza l'espansione).")
    if calib != 0:
        add("info", f"Taratura lunghezza attiva: {calib:+.1f}%.")

    results = {
        "tuned_length_theory": l_tuned, "tuned_length_build": l_build, "belly_diameter": big_d,
        "stinger_diameter": d_st, "diffuser_angle": th, "egt_flange": egt, "wave_speed": a_h,
        "tuned_rpm": rpm_eff,
    }
    return {
        "project_name": f"{cc:.0f}cc_{mode.replace(' ', '_').replace('/', '')}",
        "version": 2,
        "parameters": normalize_params(params),
        "results": results,
        "sections": sections,
        "derived": derived,
        "timing": timing,
        "warnings": warns,
    }


def format_report(data):
    """Report di testo leggibile."""
    d, r, t = data["derived"], data["results"], data["timing"]
    p = {k: (f"{v:g}" if isinstance(v, float) else v) for k, v in data["parameters"].items()}
    lines = [
        "=== ESPANSIONE 2T - REPORT DI CALCOLO ===",
        f"Motore: {p['cc']} cc | alesaggio {d['bore']:.1f} x corsa {p['stroke']} mm | biella {p['rod_len']} mm",
        f"Utilizzo: {p['mode']} | Carattere: {p['character']}",
        f"Silenziatore: {p['silencer']} | Carter: {p['crank_comp']}",
        f"Cilindro: {p['material']} - {p['cooling']} | Pistone: {p['piston']} | Squish: {p['squish']} mm",
        "",
        "--- LUCI E TERMODINAMICA ---",
        f"Scarico {p['ex_dur']}\u00b0 / Travasi {p['tr_dur']}\u00b0 | Blowdown: {d['blowdown']:.1f}\u00b0",
        f"Luce scarico: {d['port_height']:.1f} x {d['port_width']:.1f} mm ({d['port_width_ratio']*100:.0f}% alesaggio)",
        f"Compressione effettiva allo scarico: {d['cr_eff']:.2f}:1",
        f"EGT flangia: {d['egt']:.0f} \u00b0C ({'stimata' if d['egt_estimated'] else 'misurata'}) | fine espansione: {d['t_end_k']-273.15:.0f} \u00b0C",
        f"Velocita' del suono in flangia: {d['a_flange']:.0f} m/s | media sul percorso: {d['a_mean']:.0f} m/s (gamma {d['gamma']:.3f})",
        f"Regime di accordo: {d['rpm_eff']:.0f} RPM (target {p['target_rpm']} + {d['rpm_off_pct']:.0f}%)",
        "",
        "--- GEOMETRIA (DIAMETRO INIZIALE -> FINALE | LUNGHEZZA | ANGOLO INCLUSO) ---",
    ]
    for s in data["sections"]:
        lines.append(f"{s['name']:<14}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | {s['len']:7.2f} mm | {s['angle']:6.2f}\u00b0")
    lines += [
        "",
        "--- RIEPILOGO ---",
        f"Lunghezza accordata (bordo luce -> centro cono ritorno): {d['l_tuned']:.1f} mm",
        f"Lunghezza costruttiva (flangia -> centro cono ritorno):  {d['l_build']:.1f} mm",
        f"Lunghezza totale flangia -> fine spillo: {d['total_len']:.1f} mm",
        f"Diametro pancia: {d['belly_d']:.1f} mm (rapporto aree {d['belly_area_ratio']:.1f}) | spillo: {d['stinger_d']:.1f} mm",
        f"Volume espansione: {d['volume_l']:.2f} L ({d['volume_ratio']:.0f} x cilindrata)",
        "",
        "--- DIAGRAMMA DI FASE (gradi dopo apertura scarico, regime target) ---",
        f"Travasi aprono {t['to']:.0f}\u00b0 | PMI {t['bdc']:.0f}\u00b0 | travasi chiudono {t['tc']:.0f}\u00b0 | scarico chiude {t['ec']:.0f}\u00b0",
        f"Depressione riflessa: {t['suction_start']:.0f}\u00b0 -> {t['suction_end']:.0f}\u00b0",
        f"Pressione di ritorno: {t['plug_start']:.0f}\u00b0 -> {t['plug_end']:.0f}\u00b0 (centro {t['plug_mid']:.0f}\u00b0)",
        "",
        "--- VERIFICHE ---",
    ]
    tag = {"ok": "[OK]  ", "info": "[i]   ", "warn": "[!]   ", "err": "[ERR] "}
    for lvl, txt in data["warnings"]:
        lines.append(tag.get(lvl, "") + txt)
    lines += ["", "Nota: modello empirico di PRIMA approssimazione. Per la messa a punto finale servono",
              "prove al banco: usa il campo 'Taratura lunghezza' per correggere in base ai risultati."]
    return "\n".join(lines)


# ======================================================================
#  GUI - TAB 1 : CALCOLATORE ESPANSIONE
# ======================================================================
ACCENT = "#1976D2"
LEVEL_COLOR = {"ok": "#2E7D32", "info": "#1565C0", "warn": "#EF6C00", "err": "#C62828"}
SECTION_COLOR = {
    "Header": "#90CAF9", "Header Trans": "#80DEEA", "Diffuser A": "#80CBC4", "Diffuser B": "#A5D6A7",
    "Diffuser C": "#C5E1A5", "Belly": "#FFE082", "Baffle": "#FFCC80", "Stinger": "#EF9A9A",
}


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


class ExhaustCalculatorApp:
    KPI = [("tuned", "Lunghezza accordata"), ("belly", "\u00d8 pancia"), ("stinger", "\u00d8 spillo"),
           ("diff", "Angolo diffusore"), ("egt", "EGT flangia"), ("wave", "Velocita' onda media")]

    def __init__(self, parent, app2_ref=None):
        self.parent = parent
        self.app2_ref = app2_ref
        self.calculated_data = None
        self.vars = {}
        self._after_id = None
        self.var_auto = tk.BooleanVar(value=True)
        self.var_true_scale = tk.BooleanVar(value=True)
        self._build_ui()
        self.calculate_exhaust(sync_to_app2=False, silent=True)

    # ------------------------------------------------------------------
    #  costruzione interfaccia
    # ------------------------------------------------------------------
    def _build_ui(self):
        style = ttk.Style()
        style.configure("Header.TLabelframe.Label", font=("Segoe UI", 10, "bold"), foreground=ACCENT)

        paned = ttk.PanedWindow(self.parent, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=0)
        paned.add(right, weight=1)
        self._build_inputs(left)
        self._build_results(right)

    def _build_inputs(self, left):
        # barra pulsanti in basso (impacchettata per prima, cosi' resta sempre visibile)
        bar = ttk.Frame(left)
        bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))

        btn_calc = tk.Button(
            bar, text="CALCOLA MISURE ESPANSIONE", font=("Segoe UI", 11, "bold"), bg="#2196F3", fg="white",
            activebackground="#1565C0", activeforeground="white", bd=0, padx=15, pady=8, cursor="hand2",
            command=self.calculate_exhaust,
        )
        btn_calc.pack(fill=tk.X, padx=8, pady=(0, 4))

        row2 = ttk.Frame(bar)
        row2.pack(fill=tk.X, padx=8)
        ttk.Button(row2, text="Ripristina esempio TPR 77 AM6", command=self.reset_defaults).pack(side=tk.LEFT)
        ttk.Button(row2, text="Carica progetto (.json)", command=self.load_project_file).pack(side=tk.LEFT, padx=6)
        ttk.Checkbutton(row2, text="Ricalcolo automatico", variable=self.var_auto).pack(side=tk.RIGHT)

        # area parametri scorrevole
        outer = ttk.Frame(left)
        outer.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        bg = ttk.Style().lookup("TFrame", "background") or "#dcdad5"
        canvas = tk.Canvas(outer, width=650, highlightthickness=0, bd=0, bg=bg)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        def _wheel(event):
            w = self.parent.winfo_containing(event.x_root, event.y_root)
            while w is not None:
                if w is outer:
                    break
                w = w.master
            else:
                return
            num = getattr(event, "num", 0)
            if num == 4:
                step = -1
            elif num == 5:
                step = 1
            else:
                step = -1 if event.delta > 0 else 1
            canvas.yview_scroll(step, "units")

        self.parent.bind_all("<MouseWheel>", _wheel, add="+")
        self.parent.bind_all("<Button-4>", _wheel, add="+")
        self.parent.bind_all("<Button-5>", _wheel, add="+")

        for gkey, gtitle in GROUPS:
            frame = ttk.LabelFrame(inner, text=f" {gtitle} ", style="Header.TLabelframe")
            frame.pack(fill=tk.X, padx=8, pady=5)
            grid = ttk.Frame(frame)
            grid.pack(fill=tk.X, padx=8, pady=6)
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
                lbl = ttk.Label(grid, text=p.label + ":", font=("Segoe UI", 9))
                lbl.grid(row=row, column=col, sticky="w", padx=5, pady=4)
                if p.kind == "entry":
                    widget = ttk.Entry(grid, textvariable=var, width=12)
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
        # pulsanti di export in basso
        bar = ttk.Frame(right)
        bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        self.btn_export = tk.Button(
            bar, text="ESPORTA PROGETTO (.JSON) PER STUDIO SAGOMA 2D", font=("Segoe UI", 10, "bold"), bg="#4CAF50",
            fg="white", activebackground="#2E7D32", activeforeground="white", bd=0, pady=8, cursor="hand2",
            state=tk.DISABLED, command=self.export_json,
        )
        self.btn_export.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        tk.Button(
            bar, text="SALVA REPORT (.TXT)", font=("Segoe UI", 10, "bold"), bg="#607D8B", fg="white",
            activebackground="#455A64", activeforeground="white", bd=0, padx=14, pady=8, cursor="hand2",
            command=self.export_report,
        ).pack(side=tk.LEFT, padx=(0, 4))

        # schede con i risultati principali
        cards = ttk.Frame(right)
        cards.pack(side=tk.TOP, fill=tk.X, padx=2, pady=(2, 4))
        self.kpi = {}
        self.kpi_caption = {}
        for i, (key, caption) in enumerate(self.KPI):
            card = tk.Frame(cards, bg="white", highlightbackground="#CFD8DC", highlightthickness=1)
            card.grid(row=0, column=i, sticky="nsew", padx=3)
            cards.columnconfigure(i, weight=1)
            val = tk.Label(card, text="\u2013", font=("Segoe UI", 15, "bold"), bg="white", fg=ACCENT)
            val.pack(padx=8, pady=(6, 0))
            cap = tk.Label(card, text=caption, font=("Segoe UI", 8), bg="white", fg="#546E7A")
            cap.pack(padx=8, pady=(0, 6))
            self.kpi[key] = val
            self.kpi_caption[key] = cap

        # verifiche
        frame_chk = ttk.LabelFrame(right, text=" Verifiche & suggerimenti ", style="Header.TLabelframe")
        frame_chk.pack(side=tk.TOP, fill=tk.X, padx=2, pady=4)
        self.txt_checks = tk.Text(frame_chk, height=8, wrap="word", font=("Segoe UI", 9), bd=0, bg="#FAFAFA",
                                  padx=8, pady=6, state=tk.DISABLED)
        sb = ttk.Scrollbar(frame_chk, orient="vertical", command=self.txt_checks.yview)
        self.txt_checks.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt_checks.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0), pady=4)
        for lvl, col in LEVEL_COLOR.items():
            self.txt_checks.tag_configure(lvl, foreground=col)

        # schede grafiche / tabella / report
        nb = ttk.Notebook(right)
        nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=2, pady=4)
        tab_prof = ttk.Frame(nb)
        tab_tab = ttk.Frame(nb)
        tab_rep = ttk.Frame(nb)
        nb.add(tab_prof, text=" Profilo & fasi ")
        nb.add(tab_tab, text=" Tabella sezioni ")
        nb.add(tab_rep, text=" Report ")

        tb = ttk.Frame(tab_prof)
        tb.pack(fill=tk.X)
        ttk.Checkbutton(tb, text="Proporzioni reali (altezze non esagerate)", variable=self.var_true_scale,
                        command=self._draw_profile).pack(side=tk.LEFT, padx=6, pady=2)
        self.cv_profile = tk.Canvas(tab_prof, bg="#FFFFFF", highlightthickness=1, highlightbackground="#CFD8DC")
        self.cv_profile.pack(fill=tk.BOTH, expand=True, padx=4, pady=(2, 2))
        self.cv_timing = tk.Canvas(tab_prof, bg="#FFFFFF", height=190, highlightthickness=1,
                                   highlightbackground="#CFD8DC")
        self.cv_timing.pack(fill=tk.X, padx=4, pady=(2, 4))
        self.cv_profile.bind("<Configure>", lambda e: self._draw_profile())
        self.cv_timing.bind("<Configure>", lambda e: self._draw_timing())

        cols = ("sec", "d1", "d2", "len", "ang", "pos")
        heads = [("Sezione", 150), ("\u00d8 iniziale (mm)", 110), ("\u00d8 finale (mm)", 110),
                 ("Lunghezza (mm)", 120), ("Angolo incluso (\u00b0)", 130), ("Inizio da flangia (mm)", 150)]
        self.tree = ttk.Treeview(tab_tab, columns=cols, show="headings", height=12)
        for c, (title, width) in zip(cols, heads):
            self.tree.heading(c, text=title)
            self.tree.column(c, width=width, anchor="center")
        self.tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.txt_summary = tk.Text(tab_rep, font=("Consolas", 10), bg="#1E1E1E", fg="#00FFCC", insertbackground="white",
                                   bd=0, padx=10, pady=10)
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

    # ------------------------------------------------------------------
    #  logica
    # ------------------------------------------------------------------
    def _schedule_calc(self, *_args):
        if not self.var_auto.get():
            return
        if self._after_id is not None:
            self.parent.after_cancel(self._after_id)
        self._after_id = self.parent.after(400, self._auto_calc)

    def _auto_calc(self):
        self._after_id = None
        self.calculate_exhaust(sync_to_app2=False, silent=True)

    def reset_defaults(self):
        for key, var in self.vars.items():
            var.set(DEFAULTS[key])
        self.calculate_exhaust(sync_to_app2=False, silent=True)

    def set_parameters_from_data(self, data):
        params = data.get("parameters", {})
        if not params:
            return
        for key, var in self.vars.items():
            if key in params:
                var.set(str(params[key]))
        self.calculate_exhaust(sync_to_app2=False, silent=True)

    def load_project_file(self):
        filepath = filedialog.askopenfilename(filetypes=[("JSON Project Files", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Errore Caricamento", f"Impossibile leggere il file: {e}")
            return
        if not data.get("parameters"):
            messagebox.showerror("Errore Caricamento", "Il file non contiene parametri di progetto.")
            return
        for key, var in self.vars.items():
            var.set(str(data["parameters"].get(key, DEFAULTS[key])))
        self.calculate_exhaust(sync_to_app2=True)

    def calculate_exhaust(self, sync_to_app2=True, silent=False):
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
            self.app2_ref.load_project_from_data(data, sync_app1=False)

    def _calc_error(self, message, silent):
        if silent:
            self._set_checks([("err", message)])
        else:
            messagebox.showerror("Errore di Calcolo", f"Controlla i parametri inseriti: {message}")

    # ------------------------------------------------------------------
    #  aggiornamento risultati
    # ------------------------------------------------------------------
    def _refresh_outputs(self):
        d = self.calculated_data
        x = d["derived"]
        self.kpi["tuned"].config(text=f"{x['l_tuned']:.0f} mm")
        self.kpi["belly"].config(text=f"\u00d8 {x['belly_d']:.1f}")
        self.kpi["stinger"].config(text=f"\u00d8 {x['stinger_d']:.1f}")
        self.kpi["diff"].config(text=f"{x['diff_angle']:.1f}\u00b0")
        self.kpi["egt"].config(text=f"{x['egt']:.0f} \u00b0C")
        self.kpi_caption["egt"].config(text="EGT flangia (stimata)" if x["egt_estimated"] else "EGT flangia (misurata)")
        self.kpi["wave"].config(text=f"{x['a_mean']:.0f} m/s")

        self._set_checks(d["warnings"])
        self._fill_table(d)
        self.txt_summary.delete("1.0", tk.END)
        self.txt_summary.insert(tk.END, format_report(d))
        self._draw_profile()
        self._draw_timing()

    def _set_checks(self, items):
        self.txt_checks.config(state=tk.NORMAL)
        self.txt_checks.delete("1.0", tk.END)
        order = {"err": 0, "warn": 1, "info": 2, "ok": 3}
        for lvl, text in sorted(items, key=lambda it: order.get(it[0], 9)):
            self.txt_checks.insert(tk.END, "\u25cf ", lvl)
            self.txt_checks.insert(tk.END, text + "\n")
        self.txt_checks.config(state=tk.DISABLED)

    def _fill_table(self, d):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        pos = 0.0
        for s in d["sections"]:
            self.tree.insert("", tk.END, values=(s["name"], f"{s['d1']:.2f}", f"{s['d2']:.2f}", f"{s['len']:.2f}",
                                                 f"{s['angle']:.2f}", f"{pos:.1f}"))
            pos += s["len"]
        self.tree.insert("", tk.END, values=("TOTALE", "", "", f"{pos:.2f}", "", ""))

    # ------------------------------------------------------------------
    #  grafici
    # ------------------------------------------------------------------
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

        secs = d["sections"]
        x_ = d["derived"]
        duct = x_["int_duct"]
        total = duct + sum(s["len"] for s in secs)
        max_d = max(max(s["d1"], s["d2"]) for s in secs)
        pl, pr, pt, pb = 30, 24, 50, 62
        sx = (w - pl - pr) / total
        avail_h = max(h - pt - pb, 60)
        sy = sx if self.var_true_scale.get() else min(avail_h / max_d, sx * 3.0)
        sy = min(sy, avail_h / max_d)
        cy = pt + avail_h / 2.0

        c.create_text(pl, 16, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Profilo dell'espansione (dal bordo alto della luce di scarico)")

        # condotto interno al cilindro
        r0 = secs[0]["d1"] / 2.0 * sy
        c.create_rectangle(pl, cy - r0, pl + duct * sx, cy + r0, fill="#ECEFF1", outline="#90A4AE", dash=(4, 3))
        c.create_line(pl, cy, pl + total * sx, cy, fill="#B0BEC5", dash=(6, 4))

        x = pl + duct * sx
        yd_base = cy + max_d / 2.0 * sy + 14
        for i, s in enumerate(secs):
            x2 = x + s["len"] * sx
            r1, r2 = s["d1"] / 2.0 * sy, s["d2"] / 2.0 * sy
            col = SECTION_COLOR.get(s["name"], "#CFD8DC")
            c.create_polygon(x, cy - r1, x2, cy - r2, x2, cy + r2, x, cy + r1, fill=col, outline="#455A64", width=1.2)
            if x2 - x > 64:
                c.create_text((x + x2) / 2, cy, text=s["name"], font=("Segoe UI", 8), fill="#263238")

            # quota di lunghezza (due righe alternate per evitare sovrapposizioni)
            yd = yd_base + (i % 2) * 16
            c.create_line(x, yd, x2, yd, fill="#78909C")
            c.create_line(x, yd - 3, x, yd + 3, fill="#78909C")
            c.create_line(x2, yd - 3, x2, yd + 3, fill="#78909C")
            if x2 - x > 18:
                c.create_text((x + x2) / 2, yd - 7, text=f"{s['len']:.0f}", font=("Segoe UI", 7), fill="#455A64")

            # quote di diametro nei punti notevoli
            if s["name"] in ("Header", "Header Trans"):
                c.create_text(x, cy - r1 - 5, text=f"\u00d8{s['d1']:.1f}", anchor="s", font=("Segoe UI", 8, "bold"),
                              fill="#1565C0")
            elif s["name"] in ("Belly", "Stinger"):
                c.create_text((x + x2) / 2, cy - r1 - 5, text=f"\u00d8{s['d1']:.1f}", anchor="s",
                              font=("Segoe UI", 8, "bold"), fill="#1565C0")
            x = x2

        # lunghezza accordata (centro del cono di ritorno)
        x_t = pl + x_["l_tuned"] * sx
        c.create_line(x_t, pt - 14, x_t, yd_base + 20, fill="#D81B60", dash=(5, 3), width=1.5)
        c.create_text(x_t, pt - 18, text=f"Lt = {x_['l_tuned']:.0f} mm", anchor="s", font=("Segoe UI", 9, "bold"),
                      fill="#D81B60")
        if not self.var_true_scale.get():
            c.create_text(w - pr, 16, anchor="e", text="altezze esagerate", font=("Segoe UI", 8, "italic"),
                          fill="#EF6C00")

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
                      text="Diagramma di fase \u2013 gradi albero dopo l'apertura dello scarico (al regime target)")
        bar_h = 28
        rows = [
            (40, "Luce di scarico / travasi", [(0, t["to"], "#EF9A9A", "blowdown"),
                                               (t["to"], t["tc"], "#90CAF9", "travasi aperti"),
                                               (t["tc"], t["ec"], "#FFCC80", "")]),
            (90, "Depressione riflessa (diffusore)", [(t["suction_start"], t["suction_end"], "#80CBC4", "")]),
            (140, "Pressione di ritorno (cono)", [(t["plug_start"], t["plug_end"], "#FFB74D", "")]),
        ]
        for y, label, bars in rows:
            c.create_text(10, y + bar_h / 2, anchor="w", text=label, font=("Segoe UI", 9), fill="#37474F")
            c.create_rectangle(X(0), y, X(xmax), y + bar_h, fill="#F5F5F5", outline="#E0E0E0")
            for a, b, col, txt in bars:
                c.create_rectangle(X(a), y, X(b), y + bar_h, fill=col, outline="#546E7A")
                label_txt = txt if txt else (f"{a:.0f}\u00b0 \u2192 {b:.0f}\u00b0" if y > 40 else "")
                if label_txt and y == rows[2][0]:
                    # riga della pressione di ritorno: testo a sinistra, per non coprire il marker del picco
                    c.create_text(X(a) + 4, y + bar_h / 2, anchor="w", text=label_txt, font=("Segoe UI", 8),
                                  fill="#263238")
                elif label_txt:
                    c.create_text((X(a) + X(b)) / 2, y + bar_h / 2, text=label_txt, font=("Segoe UI", 8),
                                  fill="#263238")

        # picco della pressione di ritorno
        ym = rows[2][0]
        c.create_line(X(t["plug_mid"]), ym - 4, X(t["plug_mid"]), ym + bar_h + 4, fill="#BF360C", width=2)
        c.create_text(X(t["plug_mid"]), ym + bar_h + 6, anchor="n", text=f"picco {t['plug_mid']:.0f}\u00b0",
                      font=("Segoe UI", 8, "bold"), fill="#BF360C")

        # eventi del motore sopra la prima riga
        for name, ang in (("EO", t["eo"]), ("TO", t["to"]), ("PMI", t["bdc"]), ("TC", t["tc"]), ("EC", t["ec"])):
            c.create_text(X(ang), 37, anchor="s", text=f"{name} {ang:.0f}\u00b0", font=("Segoe UI", 7), fill="#455A64")
        c.create_line(X(t["ec"]), 40, X(t["ec"]), 176, fill="#C62828", dash=(4, 3), width=1.5)

    # ------------------------------------------------------------------
    #  export
    # ------------------------------------------------------------------
    def export_json(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON Project File", "*.json")],
            initialfile=f"{self.calculated_data['project_name']}.json",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(self.calculated_data, f, indent=4)
            messagebox.showinfo("Esportazione Completata", f"File di progetto salvato:\n{filepath}")

    def export_report(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Testo", "*.txt")],
            initialfile=f"{self.calculated_data['project_name']}_report.txt",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(format_report(self.calculated_data))
            messagebox.showinfo("Report salvato", f"Report salvato in:\n{filepath}")


# ======================================================================
#  TAB 2 : SVILUPPO SAGOME & ESPORTAZIONE 2D
# ======================================================================
class ExhaustPatternStudioApp:
    def __init__(self, parent, app1_ref=None):
        self.parent = parent
        self.app1_ref = app1_ref
        self.project_data = None
        self.sections_raw = []
        self.active_sections = []
        self.flat_patterns = []
        self.user_inputs = {}

        self._build_ui()

    def set_app1_ref(self, app1_ref):
        self.app1_ref = app1_ref

    def _build_ui(self):
        top_bar = ttk.Frame(self.parent)
        top_bar.pack(fill=tk.X, padx=10, pady=8)

        btn_load = tk.Button(
            top_bar,
            text="CARICA PROGETTO (.JSON)",
            font=("Segoe UI", 10, "bold"),
            bg="#1E88E5",
            fg="white",
            activebackground="#1565C0",
            activeforeground="white",
            bd=0,
            padx=12,
            pady=5,
            cursor="hand2",
            command=self.load_json_project,
        )
        btn_load.pack(side=tk.LEFT, padx=5)

        self.lbl_project_info = ttk.Label(
            top_bar,
            text="Nessun file caricato. Calcola o Carica un progetto per iniziare.",
            font=("Segoe UI", 9, "italic"),
            foreground="#555",
        )
        self.lbl_project_info.pack(side=tk.LEFT, padx=15)

        self.notebook = ttk.Notebook(self.parent)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab_bend = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_bend, text="Segment Cutting & Bends")

        self.tab_patterns = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_patterns, text="Cone Cut Patterns (DXF / Print 1:1)")

        self._build_tab_bend()
        self._build_tab_patterns()

    def load_project_from_data(self, data, sync_app1=True):
        self.project_data = data
        self.sections_raw = self.project_data.get("sections", [])
        proj_name = self.project_data.get("project_name", "Progetto 2T")
        self.lbl_project_info.config(
            text=f"Progetto Attivo: {proj_name}",
            foreground="#2E7D32",
        )
        self.user_inputs.clear()

        if sync_app1 and self.app1_ref:
            self.app1_ref.set_parameters_from_data(data)

        self.rebuild_sections_list()
        self.draw_2d_preview()

    def load_json_project(self):
        filepath = filedialog.askopenfilename(filetypes=[("JSON Project Files", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.load_project_from_data(data, sync_app1=True)
            self.lbl_project_info.config(text=f"Progetto Caricato: {data.get('project_name', '')} | {filepath}")
        except Exception as e:
            messagebox.showerror("Errore Caricamento", f"Impossibile leggere il file: {str(e)}")

    def _build_tab_bend(self):
        self.left_frame = ttk.Frame(self.tab_bend, width=350)
        self.left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        self.canvas_controls = tk.Canvas(self.left_frame, width=330, borderwidth=0, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self.left_frame, orient="vertical", command=self.canvas_controls.yview)
        self.panel_controls = ttk.Frame(self.canvas_controls)

        self.panel_controls.bind(
            "<Configure>",
            lambda e: self.canvas_controls.configure(scrollregion=self.canvas_controls.bbox("all")),
        )

        self.canvas_controls.create_window((0, 0), window=self.panel_controls, anchor="nw")
        self.canvas_controls.configure(yscrollcommand=self.scrollbar.set)
        self.canvas_controls.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.panel_canvas = ttk.Frame(self.tab_bend)
        self.panel_canvas.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=5, pady=5)

        lbl_title = ttk.Label(self.panel_canvas, text="2D Segment Cut & Bend Preview", font=("Segoe UI", 11, "bold"))
        lbl_title.pack(anchor="w", pady=5)

        self.canvas_2d = tk.Canvas(self.panel_canvas, bg="#ffffff")
        self.canvas_2d.pack(expand=True, fill=tk.BOTH)
        self.canvas_2d.bind("<Configure>", lambda e: self.draw_2d_preview())

    def save_current_user_inputs(self):
        if hasattr(self, "control_vars"):
            for item in self.control_vars:
                sec_name = item["sec"]["name"]
                self.user_inputs[sec_name] = {
                    "tlen": item["var_tlen"].get(),
                    "bend": item["var_bend"].get(),
                }

    def rebuild_sections_list(self):
        if not self.sections_raw:
            return

        self.save_current_user_inputs()

        if not hasattr(self, "var_bevel_start"):
            self.var_bevel_start = tk.BooleanVar(value=False)
            self.var_bevel_end = tk.BooleanVar(value=False)
            self.var_bevel_start_w = tk.StringVar(value="20")
            self.var_bevel_end_w = tk.StringVar(value="20")

        add_start = self.var_bevel_start.get()
        add_end = self.var_bevel_end.get()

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
            name = sec["name"]
            if name == "Belly":
                sub_len = 0.0
                if add_start:
                    sub_len += w_start
                if add_end:
                    sub_len += w_end
                actual_belly_len = max(10.0, orig_belly_len - sub_len)

                if add_start:
                    diff_c = next((s for s in self.sections_raw if s["name"] == "Diffuser C"), sec)
                    self.active_sections.append({
                        "name": "Belly Start Bevel", "d1": diff_c["d2"], "d2": sec["d1"],
                        "len": w_start, "target_len": 20.0, "bend": 0.0, "angle": 0.0,
                    })

                belly_copy = dict(sec)
                belly_copy["len"] = actual_belly_len
                self.active_sections.append(belly_copy)

                if add_end:
                    baffle_sec = next((s for s in self.sections_raw if s["name"] == "Baffle"), sec)
                    self.active_sections.append({
                        "name": "Belly End Bevel", "d1": sec["d2"], "d2": baffle_sec["d1"],
                        "len": w_end, "target_len": 20.0, "bend": 0.0, "angle": 0.0,
                    })
            else:
                self.active_sections.append(dict(sec))

        self._build_sidebar_controls()

    def _build_sidebar_controls(self):
        for child in self.panel_controls.winfo_children():
            child.destroy()

        frame_bevels = ttk.LabelFrame(self.panel_controls, text="Belly Transition Bevels")
        frame_bevels.pack(fill=tk.X, padx=5, pady=5)

        cb1 = ttk.Checkbutton(
            frame_bevels, text="Add Start Bevel (Diffuser C → Belly)",
            variable=self.var_bevel_start, command=self.on_bevel_change,
        )
        cb1.pack(anchor="w", padx=5, pady=2)

        r_bw1 = ttk.Frame(frame_bevels)
        r_bw1.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw1, text="Bevel Width (mm):", font=("Segoe UI", 8)).pack(side=tk.LEFT)
        e_bw1 = ttk.Entry(r_bw1, textvariable=self.var_bevel_start_w, width=6)
        e_bw1.pack(side=tk.LEFT, padx=5)
        e_bw1.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        cb2 = ttk.Checkbutton(
            frame_bevels, text="Add End Bevel (Belly → Baffle)",
            variable=self.var_bevel_end, command=self.on_bevel_change,
        )
        cb2.pack(anchor="w", padx=5, pady=2)

        r_bw2 = ttk.Frame(frame_bevels)
        r_bw2.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw2, text="Bevel Width (mm):", font=("Segoe UI", 8)).pack(side=tk.LEFT)
        e_bw2 = ttk.Entry(r_bw2, textvariable=self.var_bevel_end_w, width=6)
        e_bw2.pack(side=tk.LEFT, padx=5)
        e_bw2.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        self.control_vars = []

        for sec in self.active_sections:
            sec_name = sec["name"]
            sec_frame = ttk.LabelFrame(self.panel_controls, text=sec_name)
            sec_frame.pack(fill=tk.X, padx=5, pady=4)

            r1 = ttk.Frame(sec_frame)
            r1.pack(fill=tk.X, padx=2, pady=2)

            saved = self.user_inputs.get(sec_name, {})
            val_tlen = saved.get("tlen", f"{sec.get('target_len', sec['len']/2):.1f}")
            val_bend = saved.get("bend", f"{sec.get('bend', 0.0):.1f}")

            ttk.Label(r1, text="Target Len (mm):", font=("Segoe UI", 8)).grid(row=0, column=0, sticky="w")
            var_tlen = tk.StringVar(value=val_tlen)
            e_tlen = ttk.Entry(r1, textvariable=var_tlen, width=6)
            e_tlen.grid(row=1, column=0, padx=2)

            ttk.Label(r1, text="Bend (°):", font=("Segoe UI", 8)).grid(row=0, column=1, sticky="w")
            var_bend = tk.StringVar(value=val_bend)
            e_bend = ttk.Entry(r1, textvariable=var_bend, width=5)
            e_bend.grid(row=1, column=1, padx=2)

            lbl_info = ttk.Label(sec_frame, text="", font=("Segoe UI", 7), foreground="#555")
            lbl_info.pack(anchor="w", padx=2, pady=2)

            item_ctrl = {"sec": sec, "var_tlen": var_tlen, "var_bend": var_bend, "lbl_info": lbl_info}
            self.control_vars.append(item_ctrl)

            var_tlen.trace_add("write", lambda *args: self.draw_2d_preview())
            var_bend.trace_add("write", lambda *args: self.draw_2d_preview())

    def on_bevel_change(self):
        self.rebuild_sections_list()
        self.draw_2d_preview()

    def _compute_exhaust_geometry(self):
        pieces_meta = []
        total_pre_belly_bend = 0.0
        for item in self.control_vars:
            sec_name = item["sec"]["name"]
            if sec_name == "Belly":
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
            piece_bend = bend_deg / pcs if pcs > 0 else 0.0

            item["lbl_info"].config(text=f"Total: {total_len:.1f}mm | Pcs: {pcs} | Bend/pc: {piece_bend:.1f}°")

            for p in range(pcs):
                d_start = d1 + (d2 - d1) * (p / pcs)
                d_end = d1 + (d2 - d1) * ((p + 1) / pcs)
                pieces_meta.append({
                    "sec_name": sec["name"], "seg_len": seg_len,
                    "r1": d_start / 2.0, "r2": d_end / 2.0,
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
            seg_len = pm["seg_len"]
            mid_angle = curr_angle + b_rad / 2.0
            next_x = curr_x + math.cos(mid_angle) * seg_len
            next_y = curr_y + math.sin(mid_angle) * seg_len
            curr_angle += b_rad
            curr_x, curr_y = next_x, next_y
            joint_centers.append((curr_x, curr_y))

        num_joints = len(joint_centers)
        joint_normals = []

        for j in range(num_joints):
            if j == 0:
                t_out = piece_tangents[0]
                nx, ny = -math.sin(t_out), math.cos(t_out)
            elif j == num_joints - 1:
                t_in = piece_tangents[-1]
                nx, ny = -math.sin(t_in), math.cos(t_in)
            else:
                t_prev = piece_tangents[j - 1]
                t_next = piece_tangents[j]
                v1_x, v1_y = math.cos(t_prev), math.sin(t_prev)
                v2_x, v2_y = math.cos(t_next), math.sin(t_next)
                bx = v1_x + v2_x
                by = v1_y + v2_y
                b_len = math.hypot(bx, by)
                if b_len > 1e-6:
                    bx /= b_len; by /= b_len
                else:
                    bx, by = v1_x, v1_y
                nx, ny = -by, bx
            joint_normals.append((nx, ny))

        all_segments = []
        for i, pm in enumerate(pieces_meta):
            cx_start, cy_start = joint_centers[i]
            cx_end, cy_end = joint_centers[i + 1]
            r1, r2 = pm["r1"], pm["r2"]
            n1_x, n1_y = joint_normals[i]
            n2_x, n2_y = joint_normals[i + 1]
            p1_top = (cx_start + n1_x * r1, cy_start + n1_y * r1)
            p1_bot = (cx_start - n1_x * r1, cy_start - n1_y * r1)
            p2_top = (cx_end + n2_x * r2, cy_end + n2_y * r2)
            p2_bot = (cx_end - n2_x * r2, cy_end - n2_y * r2)

            miter_angle_rad = math.radians(pm["bend_deg"]) / 2.0

            all_segments.append({
                "sec_name": pm["sec_name"], "p1_top": p1_top, "p1_bot": p1_bot,
                "p2_top": p2_top, "p2_bot": p2_bot, "center_start": (cx_start, cy_start),
                "center_end": (cx_end, cy_end), "r1": r1, "r2": r2, "seg_len": pm["seg_len"],
                "miter_rad": miter_angle_rad, "pcs": pm["pcs"],
            })

        return all_segments

    def draw_2d_preview(self):
        if not hasattr(self, "control_vars") or not self.control_vars:
            return

        self.canvas_2d.delete("all")
        w = self.canvas_2d.winfo_width() or 950
        h = self.canvas_2d.winfo_height() or 650

        segments = self._compute_exhaust_geometry()
        if not segments:
            return

        def raw_map(pt): return (-pt[0], -pt[1])

        raw_pts = []
        for seg in segments:
            for pt in [seg["p1_top"], seg["p1_bot"], seg["p2_top"], seg["p2_bot"], seg["center_start"], seg["center_end"]]:
                raw_pts.append(raw_map(pt))

        min_x = min(p[0] for p in raw_pts)
        max_x = max(p[0] for p in raw_pts)
        min_y = min(p[1] for p in raw_pts)
        max_y = max(p[1] for p in raw_pts)

        range_x = max(10.0, max_x - min_x)
        range_y = max(10.0, max_y - min_y)

        padding = 80
        scale_x = (w - 2 * padding) / range_x
        scale_y = (h - 2 * padding) / range_y
        scale = min(scale_x, scale_y)

        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt):
            rx, ry = raw_map(pt)
            return (rx * scale + offset_x, ry * scale + offset_y)

        for seg in segments:
            p1t, p2t, p2b, p1b = map_pt(seg["p1_top"]), map_pt(seg["p2_top"]), map_pt(seg["p2_bot"]), map_pt(seg["p1_bot"])
            poly_coords = [p1t[0], p1t[1], p2t[0], p2t[1], p2b[0], p2b[1], p1b[0], p1b[1]]
            self.canvas_2d.create_polygon(poly_coords, fill="#E8F0FE", outline="#1A73E8", width=1.5)
            self.canvas_2d.create_line(p2t[0], p2t[1], p2b[0], p2b[1], fill="#1565C0", width=1.2)

        for seg in segments:
            cs, ce = map_pt(seg["center_start"]), map_pt(seg["center_end"])
            self.canvas_2d.create_line(cs[0], cs[1], ce[0], ce[1], fill="#D81B60", width=1.5, dash=(4, 4))

        first_seg, last_seg = segments[0], segments[-1]
        collettore_pt = map_pt(first_seg["center_start"])

        belly_segs = [s for s in segments if "Belly" in s["sec_name"]]
        pancia_pt = map_pt(belly_segs[len(belly_segs) // 2]["center_start"]) if belly_segs else map_pt(last_seg["center_end"])

        self.canvas_2d.create_line(collettore_pt[0], collettore_pt[1], pancia_pt[0], collettore_pt[1], fill="#7B1FA2", width=1, dash=(2, 2))
        self.canvas_2d.create_line(pancia_pt[0], collettore_pt[1], pancia_pt[0], pancia_pt[1], fill="#7B1FA2", width=1, dash=(2, 2))

        dist_x = abs(pancia_pt[0] - collettore_pt[0]) / scale
        dist_y = abs(pancia_pt[1] - collettore_pt[1]) / scale

        self.canvas_2d.create_text((collettore_pt[0] + pancia_pt[0]) / 2, collettore_pt[1] - 12, text=f"X: {dist_x:.1f} mm", fill="#7B1FA2", font=("Segoe UI", 9, "bold"))
        self.canvas_2d.create_text(pancia_pt[0] + 45, (collettore_pt[1] + pancia_pt[1]) / 2, text=f"Y: {dist_y:.1f} mm", fill="#7B1FA2", font=("Segoe UI", 9, "bold"))

        total_bend_deg = 0.0
        for item in self.control_vars:
            try:
                total_bend_deg += float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                pass

        arc_center = collettore_pt
        extent_angle = min(360.0, max(0.0, total_bend_deg))

        self.canvas_2d.create_arc(arc_center[0] - 40, arc_center[1] - 40, arc_center[0] + 40, arc_center[1] + 40, start=0, extent=extent_angle, outline="#FB8C00", width=1.5, style=tk.ARC, dash=(3, 3))
        self.canvas_2d.create_text(arc_center[0] + 20, arc_center[1] - 50, text=f"{total_bend_deg:.1f}°", fill="#FB8C00", font=("Segoe UI", 9, "bold"))

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(20, 20, text=f"Sviluppo Totale Asse: {total_mm:.1f} mm", anchor="nw", fill="#D81B60", font=("Segoe UI", 10, "bold"))

        self._generate_flat_patterns_from_segments(segments)

    def _build_tab_patterns(self):
        self.panel_pat_list = ttk.Frame(self.tab_patterns, width=300)
        self.panel_pat_list.pack(side=tk.LEFT, fill=tk.Y, padx=10, pady=10)

        self.panel_pat_view = ttk.Frame(self.tab_patterns)
        self.panel_pat_view.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=10, pady=10)

        ttk.Label(self.panel_pat_list, text="Select Cone Segment", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=5)

        self.lst_pieces = tk.Listbox(self.panel_pat_list, font=("Consolas", 10), bg="#F8F9FA", fg="#212529", selectbackground="#90CAF9", bd=1)
        self.lst_pieces.pack(fill=tk.BOTH, expand=True, pady=5)
        self.lst_pieces.bind("<<ListboxSelect>>", self._on_pattern_selected)

        btn_print_sel = tk.Button(
            self.panel_pat_list, text="Print Selected Pattern (1:1)", bg="#3F51B5", fg="white", activebackground="#303F9F",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_pdf_1to1
        )
        btn_print_sel.pack(fill=tk.X, pady=3)

        btn_dxf_sel = tk.Button(
            self.panel_pat_list, text="Export Selected (.DXF)", bg="#00ACC1", fg="white", activebackground="#00838F",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_selected_dxf
        )
        btn_dxf_sel.pack(fill=tk.X, pady=3)

        btn_dxf_all = tk.Button(
            self.panel_pat_list, text="Export All Patterns (.DXF)", bg="#2E7D32", fg="white", activebackground="#1B5E20",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_dxf
        )
        btn_dxf_all.pack(fill=tk.X, pady=3)

        self.canvas_pattern = tk.Canvas(self.panel_pat_view, bg="#ffffff")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind("<Configure>", lambda e: self._redraw_selected_pattern())

    def _generate_flat_patterns_from_segments(self, segments):
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)

        counts = {}
        for seg in segments:
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            idx = counts[name]

            r1, r2, seg_len, miter = seg["r1"], seg["r2"], seg["seg_len"], seg["miter_rad"]
            p1_center = ((seg["p1_top"][0] + seg["p1_bot"][0])/2, (seg["p1_top"][1] + seg["p1_bot"][1])/2)
            p2_center = ((seg["p2_top"][0] + seg["p2_bot"][0])/2, (seg["p2_top"][1] + seg["p2_bot"][1])/2)
            slant_h = math.sqrt((p2_center[0] - p1_center[0])**2 + (p2_center[1] - p1_center[1])**2)
            if slant_h < 0.1:
                slant_h = math.sqrt((r2 - r1) ** 2 + seg_len**2)

            is_cylinder = abs(r2 - r1) < 0.01

            if is_cylinder:
                R_outer, unrolled_angle, R_in, R_out = r1, 0.0, 0.0, seg_len
            else:
                diff_r = abs(r2 - r1)
                slant_apex = (slant_h * max(r1, r2)) / diff_r
                
                if r1 < r2:
                    R_in = slant_apex - slant_h
                    R_out = slant_apex
                else:
                    R_in = slant_apex
                    R_out = slant_apex + slant_h

                apex_angle = math.atan2(diff_r, seg_len)
                unrolled_angle = 360.0 * math.sin(apex_angle)

            name_piece = f"{name} - Piece {idx}"

            pat_item = {
                "name": name_piece, "r1": r1, "r2": r2, "R_inner": R_in, "R_outer": R_out,
                "angle_deg": unrolled_angle if not is_cylinder else 0.0,
                "miter_rad": miter, "seg_len": slant_h if not is_cylinder else seg_len,
                "is_cylinder": is_cylinder,
            }
            self.flat_patterns.append(pat_item)
            self.lst_pieces.insert(tk.END, name_piece)

        if self.flat_patterns and self.lst_pieces.size() > 0:
            self.lst_pieces.selection_set(0)
            self._redraw_selected_pattern()

    def _on_pattern_selected(self, event):
        self._redraw_selected_pattern()

    def _redraw_selected_pattern(self):
        sel = self.lst_pieces.curselection()
        if not sel or not self.flat_patterns: return
        pat = self.flat_patterns[sel[0]]

        self.canvas_pattern.delete("all")
        w = self.canvas_pattern.winfo_width() or 700
        h = self.canvas_pattern.winfo_height() or 550

        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            width_rect = 2 * math.pi * R
            if miter == 0.0:
                raw_poly = [(0, 0), (width_rect, 0), (width_rect, L), (0, L)]
            else:
                num_pts = 120
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = theta * R + math.pi * R
                    y_top = L / 2.0 + R * math.tan(miter) * math.cos(theta)
                    y_bot = -L / 2.0 - R * math.tan(miter) * math.cos(theta)
                    pts_top.append((x, y_top))
                    pts_bottom.append((x, y_bot))
                raw_poly = pts_top + list(reversed(pts_bottom))
        else:
            phi_total = math.radians(pat["angle_deg"])
            miter = pat["miter_rad"]
            num_pts = 120
            pts_outer, pts_inner = [], []
            R_in, R_out = pat["R_inner"], pat["R_outer"]

            diff_r = abs(pat["r2"] - pat["r1"])
            sin_apex = max(1e-4, math.sin(math.atan2(diff_r, pat["seg_len"])))

            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex

                r_out_i = R_out + (pat["r2"] * math.tan(miter) * math.cos(theta_3d))
                pts_outer.append((r_out_i * math.sin(theta_dev), -r_out_i * math.cos(theta_dev)))

                r_in_i = R_in - (pat["r1"] * math.tan(miter) * math.cos(theta_3d))
                pts_inner.append((r_in_i * math.sin(theta_dev), -r_in_i * math.cos(theta_dev)))

            raw_poly = pts_outer + list(reversed(pts_inner))

        min_x, max_x = min(p[0] for p in raw_poly), max(p[0] for p in raw_poly)
        min_y, max_y = min(p[1] for p in raw_poly), max(p[1] for p in raw_poly)
        range_x, range_y = max(10.0, max_x - min_x), max(10.0, max_y - min_y)
        padding = 90
        scale_x, scale_y = (w - 2 * padding) / range_x, (h - 2 * padding) / range_y
        scale = min(scale_x, scale_y)
        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt): return (pt[0] * scale + offset_x, pt[1] * scale + offset_y)
        scaled_poly_flat = []
        for pt in raw_poly: scaled_poly_flat.extend(map_pt(pt))

        if pat.get("is_cylinder", False):
            self.canvas_pattern.create_polygon(scaled_poly_flat, outline="#1A73E8", fill="#E8F0FE", width=2)
            info_txt = f"Sviluppo Lamiera (Cilindro):\n- Circonferenza: {2 * math.pi * pat['r1']:.2f} mm\n- Lunghezza Asse: {pat['seg_len']:.2f} mm\n- Angolo Miter: {math.degrees(pat['miter_rad']):.2f}°"
        else:
            self.canvas_pattern.create_polygon(scaled_poly_flat, fill="#FEFBE9", outline="#6D4C41", width=2)
            info_txt = f"Sviluppo Lamiera (Tronco di Cono):\n- Angolo Sviluppo: {pat['angle_deg']:.2f}°\n- Raggio Interno (R1): {pat['R_inner']:.2f} mm\n- Raggio Esterno (R2): {pat['R_outer']:.2f} mm\n- Angolo Miter: {math.degrees(pat['miter_rad']):.2f}°"

        self.canvas_pattern.create_text(30, 20, text=f"Flat Sheet Metal Unrolled Pattern: {pat['name']}", anchor="nw", font=("Segoe UI", 11, "bold"), fill="#1565C0")
        self.canvas_pattern.create_text(30, 45, text=info_txt, anchor="nw", font=("Segoe UI", 9, "bold"), fill="#37474F")

    def _create_dxf_doc(self):
        doc = ezdxf.new("R2010")
        doc.header['$MEASUREMENT'] = 1
        doc.header['$INSUNITS'] = 4
        return doc

    def export_selected_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        sel = self.lst_pieces.curselection()
        if not sel: return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".dxf",
            initialfile=f"{pat['name'].replace(' ', '_')}.dxf",
            filetypes=[("DXF Files", "*.dxf")],
        )
        if not filepath: return

        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        self._add_pattern_to_dxf_space(msp, pat, 0)
        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"File salvato con successo:\n{filepath}")

    def export_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF Files", "*.dxf")])
        if not filepath: return

        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        offset_x = 0

        for pat in self.flat_patterns:
            self._add_pattern_to_dxf_space(msp, pat, offset_x)
            offset_x += (2 * math.pi * pat["r1"] if pat.get("is_cylinder", False) else pat["R_outer"]) * 1.2 + 50.0

        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"Tutti i pattern esportati in:\n{filepath}")

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x):
        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            if miter == 0.0:
                w_rect = 2 * math.pi * R
                pts = [(offset_x, 0), (offset_x + w_rect, 0), (offset_x + w_rect, L), (offset_x, L)]
            else:
                num_pts = 100
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = offset_x + theta * R + math.pi * R
                    y_top = L / 2.0 + R * math.tan(miter) * math.cos(theta)
                    y_bot = -L / 2.0 - R * math.tan(miter) * math.cos(theta)
                    pts_top.append((x, y_top))
                    pts_bottom.append((x, y_bot))
                pts = pts_top + list(reversed(pts_bottom))
            msp.add_lwpolyline(pts, close=True)
            return

        phi_total = math.radians(pat["angle_deg"])
        miter = pat["miter_rad"]
        num_pts = 100
        pts_outer, pts_inner = [], []
        diff_r = abs(pat["r2"] - pat["r1"])
        sin_apex = max(1e-4, math.sin(math.atan2(diff_r, pat["seg_len"])))

        for i in range(num_pts + 1):
            t = i / num_pts
            theta_dev = -phi_total / 2.0 + t * phi_total
            theta_3d = theta_dev / sin_apex
            r_out_i = pat["R_outer"] + (pat["r2"] * math.tan(miter) * math.cos(theta_3d))
            pts_outer.append((offset_x + r_out_i * math.sin(theta_dev), r_out_i * math.cos(theta_dev)))

        for i in range(num_pts, -1, -1):
            t = i / num_pts
            theta_dev = -phi_total / 2.0 + t * phi_total
            theta_3d = theta_dev / sin_apex
            r_in_i = pat["R_inner"] - (pat["r1"] * math.tan(miter) * math.cos(theta_3d))
            pts_inner.append((offset_x + r_in_i * math.sin(theta_dev), r_in_i * math.cos(theta_dev)))

        msp.add_lwpolyline(pts_outer + pts_inner, close=True)

    def export_pdf_1to1(self):
        if not HAS_REPORTLAB:
            messagebox.showerror("Errore Libreria", "Installare reportlab con: pip install reportlab")
            return
        sel = self.lst_pieces.curselection()
        if not sel: return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{pat['name'].replace(' ', '_')}_1to1.pdf",
            filetypes=[("PDF Files", "*.pdf")],
        )
        if not filepath: return

        mm_to_pt = 2.83464577
        c = pdf_canvas.Canvas(filepath, pagesize=A4)
        page_width, page_height = A4

        c.setFont("Helvetica-Bold", 11)
        c.drawString(40, page_height - 35, f"2-Stroke Exhaust Pattern 1:1 Scale: {pat['name']}")
        c.setFont("Helvetica", 9)
        if pat.get("is_cylinder", False):
            c.drawString(40, page_height - 50, f"Circonferenza: {2 * math.pi * pat['r1']:.2f} mm | Lunghezza: {pat['seg_len']:.2f} mm")
        else:
            c.drawString(40, page_height - 50, f"Raggio Interno: {pat['R_inner']:.2f} mm | Raggio Esterno: {pat['R_outer']:.2f} mm | Angolo: {pat['angle_deg']:.2f}°")

        cx, cy = page_width / 2.0, page_height / 2.0 + 20

        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            if miter == 0.0:
                w_rect, h_rect = 2 * math.pi * R * mm_to_pt, L * mm_to_pt
                c.rect(cx - w_rect / 2.0, cy - h_rect / 2.0, w_rect, h_rect, stroke=1, fill=0)
            else:
                num_pts = 100
                path = c.beginPath()
                first = True
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = cx + theta * R * mm_to_pt
                    pts_top.append((x, cy + (L / 2.0 + R * math.tan(miter) * math.cos(theta)) * mm_to_pt))
                    pts_bottom.append((x, cy + (-L / 2.0 - R * math.tan(miter) * math.cos(theta)) * mm_to_pt))
                for pt in pts_top:
                    path.moveTo(pt[0], pt[1]) if first else path.lineTo(pt[0], pt[1])
                    first = False
                for pt in reversed(pts_bottom): path.lineTo(pt[0], pt[1])
                path.close()
                c.drawPath(path, stroke=1, fill=0)
        else:
            phi_total = math.radians(pat["angle_deg"])
            miter = pat["miter_rad"]
            num_pts = 100
            path = c.beginPath()
            sin_apex = max(1e-4, math.sin(math.atan2(abs(pat["r2"] - pat["r1"]), pat["seg_len"])))

            first = True
            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_out_i = (pat["R_outer"] + pat["r2"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                x, y = cx + r_out_i * math.sin(theta_dev), cy - r_out_i * math.cos(theta_dev)
                path.moveTo(x, y) if first else path.lineTo(x, y)
                first = False

            for i in range(num_pts, -1, -1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_in_i = (pat["R_inner"] - pat["r1"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                path.lineTo(cx + r_in_i * math.sin(theta_dev), cy - r_in_i * math.cos(theta_dev))

            path.close()
            c.drawPath(path, stroke=1, fill=0)

        c.showPage()
        c.save()
        messagebox.showinfo("Export PDF 1:1", f"PDF in scala 1:1 generato con successo:\n{filepath}")


class CombinedApp:
    def __init__(self, root):
        root.title("2T Exhaust Designer & 2D Pattern Studio Pro")
        root.geometry("1500x940")
        root.minsize(1280, 780)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TNotebook.Tab", padding=(14, 6), font=("Segoe UI", 10))

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab1 = ttk.Frame(self.notebook)
        self.tab2 = ttk.Frame(self.notebook)

        self.notebook.add(self.tab1, text="1. Calcolatore Termodinamico Motore")
        self.notebook.add(self.tab2, text="2. Sviluppo Sagome & Esportazione 2D")

        self.app2 = ExhaustPatternStudioApp(self.tab2)
        self.app1 = ExhaustCalculatorApp(self.tab1, self.app2)
        self.app2.set_app1_ref(self.app1)


if __name__ == "__main__":
    if "--calc" in sys.argv:
        # prova da terminale, senza interfaccia:  python master.py --calc
        print(format_report(compute_exhaust(dict(DEFAULTS))))
    else:
        root = tk.Tk()
        app = CombinedApp(root)
        root.mainloop()

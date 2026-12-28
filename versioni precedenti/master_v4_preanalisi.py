"""
2T Exhaust Designer & 2D Pattern Studio Pro
-------------------------------------------
Scheda 1: calcolo dell'espansione per motori 2 tempi
Scheda 2: sviluppo sagome lamiera, export DXF / PDF 1:1

Il motore di calcolo (compute_exhaust) non dipende dalla GUI:
    python master.py --calc        stampa il report del caso di esempio

Dipendenze opzionali:  pip install ezdxf reportlab
"""
import json
import math
import sys
from collections import namedtuple
from functools import lru_cache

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
#  integrato a passi di 2 mm: in ogni passo la temperatura del gas
#  (e quindi gamma e velocita' del suono) dipende dal calore gia' ceduto
#  nelle sezioni precedenti, e la velocita' media del flusso dall'area locale.
#
#  Raffreddamento: scambio in serie gas -> parete -> aria
#      interno: Dittus-Boelter (h ~ Re^0.8 / D) amplificato per il flusso pulsante
#      esterno: convezione + irraggiamento della parete
#      dT/dx = -U * pi * D / (mdot * cp) * (T - T_amb)
#  Con una seconda temperatura misurata il coefficiente viene tarato sul tubo reale.
#
#  Angoli: tutti PER LATO (semiangolo del cono), come nella letteratura (Jennings, Blair).
#
#  Riflessione: ogni cono riflette in proporzione alla variazione relativa d(lnA);
#  il punto di riflessione e' il baricentro di questa distribuzione (non il centro
#  geometrico), cioe' spostato verso l'estremita' stretta del cono.
#
#  Lunghezze: il collettore e' dimensionato perche' la depressione riflessa
#  dal diffusore torni a una frazione fissata della durata di scarico; la pancia
#  perche' l'onda riflessa dal controcono torni alla chiusura della luce (al regime di accordo).
#
#  Spillo: orifizio isentropico (Cd 0.82) che scarica la portata media con la
#  contropressione media scelta per la tipologia.

R_EXH = 289.0             # J/(kg K) gas combusti 2T
P_AMB = 101325.0          # Pa
AFR = 12.5                # rapporto aria/benzina medio a pieno carico (solo per la portata)
STEP_MM = 2.0
MAX_DIFF_ANGLE = 10.0     # gradi per lato
STINGER_T0_K = 723.15     # prima stima della temperatura allo spillo
CD_STINGER = 0.82         # coefficiente di efflusso dello spillo
H_IN_PULSE = 5.0          # amplificazione dello scambio interno dovuta al flusso pulsante
H_OUT_CONV = 80.0         # W/(m2 K) convezione esterna (aria a ~20 m/s su tubo da ~80 mm)
EMISSIVITY = 0.75
SIGMA_SB = 5.67e-8
JENNINGS_K = 42545.0      # L(mm) = durata scarico * K / rpm  (onda a ~510 m/s, misura al centro controcono)
DATA_VERSION = 4          # 4 = angoli per lato

MODES = ["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"]
CHARACTERS = ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato / Standard", "Allungo Estremo (Volume Ridotto)"]
CRANKS = ["Bassa / Originale (~1.25:1)", "Media / Sport (~1.35:1)", "Alta / Spalle Piene (~1.50:1)"]
SILENCERS = ["Nessuno (scarico libero)", "Silenziatore Race corto", "Silenziatore Strada / Omologato"]
MATERIALS = ["Alluminio", "Ghisa"]
COOLINGS = ["Liquido (LC)", "Aria (AC)"]
PISTONS = ["Monofascia", "Bifascia"]

# rpm_off      : accordo a target*(1+rpm_off): al regime target il picco di ritorno arriva prima della chiusura
# belly_ratio  : Ø pancia / Ø flangia
# suction_frac : istante di ritorno della depressione (diffusore) in frazione della durata di scarico
# hdr_angle, baffle : angoli per lato
# dp           : contropressione media di progetto nell'espansione (bar relativi)
# st_len       : lunghezza spillo in diametri
MODE_DATA = {
    "Strada Sportiva":      dict(rpm_off=0.00, belly_ratio=2.95, suction_frac=0.47, hdr_angle=1.40, baffle=11.0,
                                 dp=0.08, st_len=12.0, egt=-35.0),
    "Pista / Racing":       dict(rpm_off=0.02, belly_ratio=3.05, suction_frac=0.45, hdr_angle=1.25, baffle=12.5,
                                 dp=0.10, st_len=10.5, egt=0.0),
    "Pista Extreme / Drag": dict(rpm_off=0.05, belly_ratio=3.15, suction_frac=0.44, hdr_angle=1.10, baffle=14.0,
                                 dp=0.12, st_len=9.5, egt=35.0),
}
# dp_mult: tiro ai medi = spillo piu' piccolo (piu' contropressione), allungo = spillo piu' grande
CHAR_DATA = {
    CHARACTERS[0]: dict(belly_delta=0.10, baffle_d=-1.5, suction_delta=0.015, dp_mult=1.15),
    CHARACTERS[1]: dict(belly_delta=0.00, baffle_d=0.0, suction_delta=0.0, dp_mult=1.00),
    CHARACTERS[2]: dict(belly_delta=-0.10, baffle_d=1.5, suction_delta=-0.015, dp_mult=0.87),
}
CRANK_DATA = {"Bassa": dict(dr=0.90, egt=-12.0, belly_mult=0.985),
              "Media": dict(dr=0.95, egt=0.0, belly_mult=1.000),
              "Alta": dict(dr=1.00, egt=18.0, belly_mult=1.035)}
SILENCER_K = {"Nessuno": 1.00, "Race": 1.08, "Strada": 1.22}

# Diffusore in 4 coni ad angolo progressivo che mantengono esattamente l'angolo medio richiesto
STAGE_NAMES = ["Header Trans", "Diffuser A", "Diffuser B", "Diffuser C"]
STAGE_FRAC = [0.12, 0.26, 0.31, 0.31]
STAGE_MULT = [0.45, 0.80, 1.10, 1.40]

DEFAULT_TARGET_LEN = {
    "Header": 30.0, "Header Trans": 15.0, "Diffuser A": 34.0, "Diffuser B": 35.0,
    "Diffuser C": 50.0, "Belly": 80.0, "Baffle": 60.0, "Stinger": 100.0,
}
SECTION_LABELS = {
    "Header": "Collettore", "Header Trans": "Raccordo diffusore", "Diffuser A": "Diffusore A",
    "Diffuser B": "Diffusore B", "Diffuser C": "Diffusore C", "Belly": "Pancia",
    "Baffle": "Controcono", "Stinger": "Spillo",
}
SECTION_SHORT = {
    "Header": "Collettore", "Header Trans": "Racc.", "Diffuser A": "Diff. A", "Diffuser B": "Diff. B",
    "Diffuser C": "Diff. C", "Belly": "Pancia", "Baffle": "Controcono", "Stinger": "Spillo",
}

Param = namedtuple("Param", "key label default kind choices group tip")

GROUPS = [
    ("engine", "Motore & distribuzione"),
    ("use", "Utilizzo & carattere"),
    ("thermo", "Termodinamica reale"),
    ("geom", "Geometria & taratura  (campi vuoti = calcolo automatico)"),
]

PARAM_SPECS = [
    Param("cc", "Cilindrata (cc)", "77.0", "entry", None, "engine",
          "Cilindrata totale. L'alesaggio viene ricavato da cilindrata e corsa."),
    Param("stroke", "Corsa albero (mm)", "39.2", "entry", None, "engine",
          "Corsa dell'albero motore. Serve per alesaggio, velocita' pistone e altezza reale delle luci."),
    Param("rod_len", "Interasse biella (mm)", "85.0", "entry", None, "engine",
          "Interasse della biella (AM6 ~85 mm). Serve per convertire la fasatura in altezza luce."),
    Param("comp_ratio", "Rapp. compress. geom. (:1)", "13.0", "entry", None, "engine",
          "Rapporto di compressione geometrico (dal PMS). Da questo si ricava il rapporto di espansione "
          "effettivo all'apertura dello scarico, che influenza la temperatura dei gas."),
    Param("ex_dur", "Fasatura scarico (\u00b0)", "194", "entry", None, "engine",
          "Durata totale apertura luce di scarico in gradi albero."),
    Param("tr_dur", "Fasatura travasi (\u00b0)", "128", "entry", None, "engine",
          "Durata totale apertura travasi in gradi albero. Blowdown = (scarico - travasi) / 2."),
    Param("ex_area", "Area luce scarico (mm\u00b2)", "510", "entry", None, "engine",
          "Area massima della finestra di scarico (larghezza x altezza)."),
    Param("target_rpm", "Regime picco target (RPM)", "12500", "entry", None, "engine",
          "Regime a cui vuoi il picco di potenza."),
    Param("flange_d", "Diametro flangia (mm)", "28.0", "entry", None, "engine",
          "Diametro interno all'attacco cilindro-espansione. Di norma area 1.0-1.25 volte quella della luce."),
    Param("int_duct", "Lung. condotto int. (mm)", "40.0", "entry", None, "engine",
          "Distanza dal bordo alto della luce alla flangia: fa parte del percorso dell'onda."),

    Param("mode", "Tipologia utilizzo", MODES[1], "combo", MODES, "use",
          "Cambia regime di accordo, \u00d8 pancia, angolo collettore e controcono, contropressione e lunghezza "
          "dello spillo."),
    Param("character", "Carattere erogazione", CHARACTERS[1], "combo", CHARACTERS, "use",
          "Tiro ai medi: pancia piu' grande, controcono piu' dolce, depressione piu' tardi, spillo piu' piccolo. "
          "Allungo: il contrario."),
    Param("silencer", "Silenziatore", SILENCERS[1], "combo", SILENCERS, "use",
          "Un silenziatore restrittivo richiede uno spillo piu' grande a parita' di contropressione."),
    Param("crank_comp", "Precompress. carter", CRANKS[1], "combo", CRANKS, "use",
          "Piu' precompressione = piu' portata di gas (rapporto di lavaggio), EGT piu' alta, pancia un po' piu' grande."),

    Param("squish", "Altezza squish (mm)", "0.8", "entry", None, "thermo",
          "Non cambia le misure dell'espansione: usato solo come controllo di plausibilita'."),
    Param("material", "Materiale cilindro", MATERIALS[0], "combo", MATERIALS, "thermo",
          "La ghisa trattiene piu' calore: EGT leggermente piu' alta."),
    Param("cooling", "Raffreddamento", COOLINGS[0], "combo", COOLINGS, "thermo",
          "Raffreddamento ad aria: EGT piu' alta."),
    Param("piston", "Tipo pistone", PISTONS[0], "combo", PISTONS, "thermo",
          "Pistone monofascia: EGT leggermente piu' alta."),
    Param("ambient_t", "Temp. aria ambiente (\u00b0C)", "20", "entry", None, "thermo",
          "Temperatura dell'aria: serve per la densita' (portata dei gas) e per il raffreddamento lungo il tubo."),
    Param("egt_meas", "EGT misurata flangia (\u00b0C)", "", "entry", None, "thermo",
          "OPZIONALE. Se hai una termocoppia in flangia inserisci il valore misurato: e' molto piu' affidabile "
          "della stima. Da qui la temperatura viene poi calcolata sezione per sezione."),
    Param("egt_meas2", "EGT misurata 2\u00b0 punto (\u00b0C)", "", "entry", None, "thermo",
          "OPZIONALE. Temperatura misurata con una seconda sonda piu' a valle (es. inizio spillo). "
          "Serve a tarare il raffreddamento lungo il tubo sul tuo scarico reale."),
    Param("egt_meas2_pos", "Posiz. 2\u00aa sonda (mm da flangia)", "", "entry", None, "thermo",
          "Distanza della seconda sonda dalla flangia, misurata lungo l'asse. Vuoto = inizio dello spillo."),

    Param("target_diff_angle", "Angolo medio diffusore (\u00b0/lato)", "7.0", "entry", None, "geom",
          "Semiangolo medio del diffusore (collettore escluso), PER LATO. Tipico 5-8\u00b0. "
          "Viene alzato automaticamente se la pancia non ci sta nella lunghezza accordata."),
    Param("hdr_angle", "Angolo collettore (\u00b0/lato)", "", "entry", None, "geom",
          "Conicita' del collettore per lato (tipico 1.1-1.5\u00b0). Vuoto = automatico secondo la tipologia. "
          "0 = cilindrico."),
    Param("baffle_angle", "Angolo controcono (\u00b0/lato)", "", "entry", None, "geom",
          "Semiangolo del cono di ritorno, per lato (tipico 1.5-2 volte il diffusore). "
          "Vuoto = automatico secondo tipologia e carattere."),
    Param("pipe_dp", "Contropressione media (bar)", "", "entry", None, "geom",
          "Pressione media nell'espansione sopra quella atmosferica, imposta dallo spillo. Tipico 0.06-0.15 bar. "
          "Vuoto = secondo tipologia e carattere. Ignorata se imposti il diametro dello spillo."),
    Param("stinger_d", "\u00d8 spillo (mm)", "", "entry", None, "geom",
          "Diametro interno dello spillo. Vuoto = calcolato come orifizio che scarica la portata dei gas "
          "con la contropressione scelta."),
    Param("stinger_len", "Lung. spillo (mm)", "", "entry", None, "geom",
          "Lunghezza dello spillo. Vuoto = multiplo del diametro secondo la tipologia."),
    Param("calib", "Taratura lunghezza (%)", "0", "entry", None, "geom",
          "Correzione empirica dei tempi d'onda. Se al banco l'espansione lavora troppo in alto: +%, "
          "troppo in basso: -%."),
]
SPEC_BY_KEY = {p.key: p for p in PARAM_SPECS}
DEFAULTS = {p.key: p.default for p in PARAM_SPECS}


# =====================================================================
#  FUNZIONI DI SUPPORTO
# =====================================================================
class InputError(ValueError):
    """Errore nei dati di ingresso (messaggio gia' leggibile dall'utente)."""


def piston_x(theta_deg, stroke, rod):
    """Distanza (mm) del cielo del pistone dal PMS a theta gradi dopo il PMS."""
    r = stroke / 2.0
    th = math.radians(theta_deg)
    s = r * math.sin(th)
    return r * (1.0 - math.cos(th)) + rod - math.sqrt(max(rod * rod - s * s, 0.0))


def exhaust_gamma(t_k):
    return min(1.38, max(1.30, 1.385 - 7.0e-5 * (t_k - 300.0)))


def sound_speed(t_k):
    return math.sqrt(exhaust_gamma(t_k) * R_EXH * t_k)


def gas_props(t_k):
    """Viscosita' (Sutherland), conducibilita' e cp dei gas combusti (approssimati come aria calda)."""
    mu = 1.716e-5 * (t_k / 273.15) ** 1.5 * (273.15 + 110.4) / (t_k + 110.4)
    k = 0.0241 * (t_k / 273.15) ** 0.81
    cp = 1010.0 + 0.19 * (t_k - 300.0)
    return mu, k, cp


def cooling_rate(d_mm, t_k, env):
    """Coefficiente k (1/mm) di dT/dx = -k (T - T_amb): resistenze in serie gas-parete-aria."""
    mdot, t_amb = env["mdot"], env["t_amb"]
    d = d_mm * 1e-3
    mu, kg, cp = gas_props(t_k)
    re = 4.0 * mdot / (math.pi * d * mu)
    pr = mu * cp / kg
    h_in = H_IN_PULSE * 0.023 * re ** 0.8 * pr ** 0.3 * kg / d
    h_out0 = H_OUT_CONV + 25.0
    t_w = t_amb + (t_k - t_amb) * h_in / (h_in + h_out0)
    h_out = H_OUT_CONV + EMISSIVITY * SIGMA_SB * (t_w * t_w + t_amb * t_amb) * (t_w + t_amb)
    u = 1.0 / (1.0 / h_in + 1.0 / h_out)
    return env["heat_mult"] * u * math.pi * d / (mdot * cp) * 1e-3


def _tan_side(deg):
    return math.tan(math.radians(deg))


def section_angle(d1, d2, length):
    """Angolo per lato del tronco di cono."""
    if length <= 0:
        return 0.0
    return math.degrees(math.atan(abs(d2 - d1) / (2.0 * length)))


def frustum_volume(d1, d2, length):
    return math.pi * length / 12.0 * (d1 * d1 + d1 * d2 + d2 * d2)


def _num(params, key, lo=None, hi=None, optional=False):
    label = SPEC_BY_KEY[key].label
    raw = params.get(key, DEFAULTS[key])
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "auto")):
        if optional:
            return None
        raise InputError(f"Manca il valore di \u00ab{label}\u00bb")
    try:
        val = float(str(raw).strip().replace(",", "."))
    except ValueError:
        raise InputError(f"Valore non numerico per \u00ab{label}\u00bb: {raw!r}") from None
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
            if raw is None or str(raw).strip().lower() in ("", "auto"):
                out[p.key] = ""
            else:
                try:
                    out[p.key] = float(str(raw).replace(",", "."))
                except ValueError:
                    out[p.key] = str(raw)
        else:
            out[p.key] = str(raw)
    return out


ANGLE_KEYS = ("target_diff_angle", "hdr_angle", "baffle_angle")


def upgrade_params(params, version=DATA_VERSION):
    """Accetta i progetti delle versioni precedenti: chiave egt_flange e angoli inclusi (versione < 4)."""
    params = dict(params)
    if "egt_meas" not in params and "egt_flange" in params:
        v = params["egt_flange"]
        params["egt_meas"] = "" if v is None or str(v).strip().lower() in ("", "auto") else v
    if version < 4:
        for key in ANGLE_KEYS:
            v = params.get(key)
            if v is None or str(v).strip().lower() in ("", "auto"):
                continue
            try:
                params[key] = round(float(str(v).replace(",", ".")) / 2.0, 3)
            except ValueError:
                pass
    return params


@lru_cache(maxsize=256)
def diffuser_stage_angles(th_avg):
    """Angoli dei 4 coni (piccoli vicino al collettore, aperti verso la pancia) con media esatta th_avg."""
    target = _tan_side(th_avg)

    def f(s):
        return sum(fr * _tan_side(s * m * th_avg) for fr, m in zip(STAGE_FRAC, STAGE_MULT)) - target

    lo, hi = 0.2, 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
    s = 0.5 * (lo + hi)
    return tuple(s * m * th_avg for m in STAGE_MULT)


def march_cone(t_k, t_s, d1, d2, length, env, samples=None, x0=0.0):
    """Avanza nel tronco di cono: ritorna (T uscita, tempo andata+ritorno accumulato)."""
    if length <= 0:
        return t_k, t_s
    mdot, t_amb, p_pipe = env["mdot"], env["t_amb"], env["p_pipe"]
    n = max(1, int(math.ceil(length / STEP_MM)))
    ds = length / n
    for i in range(n):
        d = d1 + (d2 - d1) * (i + 0.5) / n
        a = sound_speed(t_k)
        area = math.pi * (d * 1e-3) ** 2 / 4.0
        u = min(0.5 * a, mdot * R_EXH * t_k / (p_pipe * area))
        t_s += ds * 1e-3 * (1.0 / (a + u) + 1.0 / (a - u))
        t_k = t_amb + (t_k - t_amb) * math.exp(-cooling_rate(d, t_k, env) * ds)
        if samples is not None:
            samples.append((x0 + (i + 1) * ds, d1 + (d2 - d1) * (i + 1) / n, t_k))
    return t_k, t_s


def march_path(cones, t0_k, env, stop=None):
    t_k, t_s, x = t0_k, 0.0, 0.0
    for c in cones:
        length = c["len"]
        if stop is not None and x + length >= stop:
            part = max(0.0, stop - x)
            d_end = c["d1"] + (c["d2"] - c["d1"]) * (part / length if length > 0 else 0.0)
            return march_cone(t_k, t_s, c["d1"], d_end, part, env)
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], length, env)
        x += length
    return t_k, t_s


def march_times(cones, t0_k, env, positions):
    """Tempi di andata/ritorno (s) fino ai punti richiesti (in ordine crescente), in una sola passata."""
    out, i = [], 0
    t_k, t_s, x = t0_k, 0.0, 0.0
    for c in cones:
        length, d1, d2 = c["len"], c["d1"], c["d2"]

        def d_at(p):
            return d1 + (d2 - d1) * (p / length) if length > 0 else d1

        done = 0.0
        while i < len(positions) and positions[i] <= x + length:
            p = max(done, positions[i] - x)
            t_k, t_s = march_cone(t_k, t_s, d_at(done), d_at(p), p - done, env)
            done = p
            out.append(t_s)
            i += 1
        t_k, t_s = march_cone(t_k, t_s, d_at(done), d2, length - done, env)
        x += length
    out += [t_s] * (len(positions) - i)
    return out


def build_pipe(g, l_header, l_belly, diff_angle, stinger_d):
    d_hend = g["flange_d"] + 2.0 * l_header * _tan_side(g["hdr_angle"])
    l_diff = max(0.0, (g["belly_d"] - d_hend) / (2.0 * _tan_side(diff_angle)))

    cones = [
        {"name": "Duct", "d1": g["d_port"], "d2": g["flange_d"], "len": g["int_duct"]},
        {"name": "Header", "d1": g["flange_d"], "d2": d_hend, "len": l_header},
    ]
    d = d_hend
    for name, frac, ang in zip(STAGE_NAMES, STAGE_FRAC, diffuser_stage_angles(round(diff_angle, 6))):
        seg = frac * l_diff
        d2 = d + 2.0 * seg * _tan_side(ang)
        cones.append({"name": name, "d1": d, "d2": d2, "len": seg})
        d = d2
    cones[-1]["d2"] = g["belly_d"]

    l_baffle = (g["belly_d"] - stinger_d) / (2.0 * _tan_side(g["baffle_angle"]))
    l_stinger = g["stinger_len"] if g["stinger_len"] is not None else stinger_d * g["st_len_mult"]
    cones.append({"name": "Belly", "d1": g["belly_d"], "d2": g["belly_d"], "len": l_belly})
    cones.append({"name": "Baffle", "d1": g["belly_d"], "d2": stinger_d, "len": l_baffle})
    cones.append({"name": "Stinger", "d1": stinger_d, "d2": stinger_d, "len": l_stinger})
    return cones


def _pos_after(cones, last_name):
    x = 0.0
    for c in cones:
        x += c["len"]
        if c["name"] == last_name:
            return x
    return x


def cone_reflection_frac(d1, d2):
    """Baricentro (frazione della lunghezza da d1) della riflessione di un cono a diametro lineare.
    Peso |d lnA| ~ 1/d: il baricentro si sposta verso l'estremita' stretta."""
    q = d2 / d1
    if abs(q - 1.0) < 1e-4:
        return 0.5
    return 1.0 / math.log(q) - 1.0 / (q - 1.0)


def reflection_pos(cones, names):
    x = num = den = 0.0
    for c in cones:
        if c["name"] in names and c["len"] > 0 and abs(c["d2"] - c["d1"]) > 1e-9:
            w = abs(math.log(c["d2"] / c["d1"]))
            num += w * (x + c["len"] * cone_reflection_frac(c["d1"], c["d2"]))
            den += w
        x += c["len"]
    return num / den if den > 0 else None


def diffuser_refl_pos(cones):
    x = reflection_pos(cones, STAGE_NAMES)
    return x if x is not None else _pos_after(cones, "Header")


def baffle_refl_pos(cones):
    return reflection_pos(cones, ("Baffle",))


def baffle_mid_pos(cones):
    baffle = next(c for c in cones if c["name"] == "Baffle")
    return _pos_after(cones, "Belly") + baffle["len"] / 2.0


def orifice_flux(p0, t0, p_out=P_AMB):
    """Portata per unita' di area (kg/s/m2) di un orifizio isentropico con Cd, da p0/t0 a p_out."""
    g = exhaust_gamma(t0)
    pr = max(p_out / p0, (2.0 / (g + 1.0)) ** (g / (g - 1.0)))
    psi = math.sqrt(max(0.0, 2.0 * g / (g - 1.0) * (pr ** (2.0 / g) - pr ** ((g + 1.0) / g))))
    return CD_STINGER * p0 / math.sqrt(R_EXH * t0) * psi


def orifice_dp(mdot, t0, area_m2):
    """Contropressione (Pa) necessaria a far passare mdot nell'orifizio di area data."""
    if orifice_flux(P_AMB + 5.0e5, t0) * area_m2 < mdot:
        return 5.0e5
    return _bisect(lambda dp: orifice_flux(P_AMB + dp, t0) * area_m2 - mdot, 1.0, 5.0e5, iters=50)


def jet_mach(p0, t0, p_out=P_AMB):
    g = exhaust_gamma(t0)
    ratio = p0 / p_out
    return min(1.0, math.sqrt(max(0.0, 2.0 / (g - 1.0) * (ratio ** ((g - 1.0) / g) - 1.0))))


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


# =====================================================================
#  MOTORE DI CALCOLO
# =====================================================================
def _plug_index(ec, start, mid, end):
    """1 = picco dell'onda di ritorno esattamente alla chiusura, 0 = onda fuori dalla chiusura."""
    if start <= ec <= mid:
        return (ec - start) / (mid - start) if mid > start else 1.0
    if mid < ec <= end:
        return (end - ec) / (end - mid) if end > mid else 1.0
    return 0.0


BAND_FACTORS = (0.80, 0.85, 0.90, 0.95, 1.00, 1.05, 1.10, 1.15)


def compute_exhaust(params):
    """
    Calcola la geometria dell'espansione.
    params: dict {chiave: valore} (stringhe o numeri). Ritorna il dict del progetto
    (formato JSON usato dallo Studio Sagome 2D) con 'derived', 'timing', 'warnings', 'profile'.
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
    egt_meas2 = _num(params, "egt_meas2", 80, 1000, optional=True)
    egt_meas2_pos = _num(params, "egt_meas2_pos", 10, 3000, optional=True)
    th_target = _num(params, "target_diff_angle", 2, MAX_DIFF_ANGLE)
    hdr_ovr = _num(params, "hdr_angle", 0, 4, optional=True)
    baf_ovr = _num(params, "baffle_angle", 5, 25, optional=True)
    dp_ovr = _num(params, "pipe_dp", 0.02, 0.30, optional=True)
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
    a_piston = math.pi * bore * bore / 4.0
    x_eo = piston_x(180.0 - ex_dur / 2.0, stroke, rod_len)     # mm dal PMS al bordo alto della luce
    h_port = stroke - x_eo
    if h_port < 2.0:
        raise InputError("Fasatura di scarico troppo bassa: la luce risulta quasi inesistente.")
    w_port = ex_area / h_port
    blowdown = (ex_dur - tr_dur) / 2.0
    piston_speed = 2.0 * stroke * 1e-3 * target_rpm / 60.0
    v_clear = cc / (cr_geo - 1.0)
    cr_eff = 1.0 + (a_piston * x_eo / 1000.0) / v_clear        # espansione effettiva all'apertura scarico

    # ---------------- temperatura in flangia ----------------
    egt_auto = 548.0 + 3.2 * blowdown + md["egt"] + ck["egt"] - 12.0 * (cr_eff - 7.5)
    if mat == "Ghisa":
        egt_auto += 20.0
    if cooling.startswith("Aria"):
        egt_auto += 25.0
    if piston == "Monofascia":
        egt_auto += 10.0
    egt_auto = min(900.0, max(350.0, egt_auto))
    egt_estimated = egt_meas is None
    egt = egt_auto if egt_estimated else egt_meas
    if egt_meas2 is not None and egt_meas2 > egt - 10.0:
        raise InputError("La temperatura della seconda sonda deve essere piu' bassa dell'EGT in flangia "
                         "(almeno 10 \u00b0C).")

    # ---------------- portata e ambiente ----------------
    t_amb = amb_c + 273.15
    rho_amb = P_AMB / (287.0 * t_amb)
    mdot = rho_amb * (cc * 1e-6) * (target_rpm / 60.0) * ck["dr"] * (1.0 + 1.0 / AFR)
    env = {"mdot": mdot, "t_amb": t_amb, "heat_mult": 1.0, "p_pipe": P_AMB + 1.0e4}

    rpm_eff = target_rpm * (1.0 + md["rpm_off"])
    t_ex = ex_dur / (6.0 * rpm_eff) * (1.0 + calib / 100.0)

    d_port = math.sqrt(4.0 * ex_area / math.pi)
    t_flange_k = egt + 273.15

    def port_temp():
        """Temperatura alla luce, ricostruita all'indietro lungo il condotto nel cilindro."""
        decay = sum(cooling_rate(d_port + (flange_d - d_port) * (i + 0.5) / 50.0, t_flange_k, env)
                    * int_duct / 50.0 for i in range(50))
        return t_amb + (t_flange_k - t_amb) * math.exp(decay)

    # ---------------- parametri geometrici ----------------
    hdr_angle = hdr_ovr if hdr_ovr is not None else md["hdr_angle"]
    baf_angle = baf_ovr if baf_ovr is not None else min(22.0, max(6.0, md["baffle"] + ch["baffle_d"]))
    belly_d = flange_d * (md["belly_ratio"] + ch["belly_delta"]) * ck["belly_mult"]
    g = {
        "d_port": d_port, "flange_d": flange_d, "int_duct": int_duct, "belly_d": belly_d,
        "hdr_angle": hdr_angle, "baffle_angle": baf_angle,
        "stinger_len": st_len_ovr, "st_len_mult": md["st_len"],
    }
    suction_frac = md["suction_frac"] + ch["suction_delta"]
    lh_min = 2.0 * flange_d
    lb_min = max(40.0, 0.5 * belly_d)
    a_flange_area = math.pi * flange_d ** 2 / 4.0
    dp_target = (dp_ovr if dp_ovr is not None else md["dp"] * ch["dp_mult"]) * 1e5
    st_min, st_max = 0.25 * a_flange_area, 0.55 * a_flange_area

    def stinger_for(t_k):
        area = mdot / orifice_flux(P_AMB + dp_target, t_k) * 1e6 * sil_k
        clamped = not st_min <= area <= st_max
        area = min(max(area, st_min), st_max)
        return math.sqrt(4.0 * area / math.pi), clamped

    def dp_of(st_d, t_k):
        return orifice_dp(mdot, t_k, math.pi * st_d ** 2 / 4.0 * 1e-6 / sil_k)

    st_auto = st_d_ovr is None
    st_clamped = False
    if st_auto:
        stinger_d, st_clamped = stinger_for(STINGER_T0_K)
    else:
        stinger_d = st_d_ovr
    env["p_pipe"] = P_AMB + dp_of(stinger_d, STINGER_T0_K)
    if stinger_d >= 0.6 * belly_d:
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")

    def solve(diff_angle, st_d, t_port_k):
        def f_header(lh):
            cones = build_pipe(g, lh, 0.0, diff_angle, st_d)
            if cones[1]["d2"] >= 0.8 * belly_d:
                return 1.0
            return march_path(cones, t_port_k, env, diffuser_refl_pos(cones))[1] - suction_frac * t_ex

        lh = _solve_monotonic(f_header)
        clamped = lh is None or lh < lh_min
        if clamped:
            lh = lh_min

        def f_belly(lb):
            cones = build_pipe(g, lh, lb, diff_angle, st_d)
            return march_path(cones, t_port_k, env, baffle_refl_pos(cones))[1] - t_ex

        return lh, _solve_monotonic(f_belly), clamped

    state = {"diff_angle": th_target, "stinger_d": stinger_d, "st_clamped": st_clamped}

    def design():
        st_d = state["stinger_d"]
        diff_angle = state["diff_angle"]
        t_port_k = port_temp()
        for _ in range(8):
            while True:
                lh, lb, hdr_clamped = solve(diff_angle, st_d, t_port_k)
                if lb is not None and lb >= lb_min:
                    break
                if diff_angle >= MAX_DIFF_ANGLE:
                    raise InputError(
                        "L'espansione non ci sta nella lunghezza accordata: il regime e' troppo alto "
                        "per questa fasatura/flangia. Abbassa il regime target, il diametro flangia o il condotto interno."
                    )
                diff_angle = min(MAX_DIFF_ANGLE, diff_angle + 0.25)
            cones = build_pipe(g, lh, lb, diff_angle, st_d)
            t_st = march_path(cones, t_port_k, env, _pos_after(cones, "Baffle"))[0]
            new_d = st_d
            if st_auto:
                new_d, state["st_clamped"] = stinger_for(t_st)
            new_p = P_AMB + dp_of(new_d, t_st)
            converged = abs(new_d - st_d) < 0.01 and abs(new_p - env["p_pipe"]) < 100.0
            st_d = new_d
            env["p_pipe"] = new_p
            if converged:
                break
        state.update(diff_angle=diff_angle, stinger_d=st_d)
        return t_port_k, lh, lb, hdr_clamped

    t_port_k, lh, lb, header_clamped = design()

    # ---------------- taratura del raffreddamento con la seconda sonda ----------------
    heat_calibrated = egt_meas2 is not None
    pos2 = None
    if heat_calibrated:
        target_k = egt_meas2 + 273.15
        for _ in range(6):
            cones = build_pipe(g, lh, lb, state["diff_angle"], state["stinger_d"])
            pos2 = int_duct + egt_meas2_pos if egt_meas2_pos is not None else _pos_after(cones, "Baffle")
            if pos2 > _pos_after(cones, "Stinger"):
                raise InputError("La seconda sonda risulta oltre la fine dello scarico: controlla la posizione.")
            old_m = env["heat_mult"]

            def f_heat(log_m):
                env["heat_mult"] = math.exp(log_m)
                return target_k - march_path(cones, port_temp(), env, pos2)[0]

            lo, hi = math.log(0.05), math.log(20.0)
            if f_heat(lo) >= 0 or f_heat(hi) <= 0:
                raise InputError("La temperatura della seconda sonda non e' compatibile con l'EGT in flangia e la "
                                 "posizione indicata: controlla i valori misurati.")
            env["heat_mult"] = math.exp(_bisect(f_heat, lo, hi, iters=30))
            t_port_k, lh, lb, header_clamped = design()
            if abs(env["heat_mult"] / old_m - 1.0) < 0.005:
                break

    diff_angle, stinger_d, st_clamped = state["diff_angle"], state["stinger_d"], state["st_clamped"]
    if stinger_d >= 0.6 * belly_d:
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")
    cones = build_pipe(g, lh, lb, diff_angle, stinger_d)

    # ---------------- passata finale: profilo termico per sezione ----------------
    samples = [(0.0, cones[0]["d1"], t_port_k)]
    t_k, t_s, x = t_port_k, 0.0, 0.0
    sections = []
    for c in cones:
        t_in = t_k
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], c["len"], env, samples, x)
        x += c["len"]
        if c["name"] == "Duct":
            continue
        sections.append({
            "name": c["name"], "d1": c["d1"], "d2": c["d2"], "len": c["len"],
            "target_len": DEFAULT_TARGET_LEN[c["name"]], "bend": 0.0,
            "angle": section_angle(c["d1"], c["d2"], c["len"]),
            "temp_in_c": t_in - 273.15, "temp_out_c": t_k - 273.15,
            "sound_speed": sound_speed(0.5 * (t_in + t_k)),
        })
    sec = {s["name"]: s for s in sections}

    # ---------------- diagramma di fase (al regime target) ----------------
    deg_per_s = 6.0 * target_rpm
    x_ds = _pos_after(cones, "Header")
    x_dref = diffuser_refl_pos(cones)
    x_be = _pos_after(cones, "Diffuser C")
    x_bend = _pos_after(cones, "Belly")
    x_mid = baffle_mid_pos(cones)
    x_refl = baffle_refl_pos(cones)
    x_end = _pos_after(cones, "Baffle")
    tt = march_times(cones, t_port_k, env, [x_ds, x_dref, x_be, x_bend, x_mid, x_refl, x_end])
    ang = [v * deg_per_s for v in tt]
    timing = {
        "eo": 0.0, "to": blowdown, "bdc": ex_dur / 2.0, "tc": ex_dur - blowdown, "ec": ex_dur,
        "suction_start": ang[0], "suction_mid": ang[1], "suction_end": ang[2],
        "plug_start": ang[3], "plug_geo_mid": ang[4], "plug_mid": ang[5], "plug_end": ang[6],
    }

    # ---------------- banda di utilizzo (fuori dal regime di progetto) ----------------
    rows = []
    for f in BAND_FACTORS:
        n = target_rpm * f
        tn = march_times(cones, t_port_k, dict(env, mdot=mdot * f), [x_ds, x_be, x_bend, x_refl, x_end])
        a = [v * 6.0 * n for v in tn]
        rows.append({
            "rpm": n, "suction_start": a[0], "suction_end": a[1], "plug_start": a[2], "plug_mid": a[3],
            "plug_end": a[4], "index": _plug_index(ex_dur, a[2], a[3], a[4]),
            "suction_ok": a[0] <= ex_dur / 2.0 <= a[1],
        })
    t_ps, t_pm, t_pe = tt[3], tt[5], tt[6]
    band = {
        "rows": rows,
        "rpm_peak": ex_dur / (6.0 * t_pm),
        "rpm_lo": ex_dur / (6.0 * (t_pm + 0.5 * (t_pe - t_pm))),
        "rpm_hi": ex_dur / (6.0 * (t_pm - 0.5 * (t_pm - t_ps))),
        "rpm_suction_lo": (ex_dur / 2.0) / (6.0 * tt[2]),
    }

    # ---------------- grandezze derivate ----------------
    tuned_len = x_mid
    l_build = tuned_len - int_duct
    if l_build < 150.0:
        raise InputError(f"Lunghezza costruttiva troppo corta ({l_build:.0f} mm): controlla regime, fasatura e condotto interno.")
    stage_angles = [sec[n]["angle"] for n in STAGE_NAMES]
    l_diff = sum(sec[n]["len"] for n in STAGE_NAMES)
    d_hend = sec["Header"]["d2"]
    diff_mean = section_angle(d_hend, belly_d, l_diff)
    area_ratio = (belly_d / flange_d) ** 2
    t_st_k = sec["Stinger"]["temp_in_c"] + 273.15
    a_st = math.pi * stinger_d ** 2 / 4.0 * 1e-6
    mach_st = mdot * R_EXH * t_st_k / (P_AMB * a_st) / sound_speed(t_st_k)
    dp_bar = (env["p_pipe"] - P_AMB) / 1e5
    vol_mm3 = sum(frustum_volume(s["d1"], s["d2"], s["len"]) for s in sections if s["name"] != "Stinger")
    l_const_t = sound_speed(t_flange_k) * t_ex / 2.0 * 1000.0
    r_fp = a_flange_area / ex_area
    l_jennings = ex_dur * JENNINGS_K / rpm_eff
    jennings_pct = (tuned_len / l_jennings - 1.0) * 100.0

    derived = {
        "bore": bore, "piston_area": a_piston, "piston_speed": piston_speed, "x_eo": x_eo,
        "port_height": h_port, "port_width": w_port, "port_width_ratio": w_port / bore,
        "d_port_eq": d_port, "blowdown": blowdown, "cr_eff": cr_eff, "v_clear": v_clear,
        "egt": egt, "egt_auto": egt_auto, "egt_estimated": egt_estimated,
        "egt_port": t_port_k - 273.15, "egt_stinger": sec["Stinger"]["temp_in_c"],
        "egt_end": sec["Stinger"]["temp_out_c"], "a_flange": sound_speed(t_flange_k),
        "a_mean": 2.0 * tuned_len * 1e-3 / t_ex, "a_refl": 2.0 * x_refl * 1e-3 / t_ex,
        "t_ex_ms": t_ex * 1000.0, "mdot_gs": mdot * 1000.0,
        "rpm_eff": rpm_eff, "rpm_off_pct": md["rpm_off"] * 100.0, "suction_frac": suction_frac,
        "l_tuned": tuned_len, "l_refl": x_refl, "refl_offset": x_refl - x_mid, "l_build": l_build,
        "int_duct": int_duct, "tuned_len_const_t": l_const_t,
        "l_jennings": l_jennings, "jennings_pct": jennings_pct,
        "header_len": sec["Header"]["len"], "header_angle": hdr_angle, "d_header_end": d_hend,
        "diff_len": l_diff, "diff_angle": diff_mean, "diff_angle_target": th_target, "stage_angles": stage_angles,
        "belly_d": belly_d, "belly_len": sec["Belly"]["len"], "belly_area_ratio": area_ratio,
        "baffle_angle": baf_angle, "baffle_len": sec["Baffle"]["len"],
        "stinger_d": stinger_d, "stinger_len": sec["Stinger"]["len"], "stinger_auto": st_auto,
        "stinger_area_ratio": (math.pi * stinger_d ** 2 / 4.0) / a_flange_area, "stinger_mach": mach_st,
        "stinger_jet_mach": jet_mach(env["p_pipe"], t_st_k), "stinger_clamped": st_clamped,
        "pipe_dp": dp_bar, "pipe_dp_target": dp_target / 1e5,
        "heat_mult": env["heat_mult"], "heat_calibrated": heat_calibrated,
        "total_len": sum(s["len"] for s in sections), "volume_l": vol_mm3 / 1e6,
        "volume_ratio": vol_mm3 / 1e3 / cc, "flange_to_port_area": r_fp,
        "x_marks": {"diffuser_start": x_ds, "diffuser_refl": x_dref, "belly_start": x_be, "belly_end": x_bend,
                    "tuned": x_mid, "refl": x_refl, "baffle_end": x_end, "probe2": pos2},
        "band": band,
    }

    # ---------------- verifiche ----------------
    if not egt_estimated:
        add("info", f"EGT flangia misurata {egt:.0f} \u00b0C (la stima sarebbe {egt_auto:.0f} \u00b0C).")
    else:
        add("info", f"EGT flangia stimata {egt:.0f} \u00b0C (empirica). Con una misura reale in flangia il calcolo migliora.")
    add("info", f"Temperatura gas: luce {derived['egt_port']:.0f} \u00b0C \u2192 flangia {egt:.0f} \u00b0C \u2192 "
                f"spillo {derived['egt_stinger']:.0f} \u00b0C. Con EGT costante la riflessione sarebbe a "
                f"{l_const_t:.0f} mm ({l_const_t - x_refl:+.0f} mm).")
    if heat_calibrated:
        m = env["heat_mult"]
        lvl = "warn" if not 0.4 <= m <= 2.5 else "ok"
        add(lvl, f"Raffreddamento tarato sulla 2\u00aa sonda ({egt_meas2:.0f} \u00b0C a {pos2 - int_duct:.0f} mm dalla "
                 f"flangia): coefficiente \u00d7{m:.2f} rispetto al modello"
                 + (". Molto lontano dal modello: verifica sonda e posizione." if lvl == "warn" else "."))
    else:
        add("info", "Raffreddamento da modello fisico (convezione interna pulsante + aria esterna + irraggiamento), "
                    "non tarato: con una 2\u00aa sonda di temperatura il profilo termico diventa reale.")

    if r_fp < 0.9:
        add("warn", f"Flangia piccola: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Strozza lo scarico.")
    elif r_fp > 1.4:
        add("warn", f"Flangia molto grande: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Riduce l'intensita' dell'onda.")
    else:
        add("ok", f"Flangia/luce: rapporto aree {r_fp:.2f} (ideale 1.0-1.25).")

    pw = derived["port_width_ratio"]
    if pw > 0.72:
        add("warn", f"Luce di scarico larga {w_port:.1f} mm = {pw * 100:.0f}% dell'alesaggio ({bore:.1f} mm): "
                    "oltre ~70% e' difficile da realizzare. Controlla area e fasatura.")
    else:
        add("ok", f"Luce scarico: {h_port:.1f} mm di altezza x {w_port:.1f} mm di larghezza ({pw * 100:.0f}% dell'alesaggio).")

    if blowdown < 20 or blowdown > 45:
        add("warn", f"Blowdown di {blowdown:.0f}\u00b0 fuori dal campo tipico (25-40\u00b0).")
    else:
        add("ok", f"Blowdown {blowdown:.0f}\u00b0 nel campo tipico.")

    if piston_speed > 22.0:
        add("warn", f"Velocita' media pistone {piston_speed:.1f} m/s: oltre i limiti tipici (20-22 m/s).")

    if abs(diff_angle - th_target) > 1e-6:
        add("warn", f"Angolo diffusore portato da {th_target:.2f}\u00b0 a {diff_angle:.2f}\u00b0 per lato: con l'angolo "
                    f"richiesto la pancia sarebbe risultata piu' corta del minimo ({lb_min:.0f} mm).")
    else:
        add("ok", f"Angolo medio diffusore {diff_mean:.1f}\u00b0/lato come richiesto; coni a "
                  f"{', '.join(f'{a:.1f}' for a in stage_angles)}\u00b0/lato.")
    if stage_angles[-1] > 11.0:
        add("warn", f"L'ultimo cono del diffusore e' a {stage_angles[-1]:.1f}\u00b0/lato: oltre ~11\u00b0 il flusso "
                    "tende a staccarsi dalla parete.")
    if header_clamped:
        add("warn", f"Collettore portato al minimo costruttivo ({lh_min:.0f} mm): la depressione del diffusore "
                    "arrivera' leggermente in ritardo. Riduci il condotto interno o aumenta l'angolo diffusore.")
    if hdr_angle > 0 and not 0.8 <= hdr_angle <= 2.3:
        add("info", f"Collettore a {hdr_angle:.2f}\u00b0/lato: fuori dal campo usuale 0.8-2.3\u00b0/lato.")
    b_ratio = baf_angle / diff_mean if diff_mean > 0 else 0.0
    if 1.4 <= b_ratio <= 2.3:
        add("ok", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore (tipico 1.5-2).")
    else:
        add("info", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore: di solito 1.5-2 volte. "
                    "Piu' ripido = picco piu' forte ma banda piu' stretta.")

    if 7.0 <= area_ratio <= 12.0:
        add("ok", f"Rapporto aree pancia/flangia {area_ratio:.1f} (tipico 7-12).")
    else:
        add("warn", f"Rapporto aree pancia/flangia {area_ratio:.1f} fuori dal campo tipico 7-12.")
    if sec["Belly"]["len"] > 2.5 * belly_d:
        add("info", "Pancia molto lunga: puoi ridurre l'angolo del diffusore per allungarlo e guadagnare banda.")

    add("info", f"Spillo \u00d8{stinger_d:.1f} mm ({'calcolato' if st_auto else 'impostato'}) = "
                f"{stinger_d / flange_d:.2f} \u00d7 \u00d8 flangia: contropressione media {dp_bar:.3f} bar, "
                f"Mach medio {mach_st:.2f}, Mach del getto {derived['stinger_jet_mach']:.2f}.")
    if st_clamped:
        add("warn", f"Lo spillo calcolato per {dp_target / 1e5:.2f} bar usciva dai limiti (25-55% dell'area flangia) "
                    f"ed e' stato limitato: la contropressione reale e' {dp_bar:.3f} bar.")
    if dp_bar > 0.22:
        add("warn", f"Contropressione {dp_bar:.2f} bar molto alta: rischio di surriscaldamento del pistone.")
    elif dp_bar < 0.05:
        add("warn", f"Contropressione {dp_bar:.3f} bar bassa: spillo grande, onda di ritorno del controcono debole.")

    add("info", f"Riflessione effettiva del controcono a {x_refl:.0f} mm dalla luce, {x_refl - x_mid:.0f} mm oltre "
                "il centro geometrico (il cono riflette di piu' dove si stringe).")
    lvl = "ok" if abs(jennings_pct) <= 10.0 else "warn"
    add(lvl, f"Confronto Jennings (onda 510 m/s, al centro controcono): {l_jennings:.0f} mm; questo calcolo "
             f"{tuned_len:.0f} mm ({jennings_pct:+.1f}%). Velocita' equivalente dell'onda {derived['a_mean']:.0f} m/s."
             + ("" if lvl == "ok" else " Differenza ampia: verifica EGT e taratura al banco."))

    t = timing
    if t["suction_start"] <= t["bdc"] <= t["suction_end"]:
        add("ok", f"Depressione riflessa da {t['suction_start']:.0f}\u00b0 a {t['suction_end']:.0f}\u00b0: copre il PMI "
                  f"({t['bdc']:.0f}\u00b0) e aiuta il lavaggio (travasi aperti a {t['to']:.0f}\u00b0).")
    else:
        add("warn", f"La depressione riflessa ({t['suction_start']:.0f}\u00b0-{t['suction_end']:.0f}\u00b0) non copre il PMI "
                    f"({t['bdc']:.0f}\u00b0): controlla collettore e angolo diffusore.")
    add("info", f"Picco di pressione del controcono a {t['plug_mid']:.0f}\u00b0, chiusura scarico a {t['ec']:.0f}\u00b0 "
                f"(anticipo {t['ec'] - t['plug_mid']:.0f}\u00b0; espansione accordata a {band['rpm_peak']:.0f} RPM).")
    add("info", f"Banda di accordo stimata (onda di ritorno \u2265 50% alla chiusura): {band['rpm_lo']:.0f}-"
                f"{band['rpm_hi']:.0f} RPM. Sotto {band['rpm_suction_lo']:.0f} RPM la depressione non copre piu' il PMI.")

    if squish < 0.5:
        add("warn", f"Squish {squish:.2f} mm molto stretto: rischio contatto pistone-testa.")
    elif squish > 1.8:
        add("info", f"Squish {squish:.2f} mm piuttosto aperto (non influenza l'espansione).")
    if calib != 0:
        add("info", f"Taratura lunghezza attiva: {calib:+.1f}%.")

    results = {
        "tuned_length_theory": tuned_len, "tuned_length_build": l_build, "belly_diameter": belly_d,
        "stinger_diameter": stinger_d, "diffuser_angle": diff_mean, "egt_flange": egt,
        "wave_speed": derived["a_mean"], "tuned_rpm": band["rpm_peak"], "pipe_dp_bar": dp_bar,
    }
    return {
        "project_name": f"{cc:.0f}cc_{target_rpm:.0f}rpm_{mode.split(' ')[0]}",
        "version": DATA_VERSION,
        "angle_convention": "per_side",
        "parameters": normalize_params(params),
        "results": results,
        "sections": sections,
        "derived": derived,
        "timing": timing,
        "warnings": warns,
        "profile": [[round(xx, 1), round(dd, 2), round(tk_ - 273.15, 1)] for xx, dd, tk_ in samples],
    }


def format_report(data):
    """Report di testo leggibile."""
    d, t = data["derived"], data["timing"]
    p = {k: (f"{v:g}" if isinstance(v, float) else v) for k, v in data["parameters"].items()}
    lines = [
        "=== ESPANSIONE 2T - REPORT DI CALCOLO ===",
        f"Motore: {p['cc']} cc | alesaggio {d['bore']:.1f} x corsa {p['stroke']} mm | biella {p['rod_len']} mm "
        f"| vel. media pistone {d['piston_speed']:.1f} m/s",
        f"Utilizzo: {p['mode']} | Carattere: {p['character']}",
        f"Silenziatore: {p['silencer']} | Carter: {p['crank_comp']}",
        f"Cilindro: {p['material']} - {p['cooling']} | Pistone: {p['piston']} | Squish: {p['squish']} mm",
        "",
        "--- LUCI E TERMODINAMICA ---",
        f"Scarico {p['ex_dur']}\u00b0 / Travasi {p['tr_dur']}\u00b0 | Blowdown: {d['blowdown']:.1f}\u00b0",
        f"Luce scarico: {d['port_height']:.1f} x {d['port_width']:.1f} mm ({d['port_width_ratio'] * 100:.0f}% alesaggio)",
        f"Compressione effettiva allo scarico: {d['cr_eff']:.2f}:1 | portata gas {d['mdot_gs']:.1f} g/s "
        f"(aria {p['ambient_t']} \u00b0C)",
        f"EGT: luce {d['egt_port']:.0f} -> flangia {d['egt']:.0f} ({'stimata' if d['egt_estimated'] else 'misurata'}) "
        f"-> spillo {d['egt_stinger']:.0f} -> uscita {d['egt_end']:.0f} \u00b0C",
        f"Raffreddamento: {'tarato con la 2a sonda' if d['heat_calibrated'] else 'modello fisico non tarato'} "
        f"(coefficiente x{d['heat_mult']:.2f})",
        f"Velocita' del suono in flangia: {d['a_flange']:.0f} m/s | velocita' equivalente dell'onda "
        f"(riferita al centro controcono): {d['a_mean']:.0f} m/s",
        f"Contropressione media: {d['pipe_dp']:.3f} bar | regime di accordo: {d['band']['rpm_peak']:.0f} RPM "
        f"(target {p['target_rpm']} + {d['rpm_off_pct']:.0f}%)",
        "",
        "--- GEOMETRIA (\u00d8 INIZIALE -> FINALE | LUNGHEZZA | ANGOLO PER LATO | TEMPERATURA GAS) ---",
    ]
    for s in data["sections"]:
        lines.append(f"{SECTION_LABELS.get(s['name'], s['name']):<19}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | "
                     f"{s['len']:7.2f} mm | {s['angle']:6.2f}\u00b0 | {s['temp_in_c']:4.0f} -> {s['temp_out_c']:4.0f} \u00b0C")
    flange = data["sections"][0]["d1"]
    lines += [
        "",
        "--- RIEPILOGO ---",
        f"Lunghezza accordata (bordo luce -> centro controcono): {d['l_tuned']:.1f} mm",
        f"Lunghezza costruttiva (flangia -> centro controcono):  {d['l_build']:.1f} mm",
        f"Punto di riflessione effettivo del controcono: {d['l_refl']:.1f} mm dalla luce "
        f"({d['refl_offset']:+.0f} mm rispetto al centro)",
        f"Formula di Jennings (onda 510 m/s): {d['l_jennings']:.1f} mm (questo calcolo {d['jennings_pct']:+.1f}%)",
        f"Con EGT costante (= flangia) la riflessione sarebbe a: {d['tuned_len_const_t']:.1f} mm",
        f"Lunghezza totale flangia -> fine spillo: {d['total_len']:.1f} mm",
        f"Diametro pancia: {d['belly_d']:.1f} mm (rapporto aree {d['belly_area_ratio']:.1f}) | "
        f"spillo: {d['stinger_d']:.1f} mm ({d['stinger_d'] / flange:.2f} x flangia, Mach medio {d['stinger_mach']:.2f})",
        f"Volume espansione (senza spillo): {d['volume_l']:.2f} L ({d['volume_ratio']:.0f} x cilindrata)",
        "",
        "--- DIAGRAMMA DI FASE (gradi dopo apertura scarico, regime target) ---",
        f"Travasi aprono {t['to']:.0f}\u00b0 | PMI {t['bdc']:.0f}\u00b0 | travasi chiudono {t['tc']:.0f}\u00b0 | "
        f"scarico chiude {t['ec']:.0f}\u00b0",
        f"Depressione riflessa: {t['suction_start']:.0f}\u00b0 -> {t['suction_end']:.0f}\u00b0",
        f"Pressione di ritorno: {t['plug_start']:.0f}\u00b0 -> {t['plug_end']:.0f}\u00b0 (picco {t['plug_mid']:.0f}\u00b0)",
        "",
        "--- BANDA DI UTILIZZO (solo accordo dell'onda: non e' una curva di potenza) ---",
        f"Banda di accordo: {d['band']['rpm_lo']:.0f} - {d['band']['rpm_hi']:.0f} RPM | "
        f"picco {d['band']['rpm_peak']:.0f} RPM",
        "    RPM | picco ritorno | anticipo su chiusura | indice onda | depressione al PMI",
    ]
    for r in d["band"]["rows"]:
        lines.append(f"{r['rpm']:7.0f} | {r['plug_mid']:12.0f}\u00b0 | {t['ec'] - r['plug_mid']:+19.0f}\u00b0 | "
                     f"{r['index'] * 100:10.0f}% | {'si' if r['suction_ok'] else 'NO'}")
    lines += [
        "",
        "--- VERIFICHE ---",
    ]
    tag = {"ok": "[OK]  ", "info": "[i]   ", "warn": "[!]   ", "err": "[ERR] "}
    for lvl, txt in data["warnings"]:
        lines.append(tag.get(lvl, "") + txt)
    lines += ["", "Nota: modello di PRIMA approssimazione. Per la messa a punto finale servono prove al banco:",
              "usa il campo 'Taratura lunghezza' per correggere in base ai risultati."]
    return "\n".join(lines)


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
        ("tuned", "Lunghezza accordata (luce \u2192 \u00bd controcono)"),
        ("build", "Lunghezza costruttiva (flangia \u2192 \u00bd controcono)"),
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
        ttk.Button(row2, text="Ripristina esempio TPR 77 AM6", command=self.reset_defaults).pack(side=tk.LEFT)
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

        frame_chk = ttk.LabelFrame(right, text=" Verifiche & suggerimenti ", style="Section.TLabelframe")
        frame_chk.pack(side=tk.TOP, fill=tk.X, padx=2, pady=4)
        self.txt_checks = tk.Text(frame_chk, height=7, wrap="word", font=("Segoe UI", 9), bd=0, bg="#FAFAFA",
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
        self.tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.txt_summary = tk.Text(tab_rep, font=("Consolas", 10), bg="#1E1E1E", fg="#00FFCC", insertbackground="white",
                                   bd=0, padx=10, pady=10)
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

    # ---------------- logica ----------------
    def _schedule_calc(self, *_args):
        if not self.var_auto.get():
            return
        if self._after_id is not None:
            self.parent.after_cancel(self._after_id)
        self._after_id = self.parent.after(400, self._auto_calc)

    def _auto_calc(self):
        self._after_id = None
        self.calculate_exhaust(silent=True)

    def _apply_params(self, params, fill_defaults=False, version=DATA_VERSION):
        params = upgrade_params(params, version)
        for key, var in self.vars.items():
            if key in params:
                v = params[key]
                var.set("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)))
            elif fill_defaults:
                var.set(DEFAULTS[key])

    def reset_defaults(self):
        self._apply_params(DEFAULTS)
        self.calculate_exhaust()

    def set_parameters_from_data(self, data):
        params = data.get("parameters", {})
        if not params:
            return
        self._apply_params(params, fill_defaults=True, version=data.get("version", 1))
        self.calculate_exhaust(sync_to_app2=False, silent=True)

    def load_project_file(self):
        filepath = filedialog.askopenfilename(filetypes=[("Progetto JSON", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Errore caricamento", f"Impossibile leggere il file: {e}")
            return
        if not data.get("parameters"):
            messagebox.showerror("Errore caricamento", "Il file non contiene parametri di progetto.")
            return
        self._apply_params(data["parameters"], fill_defaults=True, version=data.get("version", 1))
        self.calculate_exhaust()

    def calculate_exhaust(self, sync_to_app2=True, silent=False):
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
            self.app2_ref.load_project_from_data(data, sync_app1=False, keep_inputs=True)

    def _calc_error(self, message, silent):
        self._set_checks([("err", message)])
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
            text=f"Lunghezza accordata (luce \u2192 \u00bd controcono) \u00b7 Jennings {x['l_jennings']:.0f} mm "
                 f"({x['jennings_pct']:+.1f}%)")
        self.kpi["diff"].config(text=f"{x['diff_angle']:.1f}\u00b0/lato")
        self.kpi["egt"].config(text=f"{x['egt']:.0f} \u2192 {x['egt_stinger']:.0f} \u00b0C")
        cal = " \u00b7 raffr. tarato" if x["heat_calibrated"] else ""
        self.kpi_caption["egt"].config(
            text=("EGT flangia (stimata) \u2192 spillo" if x["egt_estimated"] else "EGT flangia (misurata) \u2192 spillo")
            + cal)
        b = x["band"]
        self.kpi["band"].config(text=f"{b['rpm_lo'] / 1000:.1f}\u2013{b['rpm_hi'] / 1000:.1f}k")
        self.kpi_caption["band"].config(
            text=f"Banda di accordo dell'onda, picco {b['rpm_peak']:.0f} RPM (onda equiv. {x['a_mean']:.0f} m/s)")
        self.kpi["vol"].config(text=f"{x['volume_l']:.2f} L")
        self.kpi_caption["vol"].config(text=f"Volume espansione ({x['volume_ratio']:.0f}\u00d7 cilindrata)")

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
        self.tree.delete(*self.tree.get_children())
        pos = 0.0
        for i, s in enumerate(d["sections"]):
            self.tree.insert("", tk.END, tags=("odd",) if i % 2 else (), values=(
                SECTION_LABELS.get(s["name"], s["name"]), f"{s['d1']:.2f}", f"{s['d2']:.2f}", f"{s['len']:.2f}",
                f"{s['angle']:.2f}", f"{pos:.1f}", f"{s['temp_in_c']:.0f}", f"{s['temp_out_c']:.0f}",
                f"{s['sound_speed']:.0f}"))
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
        duct = x_["int_duct"]
        total = prof[-1][0]
        max_d = max(p[1] for p in prof)
        pl, pr, pt, pb = 30, 70, 50, 62
        sx = (w - pl - pr) / total
        avail_h = max(h - pt - pb, 60)
        sy = sx if self.var_true_scale.get() else min(avail_h / max_d, sx * 3.0)
        sy = min(sy, avail_h / max_d)
        cy = pt + avail_h / 2.0
        temps = [p[2] for p in prof]
        t_min, t_max = min(temps), max(temps)
        span = max(1.0, t_max - t_min)

        def X(pos):
            return pl + pos * sx

        c.create_text(pl, 16, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Profilo dell'espansione dal bordo alto della luce \u2013 colore = temperatura del gas")

        for (x0, d0, t0), (x1, d1, _) in zip(prof, prof[1:]):
            col = temp_color((t0 - t_min) / span)
            c.create_polygon(X(x0), cy - d0 / 2 * sy, X(x1), cy - d1 / 2 * sy,
                             X(x1), cy + d1 / 2 * sy, X(x0), cy + d0 / 2 * sy, fill=col, outline=col)
        top = [v for pos, dd, _ in prof for v in (X(pos), cy - dd / 2 * sy)]
        bot = [v for pos, dd, _ in prof for v in (X(pos), cy + dd / 2 * sy)]
        c.create_line(*top, fill="#263238", width=1.3)
        c.create_line(*bot, fill="#263238", width=1.3)
        c.create_line(X(0), cy, X(total), cy, fill="#607D8B", dash=(6, 4))

        r_fl = secs[0]["d1"] / 2.0 * sy
        c.create_line(X(duct), cy - r_fl - 6, X(duct), cy + r_fl + 6, fill="#37474F", width=2)
        if duct * sx > 40:
            c.create_text(X(duct / 2), cy + r_fl + 8, text="cilindro", anchor="n", font=("Segoe UI", 7),
                          fill="#78909C")

        pos = duct
        yd_base = cy + max_d / 2.0 * sy + 14
        for i, s in enumerate(secs):
            x1, x2 = X(pos), X(pos + s["len"])
            r1, r2 = s["d1"] / 2.0 * sy, s["d2"] / 2.0 * sy
            c.create_line(x2, cy - r2, x2, cy + r2, fill="#455A64")
            if x2 - x1 > 54:
                c.create_text((x1 + x2) / 2, cy, text=SECTION_SHORT.get(s["name"], s["name"]), font=("Segoe UI", 8),
                              fill="#263238")

            yd = yd_base + (i % 2) * 16
            c.create_line(x1, yd, x2, yd, fill="#78909C")
            c.create_line(x1, yd - 3, x1, yd + 3, fill="#78909C")
            c.create_line(x2, yd - 3, x2, yd + 3, fill="#78909C")
            if x2 - x1 > 18:
                c.create_text((x1 + x2) / 2, yd - 7, text=f"{s['len']:.0f}", font=("Segoe UI", 7), fill="#455A64")

            if s["name"] == "Header":
                c.create_text(x1, cy - r1 - 5, text=f"\u00d8{s['d1']:.1f}", anchor="s", font=("Segoe UI", 8, "bold"),
                              fill=ACCENT)
            elif s["name"] in ("Belly", "Stinger"):
                c.create_text((x1 + x2) / 2, cy - r1 - 5, text=f"\u00d8{s['d1']:.1f}", anchor="s",
                              font=("Segoe UI", 8, "bold"), fill=ACCENT)
            pos += s["len"]

        x_t = X(x_["l_tuned"])
        c.create_line(x_t, pt - 14, x_t, yd_base + 20, fill="#D81B60", dash=(5, 3), width=1.5)
        c.create_text(x_t, pt - 18, text=f"Lt = {x_['l_tuned']:.0f} mm", anchor="se", font=("Segoe UI", 9, "bold"),
                      fill="#D81B60")
        marks = x_["x_marks"]
        x_r = X(marks["refl"])
        c.create_line(x_r, pt - 8, x_r, yd_base + 20, fill="#6A1B9A", dash=(2, 3), width=1.2)
        c.create_text(x_r + 3, pt - 18, text=f"riflessione eff. {marks['refl']:.0f}", anchor="sw",
                      font=("Segoe UI", 8), fill="#6A1B9A")
        if marks.get("probe2") is not None:
            x_p = X(marks["probe2"])
            c.create_line(x_p, cy - max_d / 2.0 * sy - 2, x_p, cy - max_d / 2.0 * sy - 14, fill="#2E7D32", width=2,
                          arrow=tk.FIRST)
            c.create_text(x_p, cy - max_d / 2.0 * sy - 16, text="2\u00aa sonda", anchor="s", font=("Segoe UI", 7),
                          fill="#2E7D32")
        if not self.var_true_scale.get():
            c.create_text(w - pr, 16, anchor="e", text="altezze esagerate", font=("Segoe UI", 8, "italic"),
                          fill="#EF6C00")

        lx, ly0, ly1 = w - pr + 34, pt + 5, h - pb - 5
        steps = 40
        for i in range(steps):
            ya = ly0 + (ly1 - ly0) * i / steps
            yb = ly0 + (ly1 - ly0) * (i + 1) / steps
            c.create_rectangle(lx, ya, lx + 14, yb, fill=temp_color(1 - i / steps), outline="")
        c.create_text(lx + 7, ly0 - 10, text=f"{t_max:.0f}\u00b0C", font=("Segoe UI", 8))
        c.create_text(lx + 7, ly1 + 10, text=f"{t_min:.0f}\u00b0C", font=("Segoe UI", 8))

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
        c.create_line(X(t["ec"]), 40, X(t["ec"]), 176, fill="#C62828", dash=(4, 3), width=1.5)
        self._draw_band(c, w, max(c.winfo_height(), 420), d)

    def _draw_band(self, c, w, h, d):
        band, ex_dur = d["derived"]["band"], d["timing"]["ec"]
        rows = band["rows"]
        top, bottom, ml, mr = 228, h - 34, 60, 24
        if bottom - top < 80:
            return
        n0, n1 = rows[0]["rpm"], rows[-1]["rpm"]
        target = float(d["parameters"]["target_rpm"])

        def X(n):
            return ml + (n - n0) / (n1 - n0) * (w - ml - mr)

        def Y(v):
            return bottom - v * (bottom - top)

        c.create_text(10, top - 32, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Banda di accordo \u2013 quanto l'onda di ritorno del controcono cade sulla chiusura dello "
                           "scarico (non \u00e8 una curva di potenza)")
        c.create_rectangle(X(n0), Y(1), X(n1), Y(0), fill="#FAFAFA", outline="#CFD8DC")
        x_s = X(min(max(band["rpm_suction_lo"], n0), n1))
        c.create_rectangle(x_s, Y(1), X(n1), Y(0), fill="#E0F2F1", outline="")
        c.create_text(x_s + 4, Y(1) + 4, anchor="nw", text="depressione sul PMI", font=("Segoe UI", 7),
                      fill="#00695C")
        x_lo, x_hi = X(max(band["rpm_lo"], n0)), X(min(band["rpm_hi"], n1))
        for v in (0.25, 0.5, 0.75, 1.0):
            c.create_line(X(n0), Y(v), X(n1), Y(v), fill="#ECEFF1", dash=(2, 2) if v != 0.5 else (4, 2))
            c.create_text(X(n0) - 4, Y(v), anchor="e", text=f"{v * 100:.0f}%", font=("Segoe UI", 7), fill="#78909C")

        # tempi d'onda (s) quasi indipendenti dal regime: si interpolano tra le righe e si riconvertono in gradi
        secs = [(r["rpm"], r["plug_start"] / (6 * r["rpm"]), r["plug_mid"] / (6 * r["rpm"]),
                 r["plug_end"] / (6 * r["rpm"])) for r in rows]
        pts = []
        steps = 160
        for i in range(steps + 1):
            n = n0 + (n1 - n0) * i / steps
            j = min(len(secs) - 2, max(0, next((k for k in range(len(secs) - 1) if secs[k + 1][0] >= n), 0)))
            (na, *ta), (nb, *tb) = secs[j], secs[j + 1]
            f = (n - na) / (nb - na)
            tt = [a + (b - a) * f for a, b in zip(ta, tb)]
            pts += [X(n), Y(_plug_index(ex_dur, *(v * 6 * n for v in tt)))]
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
        filepath = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("Progetto JSON", "*.json")],
            initialfile=f"{self.calculated_data['project_name']}.json",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(self.calculated_data, f, indent=2)
            messagebox.showinfo("Esportazione completata", f"File di progetto salvato:\n{filepath}")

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


def cut_outline(pat, tab_w=0.0, num_pts=120):
    """Contorno di taglio (con linguetta di sormonto sul bordo di giunzione) e linea di piega, o None."""
    poly = pattern_outline(pat, num_pts)
    if tab_w <= 0.0:
        return poly, None
    if pat["is_cylinder"] and pat["miter_rad"] == 0.0:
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
        lines = [f"Cilindro \u00d8 {2 * pat['r1']:.2f} mm | circonferenza {2 * math.pi * pat['r1']:.2f} mm | "
                 f"lunghezza asse {pat['seg_len']:.2f} mm"]
    else:
        lines = [f"Tronco di cono \u00d8 {2 * pat['r1']:.2f} \u2192 {2 * pat['r2']:.2f} mm | generatrice {pat['seg_len']:.2f} mm",
                 f"R interno {pat['R_inner']:.2f} mm | R esterno {pat['R_outer']:.2f} mm | "
                 f"angolo di sviluppo {pat['angle_deg']:.2f}\u00b0"]
    extra = [f"taglio d'estremit\u00e0 (miter) {math.degrees(pat['miter_rad']):.2f}\u00b0"]
    if pat.get("weld", 0.0) > 0:
        extra.append(f"include ritiro saldatura +{pat['weld'] / 2:.2f} mm per lato (asse {pat['axial_nominal']:.2f}"
                     f" \u2192 {pat['axial_len']:.2f} mm)")
    if pat.get("tab", 0.0) > 0:
        extra.append(f"linguetta di sormonto {pat['tab']:.1f} mm (piega tratteggiata)")
    return lines + [" | ".join(extra)]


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
        self.var_tab = tk.StringVar(value="0")
        self._last_segments = []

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

    def load_project_from_data(self, data, sync_app1=True, keep_inputs=False):
        self.project_data = data
        self.sections_raw = data.get("sections", [])
        source = "dalla scheda 1" if keep_inputs else "caricato"
        self.lbl_project_info.config(text=f"Progetto attivo ({source}): {data.get('project_name', 'Progetto 2T')}",
                                     foreground="#2E7D32")
        if not keep_inputs:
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
            self.lbl_project_info.config(text=f"Progetto caricato: {data.get('project_name', '')}  \u00b7  {filepath}")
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
        ttk.Checkbutton(fb, text="Raccordo iniziale (diffusore C \u2192 pancia)", variable=self.var_bevel_start,
                        command=self.on_bevel_change).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(fb, text="Larghezza").grid(row=1, column=0, sticky="w", padx=(20, 0))
        e1 = ttk.Entry(fb, textvariable=self.var_bevel_start_w, width=7, justify="right")
        e1.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        ttk.Label(fb, text="mm", style="Unit.TLabel").grid(row=1, column=2, sticky="w")
        e1.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        ttk.Checkbutton(fb, text="Raccordo finale (pancia \u2192 controcono)", variable=self.var_bevel_end,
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
            ttk.Label(sf, text="\u00b0", style="Unit.TLabel").grid(row=0, column=5, sticky="w")

            lbl_info = ttk.Label(sf, text="", style="Info.TLabel", wraplength=270)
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
            info = f"Totale {total_len:.1f} mm \u00b7 {pcs} pezzi da {seg_len:.1f} mm \u00b7 {piece_bend:.1f}\u00b0/pezzo"
            alerts = []
            b_rad = math.radians(abs(piece_bend))
            if b_rad > 1e-4:
                d_max = max(d1, d2)
                inner = seg_len - d_max * math.tan(b_rad / 2.0)
                if inner < 3.0:
                    alerts.append(f"lato interno {inner:.1f} mm: curva troppo stretta per la lunghezza del tratto")
                r_c = seg_len / b_rad
                if r_c < d_max:
                    alerts.append(f"raggio curva {r_c:.0f} mm < \u00d8 {d_max:.0f}: rischio strozzatura")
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
        self.canvas_2d.create_text(flange_pt[0] + 20, flange_pt[1] - 50, text=f"{total_bend_deg:.1f}\u00b0",
                                   fill="#FB8C00", font=("Segoe UI", 9, "bold"))

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(16, 14, text=f"Sviluppo totale asse: {total_mm:.1f} mm  \u00b7  {len(segments)} pezzi",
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

        fc = ttk.LabelFrame(left, text=" Costruzione ", style="Section.TLabelframe", padding=(8, 4))
        fc.pack(fill=tk.X, pady=(0, 8))
        for row, (label, var, tip) in enumerate((
                ("Ritiro saldatura per giunto", self.var_weld,
                 "Accorciamento di ogni giunto saldato (tipico 0.3-1 mm a TIG su lamiera 0.8-1 mm). "
                 "Ogni pezzo viene allungato di met\u00e0 valore per lato, lungo la sua conicit\u00e0."),
                ("Linguetta di sormonto", self.var_tab,
                 "Larghezza della linguetta sul bordo di chiusura del cono (0 = nessuna, bordi di testa). "
                 "Nel DXF la piega \u00e8 sul layer PIEGA."))):
            lbl = ttk.Label(fc, text=label)
            lbl.grid(row=row, column=0, sticky="w")
            ent = ttk.Entry(fc, textvariable=var, width=6, justify="right")
            ent.grid(row=row, column=1, padx=6, pady=2)
            ttk.Label(fc, text="mm", style="Unit.TLabel").grid(row=row, column=2, sticky="w")
            ToolTip(lbl, tip)
            ToolTip(ent, tip)
            var.trace_add("write", lambda *a: self._generate_flat_patterns_from_segments(self._last_segments))

        ttk.Button(left, text="Stampa sagoma selezionata (PDF 1:1)", style="Primary.TButton",
                   command=self.export_pdf_1to1).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta sagoma selezionata (.dxf)", command=self.export_selected_dxf).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta tutte le sagome (.dxf)", style="Success.TButton",
                   command=self.export_dxf).pack(fill=tk.X, pady=3)

        self.canvas_pattern = tk.Canvas(right, bg="#ffffff", highlightthickness=1, highlightbackground="#CFD8DC")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind("<Configure>", lambda e: self._redraw_selected_pattern())

    @staticmethod
    def _mm_var(var, lo, hi):
        try:
            return min(hi, max(lo, float(var.get().replace(",", "."))))
        except ValueError:
            return 0.0

    def _generate_flat_patterns_from_segments(self, segments):
        self._last_segments = segments
        prev_sel = self.lst_pieces.curselection()
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)
        weld = self._mm_var(self.var_weld, 0.0, 5.0)
        tab = self._mm_var(self.var_tab, 0.0, 30.0)

        counts = {}
        for seg in segments:
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            r1, r2, nominal, miter = seg["r1"], seg["r2"], seg["seg_len"], seg["miter_rad"]
            taper = (r2 - r1) / nominal
            axial = nominal + weld
            r1, r2 = r1 - taper * weld / 2.0, r2 + taper * weld / 2.0
            diff_r = abs(r2 - r1)
            pat = {"name": f"{SECTION_LABELS.get(name, name)} - pezzo {counts[name]}",
                   "r1": r1, "r2": r2, "miter_rad": miter, "axial_len": axial, "axial_nominal": nominal,
                   "weld": weld, "tab": tab, "is_cylinder": diff_r < 0.01}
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

        poly, fold = cut_outline(pat, pat.get("tab", 0.0))
        min_x, max_x = min(p[0] for p in poly), max(p[0] for p in poly)
        min_y, max_y = min(p[1] for p in poly), max(p[1] for p in poly)
        range_x, range_y = max(10.0, max_x - min_x), max(10.0, max_y - min_y)
        pad_top, pad = 110, 40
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
        c.create_text(20, 14, text=pat["name"], anchor="nw", font=("Segoe UI", 11, "bold"), fill="#1565C0")
        c.create_text(20, 40, text="\n".join(pattern_notes(pat)), anchor="nw", font=("Segoe UI", 9), fill="#37474F")

    def _create_dxf_doc(self):
        doc = ezdxf.new("R2010", setup=True)
        doc.header["$MEASUREMENT"] = 1
        doc.header["$INSUNITS"] = 4
        doc.layers.add("TAGLIO", color=7)
        doc.layers.add("PIEGA", color=1, linetype="DASHED")
        doc.layers.add("TESTO", color=3)
        return doc

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x):
        poly, fold = cut_outline(pat, pat.get("tab", 0.0), num_pts=100)
        min_x = min(p[0] for p in poly)
        max_y = max(p[1] for p in poly)

        def tr(p):
            return (offset_x + p[0] - min_x, -p[1])

        msp.add_lwpolyline([tr(p) for p in poly], close=True, dxfattribs={"layer": "TAGLIO"})
        if fold:
            msp.add_line(tr(fold[0]), tr(fold[1]), dxfattribs={"layer": "PIEGA"})
        for i, line in enumerate([pat["name"]] + pattern_notes(pat)):
            msp.add_text(line, dxfattribs={"layer": "TESTO", "height": 4.0 if i == 0 else 2.5,
                                           "insert": (offset_x, -max_y - 10.0 - i * 5.0)})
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
        poly, fold = cut_outline(pat, pat.get("tab", 0.0), num_pts=200)
        min_x, max_x = min(p[0] for p in poly), max(p[0] for p in poly)
        min_y, max_y = min(p[1] for p in poly), max(p[1] for p in poly)
        need_w, need_h = (max_x - min_x + 30) * mm, (max_y - min_y + 70) * mm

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
        for i, line in enumerate(pattern_notes(pat)):
            c.drawString(15 * mm, ph - (17 + 5 * i) * mm, line.replace("\u2192", "->"))

        # barra di controllo 50 mm per verificare la stampa al 100%
        c.line(15 * mm, 10 * mm, 65 * mm, 10 * mm)
        c.line(15 * mm, 8 * mm, 15 * mm, 12 * mm)
        c.line(65 * mm, 8 * mm, 65 * mm, 12 * mm)
        c.drawString(68 * mm, 9 * mm, "50 mm - verifica scala di stampa")

        cx = pw / 2.0 - (min_x + max_x) / 2.0 * mm
        cy = (ph - 20 * mm) / 2.0 + (min_y + max_y) / 2.0 * mm
        path = c.beginPath()
        for i, (x, y) in enumerate(poly):
            px, py = cx + x * mm, cy - y * mm
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        c.drawPath(path, stroke=1, fill=0)
        if fold:
            c.setDash(4, 2)
            c.line(*(v for x, y in fold for v in (cx + x * mm, cy - y * mm)))
            c.setDash()
        c.showPage()
        c.save()

        msg = f"PDF in scala 1:1 generato:\n{filepath}"
        if oversize:
            msg += "\n\nLa sagoma \u00e8 pi\u00f9 grande di un A4: la pagina \u00e8 stata ingrandita, stampala con un plotter o in modalit\u00e0 poster."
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


if __name__ == "__main__":
    if "--calc" in sys.argv:
        print(format_report(compute_exhaust(dict(DEFAULTS))))
    else:
        root = tk.Tk()
        app = CombinedApp(root)
        root.mainloop()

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
import sys
from collections import namedtuple
from functools import lru_cache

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


# =====================================================================
#  MODELLO FISICO
# =====================================================================
# Baricentri geometrici e tempi di volo non determinano i picchi di pressione o potenza.

R_EXH = 289.0             # J/(kg K) gas combusti 2T
P_AMB = 101325.0          # Pa
AFR = 12.5                # rapporto aria/benzina medio a pieno carico (solo per la portata)
STEP_MM = 2.0
MAX_DIFF_ANGLE = 10.0     # gradi per lato (media del diffusore)
MAX_STAGE_ANGLE = 11.0    # limite progettuale empirico per lato, non soglia fisica universale
MAX_DIFF_ANGLE_HARD = MAX_STAGE_ANGLE
BAFFLE_MIN, BAFFLE_MAX = 7.0, 18.0   # gradi per lato: campo del controcono automatico
# Correzione empirica non verificata su questo motore; non e' una proprieta' fisica dei gas.
WAVE_LAG = 0.055
PULSE_AMP = 0.08          # sovrappressione relativa media dell'impulso in flangia (decresce come 1/D)
EMIT_FRAC = 0.5           # il picco dell'impulso lascia la luce a questa frazione del blowdown
PULSE_DP = 0.8            # ampiezza relativa della pulsazione di pressione allo spillo
PULSE_SAMPLES = 24
STINGER_T0_K = 723.15     # prima stima della temperatura allo spillo
CD_STINGER = 0.82         # coefficiente di efflusso dello spillo
DP_HIGH = 0.35            # bar: contropressione media oltre la quale il pistone scalda troppo
DP_LOW = 0.06             # bar: sotto, lo spillo e' troppo grande per la portata
DP_AUTO_MIN, DP_AUTO_MAX = 0.08, 0.30   # bar: campo entro cui lo spillo automatico resta proporzionale
H_IN_PULSE = 5.0          # amplificazione dello scambio interno dovuta al flusso pulsante
H_OUT_CONV = 80.0         # W/(m2 K) convezione esterna (aria a ~20 m/s su tubo da ~80 mm)
EMISSIVITY = 0.75
SIGMA_SB = 5.67e-8
JENNINGS_K = 42545.0      # L(mm) = durata scarico * K / rpm  (onda a ~510 m/s, misura al centro controcono)
# Bell, tab.4.6 "Stinger dimensions" (misure interne): (cc_max, etichetta, Ø_min, Ø_max, L_min, L_max).
# Nota sua: per uso strada basta il diametro minimo e una lunghezza non oltre 200 mm.
BELL_STINGER = [(80.0, "50-80", 17.0, 19.0, 205.0, 230.0), (112.0, "100", 19.0, 21.0, 230.0, 250.0),
                (150.0, "125", 22.0, 24.0, 265.0, 290.0), (212.0, "175", 25.0, 27.0, 270.0, 295.0),
                (300.0, "250", 26.0, 28.0, 280.0, 305.0), (1e9, "350-500", 27.0, 29.0, 285.0, 310.0)]
DATA_VERSION = 7

MODES = ["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"]
CHARACTERS = ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato / Standard", "Allungo Estremo (Volume Ridotto)"]
CRANKS = ["Bassa / Originale (~1.25:1)", "Media / Sport (~1.35:1)", "Alta / Spalle Piene (~1.50:1)"]
SILENCERS = ["Nessuno (scarico libero)", "Silenziatore Race corto", "Silenziatore Strada / Omologato"]
MATERIALS = ["Alluminio", "Ghisa"]
COOLINGS = ["Liquido (LC)", "Aria (AC)"]
PISTONS = ["Monofascia", "Bifascia"]

# Blair pp.276-277: K2 su EXD 2.25-3.25; 2.75 e' un'interpolazione, non una taratura al banco.
MODE_DATA = {
    "Strada Sportiva":      dict(rpm_off=0.00, belly_ratio=2.25, hdr_ratio=8.0, hdr_angle=1.40, baf_deg=10.0,
                                 belly_frac=0.225, st_ratio=0.632, st_len=12.6, egt=-35.0, dr=0.85),
    "Pista / Racing":       dict(rpm_off=0.02, belly_ratio=2.75, hdr_ratio=6.9, hdr_angle=1.25, baf_deg=11.0,
                                 belly_frac=0.182, st_ratio=0.611, st_len=12.0, egt=0.0, dr=0.95),
    "Pista Extreme / Drag": dict(rpm_off=0.05, belly_ratio=3.25, hdr_ratio=6.5, hdr_angle=1.10, baf_deg=12.0,
                                 belly_frac=0.173, st_ratio=0.591, st_len=12.0, egt=35.0, dr=1.00),
}
CHAR_DATA = {
    CHARACTERS[0]: dict(belly_delta=0.10, baf_deg_d=-1.0, hdr_delta=0.5, belly_frac_d=-0.014, st_d=-0.02),
    CHARACTERS[1]: dict(belly_delta=0.00, baf_deg_d=0.0, hdr_delta=0.0, belly_frac_d=0.0, st_d=0.0),
    CHARACTERS[2]: dict(belly_delta=-0.10, baf_deg_d=1.0, hdr_delta=-0.4, belly_frac_d=0.014, st_d=0.02),
}
CRANK_DATA = {"Bassa": dict(dr=0.95, egt=-12.0),
              "Media": dict(dr=1.00, egt=0.0),
              "Alta": dict(dr=1.05, egt=18.0)}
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
    ("thermo", "Termodinamica (stima)"),
    ("geom", "Geometria & taratura  (campi vuoti = calcolo automatico)"),
]

PARAM_SPECS = [
    Param("cc", "Cilindrata per cilindro (cc)", "77.0", "entry", None, "engine",
          "Cilindrata del cilindro servito da questa espansione, non totale di un pluricilindrico. "
          "L'alesaggio viene ricavato da cilindrata e corsa."),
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
          "Area effettivamente aperta al PMI, comprese le luci ausiliarie ed esclusi ponti e raggi. "
          "Larghezza x altezza vale solo per una finestra rettangolare; non e' l'area della flangia."),
    Param("target_rpm", "Regime target (RPM)", "12500", "entry", None, "engine",
          "Regime desiderato per l'accordo. I preset possono anticiparlo; non predice il picco di potenza."),
    Param("flange_d", "Diametro flangia (mm)", "28.0", "entry", None, "engine",
          "Diametro interno all'attacco cilindro-espansione. Di norma area 1.0-1.25 volte quella della luce."),
    Param("int_duct", "Lung. condotto int. (mm)", "40.0", "entry", None, "engine",
          "Distanza dal bordo alto della luce alla flangia. Il programma ci aggiunge l'altezza della luce stessa: "
          "l'onda parte dal cielo del pistone, come Bell e Jennings."),

    Param("mode", "Tipologia utilizzo", MODES[1], "combo", MODES, "use",
          "Cambia regime di accordo, \u00d8 pancia, angolo collettore e controcono, contropressione e lunghezza "
          "dello spillo."),
    Param("character", "Carattere erogazione", CHARACTERS[1], "combo", CHARACTERS, "use",
          "Tiro ai medi: pancia piu' grande e piu' corta, collettore piu' lungo, controcono piu' dolce, spillo piu' piccolo. "
          "Allungo: il contrario."),
    Param("silencer", "Silenziatore", SILENCERS[1], "combo", SILENCERS, "use",
          "Un silenziatore restrittivo richiede uno spillo piu' grande a parita' di contropressione."),
    Param("crank_comp", "Precompress. carter", CRANKS[1], "combo", CRANKS, "use",
          "Seleziona correzioni empiriche di DR ed EGT, non una legge universale della precompressione. "
          "Non moltiplica il diametro pancia; DR ed EGT misurati sostituiscono le rispettive stime."),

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
    Param("dr", "Rapp. di erogazione (DR)", "", "entry", None, "thermo",
          "OPZIONALE. Massa d'aria che attraversa il motore per ciclo / cilindrata alla densita' ambiente, "
          "al regime di picco (2T stradale 0.75-0.90, racing 0.90-1.05). Vuoto = secondo tipologia e carter. "
          "Determina la portata dei gas: spillo, scambio termico e temperatura in flangia."),
    Param("egt_meas", "EGT misurata flangia (\u00b0C)", "", "entry", None, "thermo",
          "OPZIONALE. Se hai una termocoppia in flangia inserisci il valore misurato: e' molto piu' affidabile "
          "della stima. Da qui la temperatura viene poi calcolata sezione per sezione."),
    Param("egt_meas2", "EGT misurata 2\u00b0 punto (\u00b0C)", "", "entry", None, "thermo",
          "OPZIONALE. Temperatura misurata con una seconda sonda piu' a valle (es. inizio spillo). "
          "Serve a tarare il raffreddamento lungo il tubo sul tuo scarico reale."),
    Param("egt_meas2_pos", "Posiz. 2\u00aa sonda (mm da flangia)", "", "entry", None, "thermo",
          "Distanza della seconda sonda dalla flangia, misurata lungo l'asse. Vuoto = inizio dello spillo."),

    Param("hdr_angle", "Angolo collettore (\u00b0/lato)", "", "entry", None, "geom",
          "Conicita' del collettore per lato (tipico 1.1-1.5\u00b0). Vuoto = automatico secondo la tipologia. "
          "0 = cilindrico."),
    Param("hdr_len", "Lung. collettore (mm)", "", "entry", None, "geom",
          "Dal cielo del pistone al termine del collettore. Vuoto = proporzione empirica 6,5-8,5 x EXD, "
          "adattata dal criterio Bell (che usa il diametro del condotto). Il diffusore si adatta all'accordo; "
          "il baricentro della depressione NON viene imposto al PMI. Una quota manuale incompatibile viene rifiutata."),
    Param("baffle_angle", "Angolo controcono (\u00b0/lato)", "", "entry", None, "geom",
          "Semiangolo per lato. Vuoto = 10/11/12 gradi secondo utilizzo, modificato dal carattere. "
          "La lunghezza deriva dai diametri. Manuale: 5-25 gradi, senza limitazione silenziosa."),
    Param("belly_d", "\u00d8 pancia (mm)", "", "entry", None, "geom",
          "Diametro interno. Vuoto = EXD (diametro equivalente area luce) x K2: 2,25 Strada, "
          "2,75 Pista, 3,25 Extreme, piu' correzione carattere. Campo empirico Blair; il valore "
          "intermedio e' interpolato, non validato. Nessun limite d'ingombro dedotto dall'alesaggio."),
    Param("belly_factor", "Pancia: fattore (\u00d7)", "1.0", "entry", None, "geom",
          "Moltiplica il diametro automatico: 1,10 = +10% diametro e +21% area. "
          "Ignorato se imposti il diametro. L'ingombro reale va misurato sul telaio."),
    Param("belly_len", "Lung. pancia (mm)", "", "entry", None, "geom",
          "Lunghezza del tratto cilindrico della pancia. Vuoto = 18% della lunghezza d'onda su 'Pista' (22,5% "
          "'Strada', come l'esempio quotato di Bell; 17% 'Drag'; -1,4% tiro ai medi, +1,4% allungo): circa 1,3 "
          "\u00d7 \u00d8 su un 77 cc, 0,9 "
          "\u00d7 \u00d8 su un 125. Il diffusore riempie lo spazio tra collettore e pancia: il suo angolo e' un "
          "RISULTATO. Pancia piu' lunga = diffusore piu' corto e piu' ripido."),
    Param("pipe_dp", "Contropressione media (bar)", "", "entry", None, "geom",
          "Pressione media nell'espansione sopra quella atmosferica. Vuoto = spillo in proporzione e "
          "contropressione calcolata. Se la imposti, lo spillo viene dimensionato come orifizio per ottenerla. "
          "Ignorata se imposti il diametro dello spillo."),
    Param("stinger_d", "\u00d8 spillo (mm)", "", "entry", None, "geom",
          "Diametro interno. Vuoto = proporzione della flangia interna reale (0,611 Pista), "
          "allargato se la contropressione stimata supera il limite empirico. "
          "Non viene ristretto per inseguire una pressione minima. Confermare sempre al banco ed EGT."),
    Param("stinger_len", "Lung. spillo (mm)", "", "entry", None, "geom",
          "Lunghezza dello spillo. Vuoto = multiplo del diametro secondo la tipologia."),
    Param("calib", "Taratura lunghezza (%)", "0", "entry", None, "geom",
          "Correzione empirica dei tempi d'onda. Se al banco l'espansione lavora troppo in alto: +%, "
          "troppo in basso: -%."),
    Param("pulse_amp", "Ampiezza impulso onda (\u0394p/p)", f"{PULSE_AMP:g}", "entry", None, "geom",
          "Sovrapressione relativa ipotizzata in flangia: 0,08 equivale all'8% della pressione locale. "
          "Influenza la correzione di velocita' delle onde; non si ricava da cilindrata e fasature. "
          "Parametro empirico da confrontare con pressioni misurate."),
]
SPEC_BY_KEY = {p.key: p for p in PARAM_SPECS}
DEFAULTS = {p.key: p.default for p in PARAM_SPECS}


# =====================================================================
#  FUNZIONI DI SUPPORTO
# =====================================================================
class InputError(ValueError):
    """Errore nei dati di ingresso (messaggio gia' leggibile dall'utente)."""


def bell_stinger(cc):
    for row in BELL_STINGER:
        if cc <= row[0]:
            return row
    return BELL_STINGER[-1]


def piston_x(theta_deg, stroke, rod):
    """Distanza (mm) del cielo del pistone dal PMS a theta gradi dopo il PMS."""
    r = stroke / 2.0
    th = math.radians(theta_deg)
    s = r * math.sin(th)
    return r * (1.0 - math.cos(th)) + rod - math.sqrt(max(rod * rod - s * s, 0.0))


def exhaust_cp(t_k):
    """cp dei gas combusti di miscela ricca (CO2, H2O, CO, N2): piu' alto dell'aria."""
    return 1050.0 + 0.24 * (t_k - 300.0)


def exhaust_gamma(t_k):
    cp = exhaust_cp(t_k)
    return min(1.40, max(1.27, cp / (cp - R_EXH)))


def sound_speed(t_k):
    return math.sqrt(exhaust_gamma(t_k) * R_EXH * t_k)


def gas_props(t_k):
    """Viscosita' (Sutherland), conducibilita' e cp dei gas combusti."""
    mu = 1.716e-5 * (t_k / 273.15) ** 1.5 * (273.15 + 110.4) / (t_k + 110.4)
    k = 0.0241 * (t_k / 273.15) ** 0.81
    return mu, k, exhaust_cp(t_k)


def _h_out(t_w, t_amb):
    return H_OUT_CONV + EMISSIVITY * SIGMA_SB * (t_w * t_w + t_amb * t_amb) * (t_w + t_amb)


def cooling_rate(d_mm, t_k, env, pk=1.0):
    """Coefficiente k (1/mm) di dT/dx = -k (T - T_amb): resistenze in serie gas-parete-aria.
    pk = perimetro reale / perimetro del cerchio equivalente (condotto rettangolare)."""
    mdot, t_amb = env["mdot"], env["t_amb"]
    d = d_mm * 1e-3
    mu, kg, cp = gas_props(t_k)
    re = 4.0 * mdot / (math.pi * d * mu)
    pr = mu * cp / kg
    h_in = H_IN_PULSE * 0.023 * re ** 0.8 * pr ** 0.3 * kg / d
    t_w = t_amb + (t_k - t_amb) * h_in / (h_in + H_OUT_CONV)
    for _ in range(4):
        h_out = _h_out(t_w, t_amb)
        t_w = (h_in * t_k + h_out * t_amb) / (h_in + h_out)
    u = 1.0 / (1.0 / h_in + 1.0 / _h_out(t_w, t_amb))
    return env["heat_mult"] * u * pk * math.pi * d / (mdot * cp) * 1e-3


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
    if not math.isfinite(val):
        raise InputError(f"\u00ab{label}\u00bb deve essere un numero finito")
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


ANGLE_KEYS = ("hdr_angle", "baffle_angle")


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
    """Angoli dei 4 coni (piccoli vicino al collettore, aperti verso la pancia) con media esatta th_avg.
    Se l'ultimo cono supererebbe MAX_STAGE_ANGLE la progressione viene appiattita."""
    target = _tan_side(th_avg)

    def stages(w):
        mults = [1.0 + w * (m - 1.0) for m in STAGE_MULT]

        def f(s):
            return sum(fr * _tan_side(s * m * th_avg) for fr, m in zip(STAGE_FRAC, mults)) - target

        s = _bisect(f, 0.2, 2.0, iters=60)
        return tuple(s * m * th_avg for m in mults)

    angles = stages(1.0)
    if max(angles) <= MAX_STAGE_ANGLE:
        return angles
    w = _bisect(lambda w_: max(stages(w_)) - MAX_STAGE_ANGLE, 0.0, 1.0, iters=30)
    return stages(w)


def march_cone(t_k, t_s, d1, d2, length, env, samples=None, x0=0.0, pk1=1.0, pk2=1.0):
    """Avanza nel tronco di cono: ritorna (T uscita, tempo andata+ritorno accumulato).
    env['ret'] = +1 se l'onda torna come compressione (controcono), -1 come depressione (diffusore)."""
    if length <= 0:
        return t_k, t_s
    mdot, t_amb, p_pipe = env["mdot"], env["t_amb"], env["p_pipe"]
    u_mult, amp, ret = env.get("u_mult", 1.0), env.get("amp", 0.0), env.get("ret", 1.0)
    diagnostics = env.get("wave_diagnostics")
    n = max(1, int(math.ceil(length / STEP_MM)))
    ds = length / n
    for i in range(n):
        frac = (i + 0.5) / n
        d = d1 + (d2 - d1) * frac
        gam = exhaust_gamma(t_k)
        a = math.sqrt(gam * R_EXH * t_k) * (1.0 - WAVE_LAG)
        area = math.pi * (d * 1e-3) ** 2 / 4.0
        requested_u = u_mult * mdot * R_EXH * t_k / (p_pipe * area)
        u = min(0.5 * a, requested_u)
        if diagnostics is not None:
            diagnostics["requested_u_a_max"] = max(diagnostics.get("requested_u_a_max", 0.0), requested_u / a)
        fa = (gam + 1.0) / (2.0 * gam) * amp / d
        v_out = a * (1.0 + fa) + u
        v_return = a * (1.0 + ret * fa) - u
        if v_out <= 0.0:
            raise InputError("Velocita' d'onda di andata non positiva: portata, diametro e ampiezza "
                             "dell'impulso fuori dal dominio del modello. Verifica i dati; non usare queste quote.")
        if v_return <= 0.0:
            raise InputError("Velocita' d'onda di ritorno non positiva: portata, diametro e ampiezza "
                             "dell'impulso fuori dal dominio del modello. Verifica i dati; non usare queste quote.")
        t_s += ds * 1e-3 * (1.0 / v_out + 1.0 / v_return)
        k = cooling_rate(d, t_k, env, pk1 + (pk2 - pk1) * frac) if env["heat_mult"] > 0 else 0.0
        t_k = t_amb + (t_k - t_amb) * math.exp(-k * ds)
        if samples is not None:
            samples.append((x0 + (i + 1) * ds, d1 + (d2 - d1) * (i + 1) / n, t_k))
    return t_k, t_s


def _cone_at(c, p):
    """Diametro e fattore di perimetro alla distanza p dall'inizio del cono."""
    f = p / c["len"] if c["len"] > 0 else 0.0
    pk = c.get("pk", 1.0)
    return c["d1"] + (c["d2"] - c["d1"]) * f, pk + (1.0 - pk) * f


def march_path(cones, t0_k, env, stop=None):
    t_k, t_s, x = t0_k, 0.0, 0.0
    for c in cones:
        length = c["len"]
        pk = c.get("pk", 1.0)
        if stop is not None and x + length >= stop:
            part = max(0.0, stop - x)
            d_end, pk_end = _cone_at(c, part)
            return march_cone(t_k, t_s, c["d1"], d_end, part, env, pk1=pk, pk2=pk_end)
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], length, env, pk1=pk)
        x += length
    return t_k, t_s


def march_times(cones, t0_k, env, positions):
    """Tempi di andata/ritorno (s) fino ai punti richiesti (in ordine crescente), in una sola passata."""
    out, i = [], 0
    t_k, t_s, x = t0_k, 0.0, 0.0
    for c in cones:
        length = c["len"]
        done = 0.0
        while i < len(positions) and positions[i] <= x + length:
            p = max(done, positions[i] - x)
            (da, pa), (db, pb) = _cone_at(c, done), _cone_at(c, p)
            t_k, t_s = march_cone(t_k, t_s, da, db, p - done, env, pk1=pa, pk2=pb)
            done = p
            out.append(t_s)
            i += 1
        (da, pa), (db, pb) = _cone_at(c, done), _cone_at(c, length)
        t_k, t_s = march_cone(t_k, t_s, da, db, length - done, env, pk1=pa, pk2=pb)
        x += length
    out += [t_s] * (len(positions) - i)
    return out


def position_for_time(cones, t0_k, env, t_target, tail_d):
    """Posizione (mm dal cielo del pistone) alla quale il tempo di andata/ritorno vale t_target.
    Oltre la fine del tubo si prosegue con un cilindro di diametro tail_d."""
    ext = list(cones) + [{"name": "Ext", "d1": tail_d, "d2": tail_d, "len": 4000.0}]
    hi = sum(c["len"] for c in ext)
    if march_path(ext, t0_k, env, hi)[1] < t_target:
        return None
    return _bisect(lambda p: march_path(ext, t0_k, env, p)[1] - t_target, 0.0, hi, iters=24)


def diffuser_mean_angle(d_start, d_end, l_diff):
    if l_diff <= 0:
        return 90.0
    return math.degrees(math.atan((d_end - d_start) / (2.0 * l_diff)))


def build_pipe(g, l_header, l_belly, l_diff, stinger_d):
    d_hend = g["flange_d"] + 2.0 * l_header * _tan_side(g["hdr_angle"])
    l_diff = max(0.0, l_diff)
    th = min(40.0, diffuser_mean_angle(d_hend, g["belly_d"], l_diff))

    leg_piston = g["leg_piston"]                            # dalla faccia del pistone alla flangia: Bell e
    # Jennings misurano la lunghezza accordata da qui, non dal bordo alto della luce
    cones = [
        {"name": "Duct", "d1": g["d_port"], "d2": g["flange_d"], "len": leg_piston, "pk": g["pk_duct"]},
        {"name": "Header", "d1": g["flange_d"], "d2": d_hend, "len": l_header},
    ]
    d = d_hend
    for name, frac, ang in zip(STAGE_NAMES, STAGE_FRAC, diffuser_stage_angles(round(th, 4))):
        seg = frac * l_diff
        d2 = d + 2.0 * seg * _tan_side(ang)
        cones.append({"name": name, "d1": d, "d2": d2, "len": seg})
        d = d2
    cones[-1]["d2"] = g["belly_d"]

    rise = g["belly_d"] - stinger_d
    l_baffle = rise / (2.0 * _tan_side(g["baffle_angle"]))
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
    # solo il diffusore: suction_frac e' tarato sul suo baricentro, la conicita' del collettore e' debole e
    # distribuita e, se contata, trascina il baricentro verso la luce allungando il collettore senza limite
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


def orifice_flux_pulsed(dp_mean, t0):
    """Portata media per unita' di area con contropressione pulsante dp_mean*(1 + PULSE_DP*sin):
    la portata cresce come ~sqrt(dp), quindi la media e' minore della portata alla dp media."""
    tot = 0.0
    for k in range(PULSE_SAMPLES):
        dp = dp_mean * (1.0 + PULSE_DP * math.sin(2.0 * math.pi * (k + 0.5) / PULSE_SAMPLES))
        tot += orifice_flux(P_AMB + max(dp, 0.0), t0)
    return tot / PULSE_SAMPLES


def orifice_dp(mdot, t0, area_m2):
    """Contropressione media (Pa) necessaria a far passare mdot nell'orifizio di area data."""
    if orifice_flux_pulsed(5.0e5, t0) * area_m2 < mdot:
        raise InputError("Spillo insufficiente: la portata richiederebbe oltre 5 bar, fuori dal modello. "
                         "Aumenta il diametro; non usare queste quote sul motore.")
    return _bisect(lambda dp: orifice_flux_pulsed(dp, t0) * area_m2 - mdot, 0.0, 5.0e5, iters=40)


def stinger_effective_area(d_mm, length_mm, mdot, t_k, sil_k=1.0):
    d_m = d_mm * 1e-3
    mu = gas_props(t_k)[0]
    re = 4.0 * mdot / (math.pi * d_m * mu)
    friction = 64.0 / re if re < 2300.0 else (-1.8 * math.log10(6.9 / re)) ** -2
    # K_orifizio = 1/Cd²; la perdita Darcy fL/D si somma in serie, a bassa comprimibilita'.
    resistance = sil_k ** 2 + CD_STINGER ** 2 * friction * length_mm / d_mm
    return math.pi * d_m ** 2 / (4.0 * math.sqrt(resistance))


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


def _root(func, lo, hi, f_lo=None, f_hi=None, tol=0.02, iters=60):
    """Radice di func crescente in [lo, hi] (regula falsi, variante Illinois): pochi passi su funzioni lisce."""
    f_lo = func(lo) if f_lo is None else f_lo
    f_hi = func(hi) if f_hi is None else f_hi
    side = 0
    for _ in range(iters):
        x = hi - f_hi * (hi - lo) / (f_hi - f_lo) if f_hi != f_lo else 0.5 * (lo + hi)
        if not lo < x < hi:
            x = 0.5 * (lo + hi)
        fx = func(x)
        if fx < 0:
            lo, f_lo = x, fx
            if side == -1:
                f_hi *= 0.5
            side = -1
        else:
            hi, f_hi = x, fx
            if side == 1:
                f_lo *= 0.5
            side = 1
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def _solve_monotonic(func, start_hi=200.0, limit=6000.0, guess=None):
    """Radice di func crescente su [0, inf). None se func(0) >= 0. Con guess prova prima un intervallo stretto."""
    if guess is not None and 30.0 < guess < limit:
        lo, hi = guess - 15.0, min(guess + 15.0, limit)
        f_lo = func(lo)
        if f_lo < 0:
            f_hi = func(hi)
            if f_hi >= 0:
                return _root(func, lo, hi, f_lo, f_hi, tol=0.05)
    f0 = func(0.0)
    if f0 >= 0:
        return None
    lo, hi = 0.0, min(start_hi, limit)
    f_hi = func(hi)
    while f_hi < 0:
        if hi >= limit:
            return None
        lo, f0 = hi, f_hi
        hi = min(2.0 * hi, limit)
        f_hi = func(hi)
    return _root(func, lo, hi, f0, f_hi, tol=0.05)


# =====================================================================
#  MOTORE DI CALCOLO
# =====================================================================
def _plug_index(ec, start, mid, end):
    """Indice triangolare geometrico: 1 al baricentro, 0 fuori dall'intervallo di ritorno."""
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
    for spec in PARAM_SPECS:
        if spec.kind == "combo":
            value = params.get(spec.key, spec.default)
            if not isinstance(value, str) or value not in spec.choices:
                raise InputError(f"{spec.label}: scegli uno dei valori previsti.")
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
    dr_ovr = _num(params, "dr", 0.4, 1.4, optional=True)
    egt_meas = _num(params, "egt_meas", 200, 1100, optional=True)
    egt_meas2 = _num(params, "egt_meas2", 80, 1000, optional=True)
    egt_meas2_pos = _num(params, "egt_meas2_pos", 10, 3000, optional=True)
    hdr_ovr = _num(params, "hdr_angle", 0, 4, optional=True)
    hdr_len_ovr = _num(params, "hdr_len", 15, 900, optional=True)
    baf_ovr = _num(params, "baffle_angle", 5, 25, optional=True)
    belly_ovr = _num(params, "belly_d", 20, 400, optional=True)
    belly_k = _num(params, "belly_factor", 0.6, 1.8)
    lb_ovr = _num(params, "belly_len", 10, 1000, optional=True)
    pulse_amp = _num(params, "pulse_amp", 0.01, 0.30)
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
    # termini relativi al motore di riferimento (16.3 m/s, alesaggio 50 mm, DR 0.95): piu' giri = meno tempo
    # per cedere calore nel cilindro, alesaggio grande = meno superficie per unita' di volume
    dr_auto = md["dr"] * ck["dr"]
    dr = dr_ovr if dr_ovr is not None else dr_auto
    egt_auto = (548.0 + 3.2 * blowdown + md["egt"] + ck["egt"] - 12.0 * (cr_eff - 7.5)
                + 9.0 * (piston_speed - 16.3) + 0.8 * (bore - 50.0) + 60.0 * (dr - 0.95))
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
    mdot = rho_amb * (cc * 1e-6) * (target_rpm / 60.0) * dr * (1.0 + 1.0 / AFR)
    d_port = math.sqrt(4.0 * ex_area / math.pi)
    env = {"mdot": mdot, "t_amb": t_amb, "heat_mult": 1.0, "p_pipe": P_AMB + 1.0e4,
           "u_mult": 360.0 / ex_dur, "amp": pulse_amp * flange_d, "ret": 1.0}

    rpm_eff = target_rpm * (1.0 + md["rpm_off"])
    t_scale = (1.0 + calib / 100.0) / (6.0 * rpm_eff)
    t_ex = ex_dur * t_scale
    emit = EMIT_FRAC * blowdown
    t_plug = (ex_dur - emit) * t_scale

    t_flange_k = egt + 273.15
    pk_port = 2.0 * (h_port + w_port) / (math.pi * d_port)

    def port_temp():
        def residual(rise):
            return march_cone(t_flange_k + rise, 0.0, d_port, flange_d,
                              h_port + int_duct, env, pk1=pk_port)[0] - t_flange_k

        rise = _solve_monotonic(residual, start_hi=100.0)
        if rise is None:
            raise InputError("Temperatura alla luce fuori dal campo numerico: controlla EGT e posizione delle sonde.")
        return t_flange_k + rise

    # ---------------- parametri geometrici ----------------
    # scala delle lunghezze: lunghezza d'onda (forma di Jennings), corretta dalla taratura
    l_jennings = ex_dur * JENNINGS_K / rpm_eff
    l_scale = l_jennings * (1.0 + calib / 100.0)
    hdr_angle = hdr_ovr if hdr_ovr is not None else md["hdr_angle"]
    baf_deg = min(max(md["baf_deg"] + ch["baf_deg_d"], BAFFLE_MIN), BAFFLE_MAX)
    belly_auto = belly_k * d_port * (md["belly_ratio"] + ch["belly_delta"])
    belly_d = belly_ovr if belly_ovr is not None else belly_auto
    g = {
        "d_port": d_port, "flange_d": flange_d, "int_duct": int_duct, "belly_d": belly_d,
        "leg_piston": h_port + int_duct,
        "hdr_angle": hdr_angle, "baffle_angle": baf_ovr if baf_ovr is not None else baf_deg,
        "pk_duct": pk_port,
        "stinger_len": st_len_ovr, "st_len_mult": md["st_len"],
    }
    lh_min = 1.5 * flange_d
    lb_min = max(40.0, 0.5 * belly_d)
    lb_auto = max(lb_min, (md["belly_frac"] + ch["belly_frac_d"]) * l_scale)
    lb_target = lb_ovr if lb_ovr is not None else lb_auto
    if lb_target < lb_min:
        raise InputError(f"Pancia troppo corta: con \u00d8{belly_d:.0f} mm deve essere lunga almeno {lb_min:.0f} mm.")
    a_flange_area = math.pi * flange_d ** 2 / 4.0
    st_ratio = md["st_ratio"] + ch["st_d"]
    st_base = flange_d
    st_min, st_max = 0.25 * a_flange_area, 0.55 * a_flange_area

    def effective_area(st_d, t_k):
        length = st_len_ovr if st_len_ovr is not None else st_d * md["st_len"]
        return stinger_effective_area(st_d, length, mdot, t_k, sil_k)

    def stinger_orifice(dp_bar_target, t_k):
        flux = orifice_flux_pulsed(dp_bar_target * 1e5, t_k)
        lo, hi = (math.sqrt(4.0 * area / math.pi) for area in (st_min, st_max))
        if flux * effective_area(lo, t_k) >= mdot:
            return lo, "area"
        if flux * effective_area(hi, t_k) <= mdot:
            return hi, "area"
        diameter = _bisect(lambda d: flux * effective_area(d, t_k) - mdot, lo, hi)
        return diameter, False

    def stinger_for(t_k):
        """Proporzione con la flangia, allargata per pressione alta; oppure pressione imposta."""
        if dp_ovr is not None:
            return stinger_orifice(dp_ovr, t_k)
        d_ratio = st_ratio * st_base
        dp_ratio = dp_of(d_ratio, t_k) / 1e5
        if dp_ratio > DP_AUTO_MAX:
            return stinger_orifice(DP_AUTO_MAX, t_k)[0], "dp_hi"
        return d_ratio, False

    def dp_of(st_d, t_k):
        return orifice_dp(mdot, t_k, effective_area(st_d, t_k))

    st_auto = st_d_ovr is None
    st_clamped = False
    if st_auto:
        stinger_d, st_clamped = stinger_for(STINGER_T0_K)
    else:
        stinger_d = st_d_ovr
    env["p_pipe"] = P_AMB + dp_of(stinger_d, STINGER_T0_K)
    if stinger_d >= 0.6 * belly_d:
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")

    def hdr_end_d(lh):
        return flange_d + 2.0 * lh * _tan_side(hdr_angle)

    hint = {}

    def solve(lb, st_d, t_port_k, lh_fix):
        if hdr_end_d(lh_fix) >= belly_d:
            return lh_fix, None, False

        def f_plug(ld):
            cones = build_pipe(g, lh_fix, lb, ld, st_d)
            return march_path(cones, t_port_k, dict(env, ret=1.0), baffle_refl_pos(cones))[1] - t_plug

        ld = _solve_monotonic(f_plug, guess=hint.get("ld"))
        if ld is not None:
            hint["ld"] = ld
        return lh_fix, ld, False

    tan_max = _tan_side(MAX_DIFF_ANGLE)

    def margin(lh, ld, tan_lim=tan_max):
        """mm di diffusore oltre il minimo per stare entro l'angolo limite (negativo = troppo ripido)."""
        need = (belly_d - hdr_end_d(lh)) / (2.0 * tan_lim)
        return -math.inf if ld is None else ld - need

    def fit(st_d, t_port_k, lh_fix):
        """Mantiene il collettore e l'accordo; accorcia solo la pancia automatica entro il minimo."""
        def shrink_belly(lb, floor, lh_fix=None, tan_lim=tan_max):
            def m_of(lb_):
                lh_, ld_, cl_ = solve(lb_, st_d, t_port_k, lh_fix)
                return margin(lh_, ld_, tan_lim), (lh_, ld_, lb_, cl_)

            m0, r0 = m_of(lb)
            if m0 >= 0.0:
                return r0
            if lb <= floor + 0.5:
                return None
            # la pancia piu' lunga possibile con il diffusore al limite (secante protetta, parte dall'ultimo valore)
            lo, m_lo, r_lo = floor, None, None
            hi, m_hi = lb, m0
            x = hint.get("lb")
            if x is None or not floor < x < lb:
                x = floor
            for _ in range(12):
                m, r = m_of(x)
                if 0.0 <= m <= 1.0:
                    hint["lb"] = x
                    return r
                if m > 1.0:
                    lo, m_lo, r_lo = x, m, r
                else:
                    hi, m_hi = x, m
                if m_lo is None:
                    if x == floor:
                        return None
                    x = floor
                    continue
                if hi - lo < 0.3:
                    break
                x = (lo + m_lo * (hi - lo) / (m_lo - m_hi)
                     if math.isfinite(m_hi) else 0.5 * (lo + hi))
                x = min(max(x, lo + 0.03 * (hi - lo)), hi - 0.03 * (hi - lo))
            hint["lb"] = r_lo[2]
            return r_lo

        floor = lb_min if lb_ovr is None else lb_target
        res = shrink_belly(lb_target, floor, lh_fix)
        if res is None:
            res = shrink_belly(lb_target, floor, lh_fix, _tan_side(MAX_DIFF_ANGLE_HARD))
        return None if res is None else res + (None,)

    # Bell usa il diametro del condotto; EXD e' qui un adattamento empirico, non lo stesso metodo.
    hdr_total_auto = max(6.5, md["hdr_ratio"] + ch["hdr_delta"]) * d_port
    hdr_total = hdr_len_ovr if hdr_len_ovr is not None else hdr_total_auto
    hdr_fixed = hdr_total - g["leg_piston"]
    if hdr_len_ovr is not None and hdr_fixed < lh_min:
        raise InputError(f"Collettore impostato troppo corto: minimo {g['leg_piston'] + lh_min:.1f} mm dal pistone.")
    if hdr_len_ovr is None:
        hdr_fixed = max(lh_min, hdr_fixed)
    if hdr_end_d(hdr_fixed) >= belly_d:
        raise InputError("Il collettore raggiunge il diametro della pancia: riduci lunghezza o angolo collettore.")
    state = {"stinger_d": stinger_d, "st_clamped": st_clamped,
             "hdr_fixed": hdr_fixed, "hdr_asked": hdr_total}

    def hdr_max_feasible(st_d, t_port_k, hi):
        """Piu' lungo collettore (dalla flangia) che ancora ci sta: cerca per bisezione perche' il limite lo
        mette la lunghezza accordata, non la geometria, e dal solo numero non si legge."""
        a = lh_min
        if fit(st_d, t_port_k, a) is None:
            return None
        b = hi
        for _ in range(12):
            m = 0.5 * (a + b)
            if b - m < 0.4:
                break
            if fit(st_d, t_port_k, m) is None:
                b = m
            else:
                a = m
        return a

    def design():
        st_d = state["stinger_d"]
        t_port_k = port_temp()
        for _ in range(8):
            res = fit(st_d, t_port_k, state["hdr_fixed"])
            if res is None:
                mx = hdr_max_feasible(st_d, t_port_k, state["hdr_fixed"])
                hdr_floor = max(lh_min, 6.5 * d_port - g["leg_piston"])
                if hdr_len_ovr is None and mx is not None and mx >= hdr_floor:
                    state["hdr_fixed"] = mx
                    res = fit(st_d, t_port_k, mx)
                if res is None:
                    raise InputError(
                        f"Collettore di {state['hdr_asked']:g} mm dal pistone incompatibile con l'accordo "
                        f"e il limite diffusore di {MAX_STAGE_ANGLE:g} gradi per lato"
                        + (f"; massimo compatibile ~{g['leg_piston'] + mx:.0f} mm dal pistone "
                           f"({mx:.0f} dalla flangia)" if mx is not None else
                           "; anche il minimo costruttivo e' incompatibile")
                        + ". Riduci la lunghezza del collettore o della pancia; "
                          "se sono automatici, verifica regime e diametri.")
            lh, ld, lb, hdr_clamped, lh_suc = res
            cones = build_pipe(g, lh, lb, ld, st_d)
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
        state.update(l_diff=ld, stinger_d=st_d, lh_suc=lh_suc)
        return t_port_k, lh, lb, abs(lh - hdr_fixed) > 0.5

    t_port_k, lh, lb, header_clamped = design()

    # ---------------- taratura del raffreddamento con la seconda sonda ----------------
    heat_calibrated = egt_meas2 is not None
    heat_converged = True
    pos2 = None
    if heat_calibrated:
        target_k = egt_meas2 + 273.15
        heat_converged = False
        for _ in range(8):
            cones = build_pipe(g, lh, lb, state["l_diff"], state["stinger_d"])
            pos2 = g["leg_piston"] + egt_meas2_pos if egt_meas2_pos is not None else _pos_after(cones, "Baffle")
            if pos2 > _pos_after(cones, "Stinger"):
                raise InputError("La seconda sonda risulta oltre la fine dello scarico: controlla la posizione.")
            old_m = env["heat_mult"]

            def f_heat(log_m):
                env["heat_mult"] = math.exp(log_m)
                return target_k - march_path(cones[1:], t_flange_k, env, pos2 - g["leg_piston"])[0]

            lo, hi = math.log(0.05), math.log(20.0)
            if f_heat(lo) >= 0 or f_heat(hi) <= 0:
                raise InputError("La temperatura della seconda sonda non e' compatibile con l'EGT in flangia e la "
                                 "posizione indicata: controlla i valori misurati.")
            env["heat_mult"] = math.exp(_bisect(f_heat, lo, hi, iters=30))
            t_port_k, lh, lb, header_clamped = design()
            if abs(env["heat_mult"] / old_m - 1.0) < 0.005:
                heat_converged = True
                break

    l_diff_fit, stinger_d, st_clamped = state["l_diff"], state["stinger_d"], state["st_clamped"]
    if stinger_d >= 0.6 * belly_d:
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")
    cones = build_pipe(g, lh, lb, l_diff_fit, stinger_d)

    # ---------------- passata finale: profilo termico per sezione ----------------
    # Accumula solo profilo e tempi della geometria finale al target, non prove del solver o banda RPM.
    wave_diagnostics = {"requested_u_a_max": 0.0}
    env_final = dict(env, wave_diagnostics=wave_diagnostics)
    samples = [(0.0, cones[0]["d1"], t_port_k)]
    t_k, t_s, x = t_port_k, 0.0, 0.0
    sections = []
    for c in cones:
        t_in = t_k
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], c["len"], env_final, samples, x, pk1=c.get("pk", 1.0))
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
    baf_angle = sec["Baffle"]["angle"]

    # ---------------- diagramma di fase (al regime target) ----------------
    # angolo d'arrivo = ritardo di emissione + tempo di volo; i tempi del modello sono corretti dalla taratura
    corr = 1.0 / (1.0 + calib / 100.0)
    x_ds = _pos_after(cones, "Header")
    x_dref = diffuser_refl_pos(cones)
    x_be = _pos_after(cones, "Diffuser C")
    x_bend = _pos_after(cones, "Belly")
    x_mid = baffle_mid_pos(cones)
    x_refl = baffle_refl_pos(cones)
    x_end = _pos_after(cones, "Baffle")
    x_bell = x_bend + belly_d / (4.0 * _tan_side(g['baffle_angle']))
    env_s, env_p = dict(env_final, ret=-1.0), dict(env_final, ret=1.0)
    ts = march_times(cones, t_port_k, env_s, [x_ds, x_dref, x_be])
    tp = march_times(cones, t_port_k, env_p, [x_bend, x_mid, x_refl, x_end])

    def arr(t_fly, rpm):
        return emit + t_fly * corr * 6.0 * rpm

    def rpm_at(t_fly, angle):
        return (angle - emit) / (6.0 * t_fly * corr)

    sa = [arr(v, target_rpm) for v in ts]
    pa = [arr(v, target_rpm) for v in tp]
    timing = {
        "eo": 0.0, "to": blowdown, "bdc": ex_dur / 2.0, "tc": ex_dur - blowdown, "ec": ex_dur, "emit": emit,
        "rpm": target_rpm, "rpm_tuned": rpm_at(tp[2], ex_dur),
        "suction_start": sa[0], "suction_mid": sa[1], "suction_end": sa[2],
        "plug_start": pa[0], "plug_geo_mid": pa[1], "plug_mid": pa[2], "plug_end": pa[3],
    }

    @lru_cache(maxsize=128)
    def phase_at(n):
        f = n / target_rpm
        envf = dict(env, mdot=mdot * f)
        sn = [arr(v, n) for v in march_times(cones, t_port_k, dict(envf, ret=-1.0), [x_ds, x_be])]
        pn = [arr(v, n) for v in march_times(cones, t_port_k, dict(envf, ret=1.0), [x_bend, x_refl, x_end])]
        return {"rpm": n, "factor": f, "suction_start": sn[0], "suction_end": sn[1],
                "plug_start": pn[0], "plug_mid": pn[1], "plug_end": pn[2],
                "index": _plug_index(ex_dur, pn[0], pn[1], pn[2]),
                "suction_ok": sn[0] <= ex_dur / 2.0 <= sn[1]}

    def phase_root(value, angle):
        def residual(n):
            return value(phase_at(n)) - angle
        lo, hi = target_rpm * 0.1, target_rpm * 3.0
        if residual(lo) >= 0 or residual(hi) <= 0:
            raise InputError("Accordo fuori dal campo del modello: controlla regime e geometria.")
        return _bisect(residual, lo, hi, iters=25)

    band = {
        "rpm_peak": phase_root(lambda r: r['plug_mid'], ex_dur),
        "rpm_lo": phase_root(lambda r: .5 * (r['plug_mid'] + r['plug_end']), ex_dur),
        "rpm_hi": phase_root(lambda r: .5 * (r['plug_start'] + r['plug_mid']), ex_dur),
        "rpm_suction_lo": phase_root(lambda r: r['suction_end'], ex_dur / 2),
    }
    f_lo = min(BAND_FACTORS[0], math.floor(min(band["rpm_lo"], band["rpm_suction_lo"]) / target_rpm * 20.0 - 0.5) / 20.0)
    f_hi = max(BAND_FACTORS[-1], math.ceil(band["rpm_hi"] / target_rpm * 20.0 + 0.5) / 20.0)
    band["rows"] = [phase_at(target_rpm * (max(0.1, f_lo) + k * .05))
                    for k in range(int(round((f_hi - max(0.1, f_lo)) * 20)) + 1)]

    # ---------------- grandezze derivate ----------------
    tuned_len = x_refl
    l_build = tuned_len - int_duct - h_port                  # quello che tagli in officina, dalla flangia in poi
    if l_build < 150.0:
        raise InputError(f"Lunghezza costruttiva troppo corta ({l_build:.0f} mm): controlla regime, fasatura e condotto interno.")
    stage_angles = [sec[n]["angle"] for n in STAGE_NAMES]
    l_diff = sum(sec[n]["len"] for n in STAGE_NAMES)
    d_hend = sec["Header"]["d2"]
    diff_mean = section_angle(d_hend, belly_d, l_diff)
    area_ratio = (belly_d / flange_d) ** 2
    t_st_k = sec["Stinger"]["temp_in_c"] + 273.15
    a_st = math.pi * stinger_d ** 2 / 4.0 * 1e-6
    mach_st = mdot * R_EXH * t_st_k / (env["p_pipe"] * a_st) / sound_speed(t_st_k)
    dp_bar = (env["p_pipe"] - P_AMB) / 1e5
    peak_pressure = P_AMB + (env["p_pipe"] - P_AMB) * (1.0 + PULSE_DP)
    if mach_st >= 1.0 or jet_mach(peak_pressure, t_st_k) >= 1.0:
        raise InputError("Spillo in regime sonico nella stima pulsante: il modello Darcy-orifizio "
                         "non descrive questo tubo. Aumenta il diametro; non usare queste quote sul motore.")
    vol_mm3 = sum(frustum_volume(s["d1"], s["d2"], s["len"]) for s in sections if s["name"] != "Stinger")
    vol_tot_mm3 = vol_mm3 + frustum_volume(stinger_d, stinger_d, sec["Stinger"]["len"])
    l_const_t = position_for_time(cones, t_flange_k, dict(env_p, heat_mult=0.0, wave_diagnostics=None),
                                t_plug, stinger_d)
    r_fp = a_flange_area / ex_area
    a_wave = 2.0 * x_refl * 1e-3 / t_plug
    jennings_pct = (x_bell / l_jennings - 1.0) * 100.0
    a_jen_eq = 2.0 * JENNINGS_K * 6.0 / 1000.0 * x_bell / l_jennings
    # scomposizione della differenza (centro controcono) rispetto a Jennings
    x_nodelay = x_refl * t_ex / t_plug
    # stessa scala di tempo con il gas isotermo alla temperatura di flangia: separa il raffreddamento
    # lungo il tubo dalla semplice temperatura dei gas (che e' quella che sposta l'accordo fra 50 e 250 cc)
    x_const_t = l_const_t * t_ex / t_plug if l_const_t is not None else None
    jen_parts = {
        "calib": l_jennings * calib / 100.0,
        "gas": x_const_t - l_jennings * (1.0 + calib / 100.0) if x_const_t is not None else None,
        "cool": x_nodelay - x_const_t if x_const_t is not None else None,
        "delay": x_refl - x_nodelay,
        "centroid": x_bell - x_refl,
    }

    derived = {
        "bore": bore, "piston_area": a_piston, "piston_speed": piston_speed, "x_eo": x_eo,
        "port_height": h_port, "port_width": w_port, "port_width_ratio": w_port / bore,
        "d_port_eq": d_port, "blowdown": blowdown, "cr_eff": cr_eff, "v_clear": v_clear,
        "egt": egt, "egt_auto": egt_auto, "egt_estimated": egt_estimated,
        "egt_port": t_port_k - 273.15, "egt_stinger": sec["Stinger"]["temp_in_c"],
        "egt_end": sec["Stinger"]["temp_out_c"], "a_flange": sound_speed(t_flange_k),
        "a_mean": a_wave, "a_jennings": 2.0 * JENNINGS_K * 6.0 / 1000.0, "a_jennings_eq": a_jen_eq,
        "pulse_amp": pulse_amp, "flange_d": flange_d,
        "wave_requested_u_a_max": wave_diagnostics["requested_u_a_max"], "wave_u_a_ceiling": 0.5,
        "wave_u_limited": wave_diagnostics["requested_u_a_max"] > 0.5,
        "t_ex_ms": t_ex * 1000.0, "t_fly_ms": t_plug * 1000.0, "emit_deg": emit, "mdot_gs": mdot * 1000.0,
        "dr": dr, "dr_auto": dr_auto, "dr_estimated": dr_ovr is None,
        "rpm_eff": rpm_eff, "rpm_off_pct": md["rpm_off"] * 100.0,
        "l_tuned": tuned_len, "l_mid": x_mid, "l_bell_refl": x_bell,
        "l_refl": x_refl, "refl_offset": x_refl - x_mid, "l_build": l_build,
        "int_duct": int_duct, "leg_piston": g["leg_piston"], "tuned_len_const_t": l_const_t,
        "l_jennings": l_jennings, "jennings_pct": jennings_pct, "jennings_parts": jen_parts,
        "header_len": sec["Header"]["len"], "header_angle": hdr_angle, "d_header_end": d_hend,
        "diff_len": l_diff, "diff_angle": diff_mean, "stage_angles": stage_angles,
        "belly_d": belly_d, "belly_auto": belly_ovr is None, "belly_len": sec["Belly"]["len"],
        "belly_len_target": lb_target, "belly_len_auto": lb_ovr is None, "header_clamped": header_clamped,
        "belly_area_ratio": area_ratio,
        "baffle_angle": baf_angle, "baffle_len": sec["Baffle"]["len"],
        "stinger_d": stinger_d, "stinger_len": sec["Stinger"]["len"], "stinger_auto": st_auto,
        "stinger_area_ratio": (math.pi * stinger_d ** 2 / 4.0) / a_flange_area, "stinger_mach": mach_st,
        "stinger_jet_mach": jet_mach(env["p_pipe"], t_st_k), "stinger_clamped": st_clamped,
        "pipe_dp": dp_bar, "pipe_dp_target": dp_ovr, "stinger_ratio_auto": st_ratio,
        "heat_mult": env["heat_mult"], "heat_calibrated": heat_calibrated, "heat_converged": heat_converged,
        "total_len": sum(s["len"] for s in sections), "volume_l": vol_mm3 / 1e6,
        "volume_total_l": vol_tot_mm3 / 1e6,
        "volume_ratio": vol_mm3 / 1e3 / cc, "flange_to_port_area": r_fp,
        "x_marks": {"diffuser_start": x_ds, "diffuser_refl": x_dref, "belly_start": x_be, "belly_end": x_bend,
                    "tuned": x_refl, "mid": x_mid, "refl": x_refl, "baffle_end": x_end, "probe2": pos2,
                    "flange": g["leg_piston"]},
        "band": band,
    }

    # ---------------- verifiche ----------------
    if derived["wave_u_limited"]:
        add("warn", f"Geometria finale al regime target: u/a richiesto fino a "
                    f"{derived['wave_requested_u_a_max']:.4f}, limitato al ceiling empirico 0.5 "
                    "nei tempi d'onda. Non e' un bilancio di flusso comprimibile: i tempi dipendono dal limite; "
                    "serve un nuovo modello per superarlo. Escluse iterazioni esplorative e banda fuori RPM.")
    if not egt_estimated:
        add("info", f"EGT flangia misurata {egt:.0f} \u00b0C (la stima sarebbe {egt_auto:.0f} \u00b0C).")
    else:
        add("info", f"EGT flangia stimata {egt:.0f} \u00b0C (empirica: fasatura, compressione, velocita' pistone "
                    f"{piston_speed:.1f} m/s, alesaggio, DR). Con una misura reale in flangia il calcolo migliora.")
    add("info", f"Portata gas {mdot * 1000:.1f} g/s con rapporto di erogazione {dr:.2f} "
                + ("(stimato da tipologia e carter: se lo conosci impostalo)." if dr_ovr is None else "(impostato)."))
    const_txt = (f"a temperatura costante (= EGT flangia) la riflessione sarebbe a {l_const_t:.0f} mm "
                 f"({l_const_t - x_refl:+.0f} mm dovuti al solo raffreddamento)" if l_const_t is not None else
                 "a temperatura costante la riflessione cadrebbe oltre il campo di ricerca")
    add("info", f"Temperatura gas: luce {derived['egt_port']:.0f} \u00b0C \u2192 flangia {egt:.0f} \u00b0C \u2192 "
                f"spillo {derived['egt_stinger']:.0f} \u00b0C; {const_txt}.")
    if l_const_t is None:
        add("warn", "Confronto isotermo indisponibile entro il campo di ricerca (tubo + 4000 mm): "
                    "i contributi gas e raffreddamento rispetto a Jennings non sono separabili. "
                    "La geometria calcolata resta valida nel modello; il diagnostico e' opzionale.")
    if heat_calibrated:
        m = env["heat_mult"]
        lvl = "warn" if not 0.4 <= m <= 2.5 else "ok"
        add(lvl, f"Raffreddamento tarato sulla 2\u00aa sonda ({egt_meas2:.0f} \u00b0C a {pos2 - g['leg_piston']:.0f} mm dalla "
                 f"flangia): coefficiente \u00d7{m:.2f} rispetto al modello"
                 + (". Molto lontano dal modello: verifica sonda e posizione." if lvl == "warn" else ".")
                 + " Una sola sonda tara un solo coefficiente globale: non distingue convezione interna, "
                   "esterna e irraggiamento.")
        if not heat_converged:
            add("warn", "La taratura del raffreddamento non e' arrivata a convergenza (la lunghezza accordata e la "
                        "temperatura si influenzano a vicenda): il risultato e' indicativo, ricontrolla la posizione "
                        "della 2\u00aa sonda.")
    else:
        add("info", "Raffreddamento da modello fisico (convezione interna pulsante + aria esterna + irraggiamento), "
                    "non tarato: una seconda sonda vincola il coefficiente globale, non valida tutto il profilo.")

    add("info", f"Area flangia/area massima finestra = {r_fp:.2f}. E' un confronto geometrico, "
                "non una diagnosi di strozzamento: mancano profilo luce, area-tempo e coefficiente di efflusso.")
    pw = derived["port_width_ratio"]
    add("warn" if pw > .72 else "info", f"Finestra rettangolare equivalente: altezza {h_port:.1f}, "
        f"larghezza {w_port:.1f} mm ({pw * 100:.0f}% alesaggio). "
        "Non e' la larghezza reale di una luce sagomata o con uscite ausiliarie.")

    if blowdown < 20 or blowdown > 45:
        add("warn", f"Blowdown di {blowdown:.0f}\u00b0 fuori dal campo tipico (25-40\u00b0).")
    else:
        add("ok", f"Blowdown {blowdown:.0f}\u00b0 nel campo tipico.")

    if piston_speed > 22.0:
        add("warn", f"Velocita' media pistone {piston_speed:.1f} m/s: oltre i limiti tipici (20-22 m/s).")

    stg = ", ".join(f"{a:.1f}" for a in stage_angles)
    diff_txt = (f"Diffusore risultante: {diff_mean:.1f}\u00b0/lato medio (da \u00d8{d_hend:.1f} a \u00d8{belly_d:.1f} mm "
                f"in {l_diff:.0f} mm), coni a {stg}\u00b0/lato.")
    if diff_mean > MAX_DIFF_ANGLE + 0.05:
        add("warn", diff_txt + f" Oltre il limite preferito di {MAX_DIFF_ANGLE:.0f}\u00b0/lato, "
                               f"entro quello progettuale di {MAX_STAGE_ANGLE:.0f}\u00b0/lato. "
                               "Accorcia collettore o pancia, oppure riduci regime o diametro pancia.")
    elif diff_mean > 8.5:
        add("info", diff_txt + " Piuttosto ripido: depressione forte ma piu' breve. Per addolcirlo accorcia la "
                               "pancia o riduci il fattore pancia.")
    elif diff_mean < 4.0:
        add("info", diff_txt + " Molto dolce: depressione larga ma meno intensa. Per aprirlo allunga la pancia.")
    else:
        add("ok", diff_txt)
    if lb < lb_target - 1.0:
        add("warn", f"Pancia accorciata da {lb_target:.0f} a {lb:.0f} mm: con la lunghezza "
                    f"{'impostata' if lb_ovr is not None else 'proporzionale'} il diffusore sarebbe venuto piu' "
                    f"ripido di {MAX_DIFF_ANGLE:.0f}\u00b0/lato. La lunghezza accordata e' corta per questo "
                    "\u00d8 pancia: riduci il fattore pancia o il regime.")
    if MAX_STAGE_ANGLE - 0.05 <= stage_angles[-1] and diff_mean <= MAX_DIFF_ANGLE + 0.05:
        add("info", f"Progressione del diffusore appiattita: l'ultimo cono e' stato limitato a {stage_angles[-1]:.1f}"
                    "\u00b0/lato, limite empirico scelto; non soglia universale di distacco del flusso.")
    add("info", f"Collettore {'impostato' if hdr_len_ovr is not None else 'empirico'}: "
                f"{g['leg_piston'] + lh:.1f} mm dal pistone, {lh:.1f} dalla flangia. "
                "Il diffusore si adatta all'accordo; non si impone il baricentro di depressione al PMI.")
    if hdr_len_ovr is None and abs(g['leg_piston'] + lh - hdr_total_auto) > 0.5:
        add("warn", f"Collettore automatico adattato da {hdr_total_auto:.1f} a {g['leg_piston'] + lh:.1f} mm "
                    "dal pistone per rispettare fattibilita' costruttiva e limiti dei coni.")
    if hdr_angle > 0 and not 0.8 <= hdr_angle <= 2.3:
        add("info", f"Collettore a {hdr_angle:.2f}\u00b0/lato: fuori dal campo usuale 0.8-2.3\u00b0/lato.")
    b_ratio = baf_angle / diff_mean if diff_mean > 0 else 0.0
    if baf_ovr is None and abs(baf_angle - baf_deg) > 0.05:
        add("warn", f"Controcono di progetto a {baf_deg:.1f}\u00b0/lato, ma viene {baf_angle:.1f}\u00b0 "
                    f"({sec['Baffle']['len']:.0f} mm) perche' il campo {BAFFLE_MIN:.0f}-{BAFFLE_MAX:.0f}\u00b0/lato "
                    "non basta per questa differenza pancia/spillo: "
                    + ("pancia e spillo sono molto vicini di diametro, il cono si allunga."
                       if baf_angle < baf_deg else
                       "pancia e spillo sono molto distanti, il cono si accorcia: allunga la pancia o "
                       "riduci il diametro."))
    if 1.4 <= b_ratio <= 2.8:
        add("ok", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore (tipico 1.5-2.5).")
    else:
        add("info", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore: di solito 1.5-2.5 volte. "
                    "Piu' ripido = picco piu' forte ma banda piu' stretta.")

    add("info", f"Rapporti geometrici: pancia/flangia = {belly_d / flange_d:.2f} in diametro, "
                f"{area_ratio:.2f} in area; pancia/EXD = {belly_d / d_port:.2f}. "
                "Blair K2 usa EXD; Bell usa il diametro del condotto: non sono denominatori intercambiabili.")
    add("info", "Pancia da EXD secondo il campo empirico Blair K2=2,25-3,25; "
                "i preset non sono validati per questo motore. Verificare l'ingombro sul telaio: "
                "non si puo' dedurlo dall'alesaggio.")
    vol_ratio = derived["volume_ratio"]
    add("info", f"Volume {derived['volume_l']:.2f} L senza spillo = {vol_ratio:.1f} x cilindrata; "
                f"{derived['volume_total_l']:.2f} L con spillo. "
                "Il volume non e' imposto come multiplo universale della cilindrata.")
    if lb_ovr is not None and not 1.0 <= lb / belly_d <= 2.9:
        add("info", f"Pancia lunga {lb / belly_d:.1f} volte il diametro (misurati: 1,0-2,9, il Jawa 50 e' 2,9): "
                    + ("molto lunga, il diffusore diventa corto e ripido." if lb / belly_d > 2.9 else
                       "molto corta, il diffusore diventa lungo e dolce."))

    if belly_ovr is not None and abs(belly_d / belly_auto - 1.0) > 0.08:
        add("info", f"Pancia impostata a \u00d8{belly_d:.1f} mm (il calcolo automatico darebbe \u00d8{belly_auto:.1f} mm).")

    if not st_auto:
        st_how = "impostato"
    elif dp_ovr is not None:
        st_how = f"orifizio per {dp_ovr:.2f} bar"
    elif st_clamped in ("dp_hi", "dp_lo"):
        st_how = f"orifizio per {DP_AUTO_MAX if st_clamped == 'dp_hi' else DP_AUTO_MIN:.2f} bar"
    else:
        st_how = "in proporzione"
    add("info", f"Spillo \u00d8{stinger_d:.1f} x {sec['Stinger']['len']:.0f} mm = "
                f"{stinger_d / flange_d:.2f} x flangia ({st_how}): contropressione stimata {dp_bar:.3f} bar. "
                f"Orifizio Cd={CD_STINGER:g}, pulsazione ipotizzata ±{PULSE_DP * 100:.0f}%, "
                f"attrito Darcy per tubo liscio; Mach medio {mach_st:.2f}, getto {derived['stinger_jet_mach']:.2f}. "
                "Approssimazione quasi-stazionaria, non modello Fanno o garanzia contro il grippaggio.")
    if mach_st > 0.3:
        add("warn", f"Mach medio spillo {mach_st:.2f} > 0,3: comprimibilita' non trascurabile. "
                    "La perdita Darcy a densita' media e' indicativa; serve un modello di tubo comprimibile "
                    "e verifica termica prima della costruzione.")
    if st_clamped == "area":
        add("warn", f"Lo spillo calcolato per {dp_ovr:.2f} bar usciva dai limiti (25-55% dell'area flangia) "
                    f"ed e' stato limitato: la contropressione reale e' {dp_bar:.3f} bar.")
    elif st_clamped in ("dp_hi", "dp_lo"):
        d_ratio = st_ratio * st_base
        add("warn", f"Con lo spillo in proporzione (\u00d8{d_ratio:.1f} mm) la contropressione sarebbe "
                    + ("troppo alta" if st_clamped == "dp_hi" else "troppo bassa")
                    + f" per la portata di gas di questo motore ({mdot * 1000:.1f} g/s): spillo portato a "
                      f"\u00d8{stinger_d:.1f} mm per restare a {dp_bar:.2f} bar. Probabilmente la flangia e' "
                    + ("piccola" if st_clamped == "dp_hi" else "grande") + " per questo regime.")
    if dp_bar > DP_HIGH:
        add("warn", f"Contropressione {dp_bar:.2f} bar molto alta per la portata di gas di questo motore: rischio di "
                    "surriscaldamento del pistone. Allarga lo spillo.")
    elif dp_bar < DP_LOW:
        add("info", f"Contropressione stimata {dp_bar:.3f} bar bassa; non basta a dedurre l'ampiezza "
                    "della riflessione o a giustificare uno spillo piu' stretto.")

    add("info", f"Accordo del modello: baricentro di riflessione (peso |d ln A|) a {x_refl:.1f} mm dal pistone "
                f"({l_build:.1f} dalla flangia), non picco di pressione ne' centro geometrico. "
                f"Centro geometrico del cono troncato {x_mid:.1f} mm; "
                f"riferimento Bell (meta' cono virtuale completo) {x_bell:.1f} mm.")
    add("info", f"Velocita' media equivalente del modello {a_wave:.0f} m/s, con correzione empirica "
                f"WAVE_LAG={WAVE_LAG:g} e ritardo di emissione ipotizzato {emit:.1f} gradi. "
                "Non sono misure della velocita' del fronte o della forma dell'impulso.")
    add("info", f"Regola 510 m/s: {l_jennings:.1f} mm; confronto nella convenzione Bell "
                f"{x_bell:.1f} mm ({jennings_pct:+.1f}%). Concordanza dimensionale non significa validazione al banco.")
    bs = bell_stinger(cc)
    add("info", f"Bell tab.4.6, {bs[1]} cc: spillo interno {bs[2]:.0f}-{bs[3]:.0f} mm, "
                f"lunghezza {bs[4]:.0f}-{bs[5]:.0f} mm (intervalli empirici, non vincoli automatici). "
                "Bell avverte che restringere o allungare lo spillo puo' causare surriscaldamento e grippaggio.")
    add("warn", "Predimensionamento non validato su questo motore: mancano profilo/area-tempo delle luci, "
                "forma delle onde e dati al banco. EGT e DR stimati, correzioni d'onda e silenziatore empirici. "
                "Non e' una previsione precisa di potenza ne' una certificazione termica.")

    t = timing
    if t["suction_start"] <= t["bdc"] <= t["suction_end"]:
        add("ok", f"Depressione riflessa da {t['suction_start']:.0f}\u00b0 a {t['suction_end']:.0f}\u00b0: copre il PMI "
                  f"({t['bdc']:.0f}\u00b0) e aiuta il lavaggio (travasi aperti a {t['to']:.0f}\u00b0).")
    else:
        add("warn", f"La depressione riflessa ({t['suction_start']:.0f}\u00b0-{t['suction_end']:.0f}\u00b0) non copre il PMI "
                    f"({t['bdc']:.0f}\u00b0): controlla collettore e lunghezza pancia.")
    lead = t["ec"] - t["plug_mid"]
    if md["rpm_off"] > 0:
        lead_txt = (f"anticipo {lead:.0f}\u00b0 al regime target {target_rpm:.0f} RPM; "
                    f"'{mode}' imposta un accordo nominale +{md['rpm_off'] * 100:.0f}%, "
                    "non una previsione dell'allungo o del regime di potenza massima")
    else:
        lead_txt = f"anticipo {lead:.0f}\u00b0; espansione accordata a {band['rpm_peak']:.0f} RPM"
    add("info", f"Ritorno dal baricentro del controcono a {t['plug_mid']:.0f}\u00b0, chiusura scarico a {t['ec']:.0f}\u00b0 "
                f"({lead_txt}).")
    add("info", f"Banda di accordo dell'onda (indice di sincronismo \u2265 0,5 alla chiusura): {band['rpm_lo']:.0f}-"
                f"{band['rpm_hi']:.0f} RPM. Sotto {band['rpm_suction_lo']:.0f} RPM la depressione non copre piu' il PMI. "
                "Sensibilita' fuori RPM a EGT, DR e contropressione fissi: si ricalcolano portata e tempi, "
                "non il bilancio di pressione dello spillo agli estremi. E' solo sincronismo d'onda: "
                "non considera travasi, carburazione, accensione ne' risonanze del carter, "
                "quindi non e' una curva di potenza.")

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
    d, t, p = data['derived'], data['timing'], data['parameters']
    lines = [
        '=== ESPANSIONE 2T - PREDIMENSIONAMENTO NON VALIDATO AL BANCO ===',
        f"Motore: {p['cc']:g} cc | alesaggio {d['bore']:.1f} x corsa {p['stroke']:g} mm | biella {p['rod_len']:g} mm",
        f"Utilizzo: {p['mode']} | Carattere: {p['character']}",
        f"Silenziatore: {p['silencer']} | Carter: {p['crank_comp']}",
        '', '--- LUCI E IPOTESI TERMICHE ---',
        f"Scarico {p['ex_dur']:g} / travasi {p['tr_dur']:g} gradi | blowdown {d['blowdown']:.1f} gradi",
        f"Area finestra {p['ex_area']:g} mm2; EXD {d['d_port_eq']:.2f} mm; rettangolo equivalente "
        f"{d['port_height']:.1f} x {d['port_width']:.1f} mm (non e' il profilo reale)",
        f"DR {d['dr']:.2f} ({'stimato' if d['dr_estimated'] else 'impostato'}); portata {d['mdot_gs']:.1f} g/s",
        f"EGT luce {d['egt_port']:.0f} -> flangia {d['egt']:.0f} "
        f"({'stimata' if d['egt_estimated'] else 'misurata'}) -> spillo {d['egt_stinger']:.0f} -> uscita {d['egt_end']:.0f} C",
        f"Raffreddamento {'tarato con seconda sonda' if d['heat_calibrated'] else 'non tarato'}, coefficiente x{d['heat_mult']:.2f}",
        f"Suono in flangia {d['a_flange']:.0f} m/s; velocita' equivalente del modello {d['a_mean']:.0f} m/s",
        f"Ipotesi empiriche: WAVE_LAG={WAVE_LAG:g}, emissione dopo {d['emit_deg']:.1f} gradi, "
        f"ampiezza impulso {d['pulse_amp']:.2f}; non sono misure del fronte",
        f"Contropressione stimata {d['pipe_dp']:.3f} bar: orifizio pulsante + attrito Darcy, non certificazione termica",
        '', '--- GEOMETRIA (DIAMETRI INTERNI; LUNGHEZZE ASSIALI; ANGOLI PER LATO) ---',
    ]
    for s in data['sections']:
        lines.append(f"{SECTION_LABELS.get(s['name'], s['name']):<19}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | "
                     f"L {s['len']:7.2f} mm | {s['angle']:6.2f} gradi | {s['temp_in_c']:4.0f} -> {s['temp_out_c']:4.0f} C")
    lines += [
        '', '--- RIFERIMENTI DAL CIELO PISTONE ---',
        f"Accordo al baricentro di riflessione |d ln A| del controcono: {d['l_tuned']:.1f} mm; "
        f"dalla flangia {d['l_build']:.1f} mm",
        f"Tratto interno (altezza luce + condotto): {d['leg_piston']:.1f} mm",
        f"Centro geometrico del controcono troncato: {d['l_mid']:.1f} mm",
        f"Riferimento Bell, meta' del cono virtuale completo: {d['l_bell_refl']:.1f} mm",
        f"Regola 510 m/s: {d['l_jennings']:.1f} mm; differenza nella convenzione Bell {d['jennings_pct']:+.1f}%",
        f"Totale flangia -> fine spillo: {d['total_len']:.1f} mm",
        f"Pancia {d['belly_d']:.1f} mm; spillo {d['stinger_d']:.1f} x {d['stinger_len']:.1f} mm; Mach medio {d['stinger_mach']:.2f}",
        f"Volume {d['volume_l']:.2f} L senza spillo ({d['volume_ratio']:.1f} x cc); {d['volume_total_l']:.2f} L con spillo",
        '', f"--- TEMPI DI VOLO (gradi dopo apertura scarico, {t['rpm']:.0f} RPM) ---",
        f"Travasi {t['to']:.0f}-{t['tc']:.0f}; PMI {t['bdc']:.0f}; chiusura scarico {t['ec']:.0f}",
        f"Ritorni dal diffusore {t['suction_start']:.1f}-{t['suction_end']:.1f}; baricentro {t['suction_mid']:.1f}",
        f"Ritorni dal controcono {t['plug_start']:.1f}-{t['plug_end']:.1f}; baricentro {t['plug_mid']:.1f}",
        '', '--- SINCRONISMO TEORICO, NON CURVA DI POTENZA ---',
        f"Indice >=0,5: {d['band']['rpm_lo']:.0f}-{d['band']['rpm_hi']:.0f} RPM; "
        f"accordo al baricentro {d['band']['rpm_peak']:.0f} RPM",
        'Sensibilita\' fuori RPM a EGT, DR e contropressione fissi; si ricalcolano portata e tempi di volo, '
        'senza riequilibrare la pressione dello spillo agli estremi.',
        '    RPM | baricentro ritorno | anticipo chiusura | indice (0-1) | intervallo diffusore al PMI',
    ]
    for r in d['band']['rows']:
        lines.append(f"{r['rpm']:7.0f} | {r['plug_mid']:18.1f} | {t['ec'] - r['plug_mid']:+16.1f} | "
                     f"{r['index']:12.2f} | {'si' if r['suction_ok'] else 'NO'}")
    lines += ['Indice triangolare di fase: non ampiezza o forma della pressione.', '', '--- VERIFICHE E LIMITI ---']
    tags = {'ok': '[OK] ', 'info': '[i] ', 'warn': '[!] ', 'err': '[ERR] '}
    lines.extend(tags.get(level, '') + text for level, text in data['warnings'])
    lines += ['', 'Quote nominali del modello, non accuratezza garantita al millimetro.',
              'Per validare servono geometria e profilo luci misurati, EGT, onde di pressione e prove al banco.']
    return '\n'.join(lines)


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
        self.kpi_caption["belly"].config(text=f"\u00d8 pancia: {(x['belly_d'] / x['d_port_eq']) ** 2:.1f}\u00d7 area "
                                              f"luce, {x['belly_area_ratio']:.1f}\u00d7 flangia")
        self.kpi["stinger"].config(text=f"\u00d8 {x['stinger_d']:.1f}")
        self.kpi_caption["stinger"].config(
            text=f"\u00d8 spillo ({x['pipe_dp']:.3f} bar, Mach getto {x['stinger_jet_mach']:.2f})"
            + ("  \u26a0 limitato" if x["stinger_clamped"] else ""))
        self.kpi_caption["tuned"].config(
            text=f"Pistone -> baricentro di riflessione controcono; Bell {x['l_bell_refl']:.0f} mm "
                 f"({x['l_tuned'] / x['l_bell_refl'] - 1:+.1f}%), regola 510 m/s {x['l_jennings']:.0f} mm")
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
            text=f"Sincronismo teorico, accordo {b['rpm_peak']:.0f} RPM; "
                 f"velocita' equivalente {x['a_mean']:.0f} m/s (non misurata)")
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
        duct = x_["leg_piston"]
        total = prof[-1][0]
        max_d = max(p[1] for p in prof)
        pl, pr, pt, pb = 30, 70, 50, 70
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

        c.create_text(pl, 10, anchor="w", font=("Segoe UI", 9, "bold"), fill="#37474F",
                      text="Profilo dell'espansione dal cielo del pistone \u2013 colore = temperatura del gas")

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
        c.create_text(x_t + 3, pt - 20, text=f"Lt = {x_['l_tuned']:.0f} mm (baricentro di riflessione)",
                      anchor="sw", font=("Segoe UI", 9, "bold"), fill="#D81B60")
        x_m = X(marks["mid"])
        c.create_line(x_m, pt - 14, x_m, y_mark, fill="#6A1B9A", dash=(2, 3), width=1.2)
        c.create_text(x_m - 3, pt - 4, text=f"centro geometrico controcono {marks['mid']:.0f}", anchor="se",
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
        c.create_text(X(t["plug_mid"]), ym + bar_h + 6, anchor="n", text=f"baricentro {t['plug_mid']:.0f}\u00b0",
                      font=("Segoe UI", 8, "bold"), fill="#BF360C")

        ys = rows[1][0]
        c.create_line(X(t["suction_mid"]), ys - 4, X(t["suction_mid"]), ys + bar_h + 4, fill="#00695C", width=2)
        c.create_line(X(t["bdc"]), ys - 2, X(t["bdc"]), ys + bar_h + 2, fill="#455A64", dash=(2, 2))

        for name, ang in (("EO", t["eo"]), ("TO", t["to"]), ("PMI", t["bdc"]), ("TC", t["tc"]), ("EC", t["ec"])):
            c.create_text(X(ang), 37, anchor="s", text=f"{name} {ang:.0f}\u00b0", font=("Segoe UI", 7), fill="#455A64")
        xe = X(t["emit"])
        c.create_polygon(xe - 4, 40 + bar_h, xe + 4, 40 + bar_h, xe, 40 + bar_h - 7, fill="#B71C1C")
        c.create_text(xe + 6, 40 + bar_h + 2, anchor="nw", text="emissione ipotizzata", font=("Segoe UI", 7),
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
                      text="Banda di accordo \u2013 sincronismo tra baricentro di ritorno del controcono e chiusura dello "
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
            return f"{v:.{nd}f}".replace(".", ",")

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
        values = {}
        for key in ("d1", "d2", "len", "target_len", "bend"):
            raw = section.get(key, DEFAULT_TARGET_LEN[name] if key == "target_len" else 0 if key == "bend" else None)
            try:
                value = float(str(raw).replace(",", "."))
            except ValueError:
                raise InputError(f"{name}: {key} non numerico.") from None
            if not math.isfinite(value) or (key != "bend" and value <= 0):
                raise InputError(f"{name}: {key} deve essere finito e {'positivo' if key != 'bend' else 'valido'}.")
            values[key] = value
        if not -180 <= values["bend"] <= 180 or not 2 <= values["target_len"] <= 10000:
            raise InputError(f"{name}: curva o lunghezza pezzo fuori intervallo.")
        if previous_diameter is not None and abs(values["d1"] - previous_diameter) > .05:
            raise InputError("I diametri delle sezioni non coincidono ai giunti.")
        previous_diameter = values["d2"]
        saved[name] = values
    params = dict(DEFAULTS)
    params.update(upgrade_params(parameters, version))
    result = compute_exhaust(params)
    count = 0
    for section in result["sections"]:
        section.update({key: saved[section["name"]][key] for key in ("target_len", "bend")})
        count += max(1, round(section["len"] / section["target_len"]))
        if count > 1000:
            raise InputError("Il progetto ricalcolato supera il limite di 1000 pezzi.")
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

        self._build_ui()
        self.var_bevel_start_w.trace_add("write", self._bevel_width_edited)
        self.var_bevel_end_w.trace_add("write", self._bevel_width_edited)

    def _bevel_width_edited(self, *_args):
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

    def load_project_from_data(self, data, sync_app1=True, keep_inputs=False, source="caricato"):
        if sync_app1:
            data = recalculate_project(data)
            source = "ricalcolato dai parametri"
        name = data.get("project_name", "Progetto 2T")
        reset_note = ""
        if not keep_inputs and (self.user_inputs or self.control_vars):
            reset_note = "  \u00b7  nuovo progetto: lunghezze pezzo e curve riportate ai valori di default"
        self.project_data = data
        self.sections_raw = data.get("sections", [])
        self.lbl_project_info.config(text=f"Progetto attivo ({source}): {name}{reset_note}",
                                     foreground="#E65100" if reset_note else "#2E7D32")
        if not keep_inputs:
            self.user_inputs.clear()
            self.control_vars = []
            self.var_bevel_start.set(False)
            self.var_bevel_end.set(False)
            self._bevel_pending = False
            self._bevel_error = None
        if sync_app1 and self.app1_ref:
            self.app1_ref.set_parameters_from_data(data)
        try:
            self.rebuild_sections_list()
        except InputError as error:
            self._bevel_error = str(error)
            self._invalidate_patterns(self._bevel_error, clear_geometry=True)
            return
        self._bevel_error = None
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
        belly_raw = next((s for s in self.sections_raw if s["name"] == "Belly"), None)
        orig_belly_len = belly_raw["len"] if belly_raw else 0.0
        if (add_start or add_end) and w_start + w_end >= orig_belly_len:
            raise InputError("I raccordi devono lasciare una lunghezza positiva della pancia, senza allungare il tubo.")
        self.active_sections = []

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
            belly_copy["len"] = orig_belly_len - sub_len
            self.active_sections.append(belly_copy)
            if add_end:
                baffle_sec = next((s for s in self.sections_raw if s["name"] == "Baffle"), sec)
                self.active_sections.append({"name": "Belly End Bevel", "d1": sec["d2"], "d2": baffle_sec["d1"],
                                             "len": w_end, "target_len": 20.0, "bend": 0.0, "angle": 0.0})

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
        if self._bevel_pending or self._bevel_error:
            self._invalidate_patterns("Raccordi da confermare: premi Invio dopo la correzione."
                                      if self._bevel_pending else self._bevel_error, clear_geometry=True)
            return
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
                version = payload.get("version", DATA_VERSION) if "parameters" in payload else DATA_VERSION
                if type(version) is not int or not 1 <= version <= DATA_VERSION:
                    raise InputError("Versione progetto non supportata.")
                params.update(upgrade_params(values, version))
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

"""
Motore di calcolo dell'espansione 2T (nessuna dipendenza dalla GUI).

Modello fisico (unione delle versioni storiche v6-v9, senza il gruppo
"Geometria & taratura": la geometria e' sempre un risultato del calcolo).

 L'onda di pressione parte dalla finestra di scarico (la luce e' gia' aperta: il picco
 esce a meta' del blowdown), viaggia fino al punto di riflessione e torna indietro.
 Il tempo di andata/ritorno viene integrato a passi di 2 mm: in ogni passo la
 temperatura del gas (e quindi gamma e velocita' del suono) dipende dal calore gia'
 ceduto nelle sezioni precedenti; la velocita' del flusso e' quella a luce aperta e
 l'onda di ampiezza finita viaggia piu' veloce (compressione) o piu' lenta
 (depressione) del suono.

 Raffreddamento: scambio in serie gas -> parete -> aria
     interno: Dittus-Boelter (h ~ Re^0.8 / D) amplificato per il flusso pulsante
     esterno: convezione + irraggiamento della parete (temperatura di parete risolta)
     dT/dx = -U * perimetro / (mdot * cp) * (T - T_amb)
 Con una seconda temperatura misurata il coefficiente viene tarato sul tubo reale.

 Angoli: tutti PER LATO (semiangolo del cono), come nella letteratura (Jennings, Blair).

 Riflessione: ogni cono riflette in proporzione alla variazione relativa d(lnA);
 il punto di riflessione e' il baricentro di questa distribuzione (non il centro
 geometrico), cioe' spostato verso l'estremita' stretta del cono.

 Scala: i diametri seguono la portata (area luce, flangia), le lunghezze seguono il
 tempo, cioe' la lunghezza d'onda L_J = durata scarico * K / rpm. Pancia e controcono
 sono lunghi una frazione fissa di L_J. Cosi' un motore con diametri grandi rispetto
 alla lunghezza accordata (125 a 12500 giri) viene "tozzo", con angoli piu' ripidi e
 pancia corta in diametri, e un 50 cc viene snello, senza coefficienti diversi per
 cilindrata.

 Lunghezze: il collettore e' dimensionato perche' la depressione riflessa dal diffusore
 torni a una frazione fissata della durata di scarico, il diffusore perche' l'onda
 riflessa dal controcono torni alla chiusura della luce (al regime di accordo). Gli
 angoli di diffusore e controcono sono quindi risultati, non dati.

 Spillo: in proporzione alla media fra flangia e Ø luce equivalente (Jennings
 0.58-0.62 sul tubo); la contropressione media che ne risulta viene stimata come
 orifizio isentropico (Cd 0.82) con pressione pulsante.

 ONESTA': i preset di utilizzo/caratere, la stima EGT, WAVE_LAG e l'ampiezza
 dell'impulso sono costanti empiriche documentate, NON validate al banco: sono
 ordini di grandezza ricavati dalla letteratura (Bell, Jennings) e da un campione
 storico, non una previsione garantita.
"""
import math
from collections import namedtuple
from functools import lru_cache


DATA_VERSION = 9          # 9 = unione v6-v9 senza geometria & taratura; 5 e precedenti = vecchi progetti

R_EXH = 289.0             # J/(kg K) gas combusti 2T
P_AMB = 101325.0          # Pa
AFR = 12.5                # rapporto aria/benzina medio a pieno carico (solo per la portata)
STEP_MM = 2.0
MAX_DIFF_ANGLE = 10.0     # gradi per lato (media del diffusore)
MAX_STAGE_ANGLE = 11.0    # gradi per lato del singolo cono: oltre il flusso si stacca
MAX_DIFF_ANGLE_HARD = 12.0  # ultima risorsa prima dell'errore, con avviso
BAFFLE_MIN, BAFFLE_MAX = 7.0, 18.0   # gradi per lato: campo del controcono automatico
# Il picco d'onda (fronte d'urto) arriva prima della parte dell'impulso che fa il lavoro utile: turbolenza,
# larghezza dell'impulso e miscelazione con la carica fresca rallentano il fronte effettivo. Bell e la tesi di
# Porto accordano i tubi reali con un'onda di 510 m/s sul giro completo ED: tarato su quel campione, il
# modello di fronte + flusso medio + ampiezza finita va ridotto di questa frazione. COSTANTE EMPIRICA.
WAVE_LAG = 0.055          # frazione di rallentamento dell'onda effettiva (0.055 = -5,5% di velocita')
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
# Tetto "ingombro" alla pancia: Bell (cap.4) fa il diffusore a 2,5 x Ø luce ma avvisa che "most bikes have
# trouble catering for an exhaust in excess of 110mm diameter". 100 mm su un 125 Ø56 = 1,79 x alesaggio; le
# pipe 125 GP/SM reali stanno a 105-115 su Ø56-57 = 1,85-2,05.
BELLY_BORE_MAX = 1.95
# Bell, tab.4.6 "Stinger dimensions" (misure interne): (cc_max, etichetta, Ø_min, Ø_max, L_min, L_max).
# Nota sua: per uso strada basta il diametro minimo e una lunghezza non oltre 200 mm.
BELL_STINGER = [(80.0, "50-80", 17.0, 19.0, 205.0, 230.0), (112.0, "100", 19.0, 21.0, 230.0, 250.0),
                (150.0, "125", 22.0, 24.0, 265.0, 290.0), (212.0, "175", 25.0, 27.0, 270.0, 295.0),
                (300.0, "250", 26.0, 28.0, 280.0, 305.0), (1e9, "350-500", 27.0, 29.0, 285.0, 310.0)]

MODES = ["Strada Originale / Turismo", "Strada Sportiva", "Sport / Trofeo", "Pista / Racing", "Pista Spinta",
         "Pista Extreme / Drag", "Gara Estrema (alti giri)"]
CHARACTERS = ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato Medi", "Bilanciato / Standard", "Allungo",
              "Allungo Estremo (Volume Ridotto)"]
CRANKS = ["Bassa / Originale (~1.25:1)", "Media / Sport (~1.35:1)", "Alta / Spalle Piene (~1.50:1)"]
SILENCERS = ["Nessuno (scarico libero)", "Silenziatore Race corto", "Silenziatore Strada / Omologato"]
MATERIALS = ["Alluminio", "Ghisa"]
COOLINGS = ["Liquido (LC)", "Aria (AC)"]
PISTONS = ["Monofascia", "Bifascia"]

# Le proporzioni non dipendono dalla cilindrata ma dalla scala del motore: i diametri seguono la portata (luce e
# flangia), le lunghezze seguono il tempo (lunghezza d'onda L_J = durata scarico * K / rpm). Un 125 a 12500 giri
# ha la stessa lunghezza accordata di un 77 ma diametri piu' grandi, quindi viene "tozzo": controcono e diffusore
# piu' ripidi, pancia corta in diametri, come negli scarichi reali.
# rpm_off      : accordo a target*(1+rpm_off): al regime target il picco di ritorno arriva prima della chiusura
# belly_ratio  : Ø pancia / d_ref (Ø di un'area pari a 1.12 x area luce)
# suction_frac : ritorno del baricentro della depressione (diffusore) in frazione della durata di scarico
#                (0.50 = al PMI, a meta' della fase di travaso: e' questo a fissare la lunghezza del collettore)
# hdr_angle    : angolo per lato del collettore
# baf_frac     : lunghezza controcono / L_J = durata dell'onda di tappo rispetto alla fase (l'angolo e' un risultato)
# belly_frac   : lunghezza pancia / L_J = intervallo tra fine depressione e inizio tappo
# st_ratio     : Ø spillo / media(Ø flangia, d_ref)  (Jennings 0.58-0.62 riferito al tubo)
# st_len       : lunghezza spillo in diametri
# dr           : rapporto di erogazione (aria aspirata / cilindrata a densita' ambiente) al regime di picco
# PRESET EMPIRICI: ordini di grandezza da letteratura (Bell/Jennings) e pratica comune, non validati al banco.
MODE_DATA = {
    "Strada Sportiva":      dict(rpm_off=0.00, belly_ratio=3.21, suction_frac=0.52, hdr_angle=1.40, baf_frac=0.270,
                                 belly_frac=0.225, st_ratio=0.632, st_len=13.0, egt=-35.0, dr=0.85, dp=0.12),
    "Pista / Racing":       dict(rpm_off=0.02, belly_ratio=3.36, suction_frac=0.50, hdr_angle=1.25, baf_frac=0.300,
                                 belly_frac=0.182, st_ratio=0.611, st_len=10.5, egt=0.0, dr=0.95, dp=0.15),
    "Pista Extreme / Drag": dict(rpm_off=0.05, belly_ratio=3.52, suction_frac=0.49, hdr_angle=1.10, baf_frac=0.300,
                                 belly_frac=0.173, st_ratio=0.591, st_len=9.5, egt=35.0, dr=1.00, dp=0.17),
}
# tiro ai medi: spillo piu' piccolo, controcono piu' lungo (tappo piu' largo), pancia piu' corta; allungo l'opposto
# pancia: piu' corta = piu' potenza in alto e banda stretta, piu' lunga = banda larga e piu' medi
CHAR_DATA = {name: dict(zip(("belly_delta", "baf_frac_d", "suction_delta", "belly_frac_d", "st_d"), row))
             for name, row in zip(CHARACTERS, ((0.10, 0.035, 0.010, 0.020, -0.02), (0.05, 0.018, 0.005, 0.010, -0.01),
                                               (0.0, 0.0, 0.0, 0.0, 0.0), (-0.05, -0.020, -0.005, -0.015, 0.01),
                                               (-0.10, -0.040, -0.010, -0.030, 0.02)))}
_MODE_KEYS = ("rpm_off", "belly_ratio", "suction_frac", "hdr_angle", "baf_frac", "belly_frac", "st_ratio",
              "st_len", "egt", "dr", "dp")
# livelli aggiunti: valori intermedi (o oltre Extreme) scelti per interpolazione, non validati al banco
for _name, _row in (("Strada Originale / Turismo", (0.00, 3.10, 0.53, 1.45, 0.275, 0.250, 0.645, 13.5, -55, 0.80, 0.11)),
                    ("Sport / Trofeo", (0.01, 3.29, 0.51, 1.32, 0.285, 0.203, 0.621, 11.7, -17, 0.90, 0.135)),
                    ("Pista Spinta", (0.035, 3.44, 0.495, 1.18, 0.285, 0.165, 0.601, 10.0, 18, 0.975, 0.16)),
                    ("Gara Estrema (alti giri)", (0.05, 3.52, 0.48, 1.05, 0.255, 0.140, 0.591, 9.0, 45, 1.05, 0.17))):
    MODE_DATA[_name] = dict(zip(_MODE_KEYS, _row))
CRANK_DATA = {"Bassa": dict(dr=0.95, egt=-12.0, belly_mult=0.985),
              "Media": dict(dr=1.00, egt=0.0, belly_mult=1.000),
              "Alta": dict(dr=1.05, egt=18.0, belly_mult=1.035)}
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
          "Distanza dal bordo alto della luce alla flangia. Si misura sull'asse del condotto, dalla finestra "
          "sulla canna alla flangia."),

    Param("mode", "Tipologia utilizzo", "Pista / Racing", "combo", MODES, "use",
          "Cambia regime di accordo, \u00d8 pancia, angolo collettore e controcono, contropressione e lunghezza "
          "dello spillo. Preset empirico: non e' una taratura validata."),
    Param("character", "Carattere erogazione", "Bilanciato / Standard", "combo", CHARACTERS, "use",
          "Tiro ai medi: pancia piu' grande e piu' lunga, collettore piu' lungo, controcono piu' dolce, spillo piu' "
          "piccolo. Allungo: il contrario. Preset empirico."),
    Param("silencer", "Silenziatore", SILENCERS[1], "combo", SILENCERS, "use",
          "Un silenziatore restrittivo richiede uno spillo piu' grande a parita' di contropressione."),
    Param("crank_comp", "Precompress. carter", CRANKS[1], "combo", CRANKS, "use",
          "Piu' precompressione = piu' portata di gas (rapporto di lavaggio), EGT piu' alta, pancia un po' piu' grande."),

    Param("belly_pct", "Lunghezza pancia %", "100", "entry", None, "use",
          "Ritocco fine: sotto 100 pancia piu' corta (piu' alti, banda stretta). L'accordo resta fermo."),
    Param("baffle_pct", "Lunghezza controcono %", "100", "entry", None, "use",
          "Ritocco fine: sotto 100 controcono piu' corto e ripido. L'accordo resta fermo."),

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
    Param("port_width", "Corda luce scarico (mm)", "", "entry", None, "thermo",
          "OPZIONALE. Larghezza di corda reale della luce di scarico (es. da un progetto "
          "diagramma_fasature). Serve solo al controllo del 70% alesaggio e al fattore di "
          "perimetro: l'area resta quella impostata in 'Area luce scarico'."),
]
SPEC_BY_KEY = {p.key: p for p in PARAM_SPECS}
DEFAULTS = {p.key: p.default for p in PARAM_SPECS}
# Misure reali del motore: sempre obbligatorie, nessun default nascosto (i default varrebbero solo per l'esempio).
# comp_ratio e' escluso: e' una costante di modello con default documentato (13.0, tipico 2T) e effetto modesto,
# e i progetti storici non la contenevano.
ENGINE_KEYS = tuple(p.key for p in PARAM_SPECS if p.group == "engine" and p.key != "comp_ratio")
COMBO_KEYS = tuple(p.key for p in PARAM_SPECS if p.kind == "combo")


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
    raw = params.get(key, None if key in ENGINE_KEYS else DEFAULTS[key])
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "auto")):
        if optional:
            return None
        raise InputError(f"Manca il valore di \u00ab{label}\u00bb.")
    try:
        val = float(str(raw).strip().replace(",", "."))
    except ValueError:
        raise InputError(f"Valore non numerico per \u00ab{label}\u00bb: {raw!r}") from None
    if not math.isfinite(val):
        raise InputError(f"\u00ab{label}\u00bb deve essere un numero finito.")
    if lo is not None and val < lo:
        raise InputError(f"\u00ab{label}\u00bb deve essere almeno {lo:g}.")
    if hi is not None and val > hi:
        raise InputError(f"\u00ab{label}\u00bb deve essere al massimo {hi:g}.")
    return val


def _choice(params, key, choices):
    raw = str(params.get(key, DEFAULTS[key])).strip()
    if raw not in choices:
        raise InputError(f"\u00ab{SPEC_BY_KEY[key].label}\u00bb non valido: {raw!r}.")
    return raw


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


# Campi delle versioni storiche che il modello unito non accetta piu' (geometria & taratura rimossa).
_RETIRED_KEYS = {
    "hdr_angle", "hdr_len", "baffle_angle", "belly_d", "belly_factor", "belly_len",
    "pipe_dp", "stinger_d", "stinger_len", "calib", "pulse_amp", "egt_flange",
}


def upgrade_params(params, version=DATA_VERSION):
    """Converte i progetti delle versioni precedenti al formato 9.
    - versioni 1-5 (vecchio modello con geometria & taratura): i campi geometrici vengono scartati,
      egt_flange diventa egt_meas; int_duct aveva gia' il riferimento bordo-alto-luce -> flangia.
    - versione 8 (riscrittura intermedia): int_duct era la distanza completa pistone -> flangia e viene
      convertita sottraendo l'altezza della luce (calcolata da corsa, biella e fasatura del progetto).
    - versioni 6, 7: mai esistite nei file di progetto."""
    if not isinstance(params, dict):
        raise InputError("I parametri devono essere un oggetto JSON.")
    if type(version) is not int or version not in (1, 2, 3, 4, 5, 8, 9):
        raise InputError(f"Versione progetto non supportata: {version!r}.")
    params = dict(params)
    if version == 9:
        return params
    unknown = set(params) - set(DEFAULTS) - _RETIRED_KEYS
    if unknown:
        raise InputError("Parametri sconosciuti nel progetto precedente: " + ", ".join(sorted(unknown)))
    out = {key: value for key, value in params.items() if key in DEFAULTS}
    if "egt_meas" not in out and "egt_flange" in params:
        value = params["egt_flange"]
        out["egt_meas"] = "" if value is None or str(value).strip().lower() in ("", "auto") else value
    if version == 8:
        out["comp_ratio"] = out.get("comp_ratio", SPEC_BY_KEY["comp_ratio"].default)
        try:
            stroke = float(str(out["stroke"]).replace(",", "."))
            rod = float(str(out["rod_len"]).replace(",", "."))
            ex_dur = float(str(out["ex_dur"]).replace(",", "."))
            full = float(str(out["int_duct"]).replace(",", "."))
        except (KeyError, TypeError, ValueError):
            raise InputError("Progetto versione 8: misure incomplete per convertire la distanza "
                             "pistone-flangia nel nuovo riferimento (bordo alto luce -> flangia).") from None
        h_port = stroke - piston_x(180.0 - ex_dur / 2.0, stroke, rod)
        converted = full - h_port
        if converted < 0:
            raise InputError("Progetto versione 8: la distanza pistone-flangia salvata e' minore dell'altezza "
                             "della luce: misura incoerente, rimisurare il condotto interno.")
        out["int_duct"] = round(converted, 3)
    return out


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
    n = max(1, int(math.ceil(length / STEP_MM)))
    ds = length / n
    for i in range(n):
        frac = (i + 0.5) / n
        d = d1 + (d2 - d1) * frac
        gam = exhaust_gamma(t_k)
        a = math.sqrt(gam * R_EXH * t_k) * (1.0 - WAVE_LAG)
        area = math.pi * (d * 1e-3) ** 2 / 4.0
        u = min(0.5 * a, u_mult * mdot * R_EXH * t_k / (p_pipe * area))
        fa = (gam + 1.0) / (2.0 * gam) * amp / d
        t_s += ds * 1e-3 * (1.0 / (a * (1.0 + fa) + u) + 1.0 / (a * (1.0 + ret * fa) - u))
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
    """Posizione (mm dalla finestra di scarico) alla quale il tempo di andata/ritorno vale t_target.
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
    l_baffle = min(max(g["baffle_len"], rise / (2.0 * _tan_side(BAFFLE_MAX))),
                   rise / (2.0 * _tan_side(BAFFLE_MIN)))
    cones.append({"name": "Belly", "d1": g["belly_d"], "d2": g["belly_d"], "len": l_belly})
    cones.append({"name": "Baffle", "d1": g["belly_d"], "d2": stinger_d, "len": l_baffle})
    cones.append({"name": "Stinger", "d1": stinger_d, "d2": stinger_d, "len": stinger_d * g["st_len_mult"]})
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
        return 5.0e5
    return _bisect(lambda dp: orifice_flux_pulsed(dp, t0) * area_m2 - mdot, 1.0, 5.0e5, iters=40)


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
    if guess is not None and guess > 30.0:
        lo, hi = guess - 15.0, guess + 15.0
        f_lo = func(lo)
        if f_lo < 0:
            f_hi = func(hi)
            if f_hi >= 0:
                return _root(func, lo, hi, f_lo, f_hi, tol=0.05)
    f0 = func(0.0)
    if f0 >= 0:
        return None
    lo, hi = 0.0, start_hi
    f_hi = func(hi)
    while f_hi < 0:
        lo, f0 = hi, f_hi
        hi *= 2.0
        if hi > limit:
            return None
        f_hi = func(hi)
    return _root(func, lo, hi, f0, f_hi, tol=0.05)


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
    Calcola la geometria dell'espansione: tutto automatico, nessun override geometrico.
    params: dict {chiave: valore} (stringhe o numeri). Ritorna il dict del progetto
    (formato JSON usato dallo Studio Sagome 2D) con 'derived', 'timing', 'warnings', 'profile'.
    Solleva InputError se i dati non sono validi o la geometria non e' realizzabile.
    """
    if not isinstance(params, dict):
        raise InputError("I parametri devono essere un oggetto JSON.")
    unknown = set(params) - set(DEFAULTS)
    if unknown:
        raise InputError("Parametri non supportati: " + ", ".join(sorted(unknown)))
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
    port_width_ovr = _num(params, "port_width", 1, 400, optional=True)
    target_rpm = _num(params, "target_rpm", 2000, 30000)
    flange_d = _num(params, "flange_d", 8, 150)
    int_duct = _num(params, "int_duct", 0, 300)
    squish = _num(params, "squish", 0.05, 10)
    amb_c = _num(params, "ambient_t", -30, 60)
    dr_ovr = _num(params, "dr", 0.4, 1.4, optional=True)
    egt_meas = _num(params, "egt_meas", 200, 1100, optional=True)
    egt_meas2 = _num(params, "egt_meas2", 80, 1000, optional=True)
    egt_meas2_pos = _num(params, "egt_meas2_pos", 10, 3000, optional=True)

    belly_pct = _num(params, "belly_pct", 60, 140, optional=True) or 100.0
    baffle_pct = _num(params, "baffle_pct", 60, 140, optional=True) or 100.0
    mode = _choice(params, "mode", MODES)
    character = _choice(params, "character", CHARACTERS)
    silencer = _choice(params, "silencer", SILENCERS)
    crank = _choice(params, "crank_comp", CRANKS)
    mat = _choice(params, "material", MATERIALS)
    cooling = _choice(params, "cooling", COOLINGS)
    piston = _choice(params, "piston", PISTONS)

    if tr_dur >= ex_dur:
        raise InputError("La fasatura dei travasi deve essere minore di quella di scarico.")
    if rod_len < stroke * 0.9:
        raise InputError("L'interasse biella e' troppo corto rispetto alla corsa.")
    if (egt_meas2 is not None or egt_meas2_pos is not None) and egt_meas is None:
        raise InputError("La seconda sonda richiede anche l'EGT misurata in flangia.")
    if egt_meas2_pos is not None and egt_meas2 is None:
        raise InputError("La posizione della seconda sonda richiede anche la sua temperatura misurata.")

    md = MODE_DATA[mode]
    ch = CHAR_DATA[character]
    ck = CRANK_DATA["Bassa" if "Bassa" in crank else ("Alta" if "Alta" in crank else "Media")]
    sil_k = SILENCER_K["Nessuno" if "Nessuno" in silencer else ("Strada" if "Strada" in silencer else "Race")]

    # ---------------- geometria cilindro e luci ----------------
    bore = math.sqrt(4.0 * cc * 1000.0 / (math.pi * stroke))
    a_piston = math.pi * bore * bore / 4.0
    x_eo = piston_x(180.0 - ex_dur / 2.0, stroke, rod_len)     # mm dal PMS al bordo alto della luce
    h_port = stroke - x_eo
    if h_port < 2.0:
        raise InputError("Fasatura di scarico troppo bassa: la luce risulta quasi inesistente.")
    w_port = port_width_ovr if port_width_ovr is not None else ex_area / h_port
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
           "u_mult": 360.0 / ex_dur, "amp": PULSE_AMP * flange_d, "ret": 1.0}

    rpm_eff = target_rpm * (1.0 + md["rpm_off"])
    suction_frac = md["suction_frac"] + ch["suction_delta"]
    t_scale = 1.0 / (6.0 * rpm_eff)                           # s per grado al regime di accordo
    t_ex = ex_dur * t_scale
    emit = EMIT_FRAC * blowdown                               # gradi tra apertura e partenza del picco
    t_plug = (ex_dur - emit) * t_scale                        # tempo di volo disponibile per il controcono
    t_suc = (suction_frac * ex_dur - emit) * t_scale

    t_flange_k = egt + 273.15
    pk_port = 2.0 * (h_port + w_port) / (math.pi * d_port)

    def port_temp():
        """Temperatura alla luce, ricostruita all'indietro lungo il condotto nel cilindro."""
        decay = sum(cooling_rate(d_port + (flange_d - d_port) * (i + 0.5) / 50.0, t_flange_k, env,
                                 pk_port + (1.0 - pk_port) * (i + 0.5) / 50.0)
                    * int_duct / 50.0 for i in range(50))
        return t_amb + (t_flange_k - t_amb) * math.exp(decay)

    # ---------------- parametri geometrici (tutti automatici) ----------------
    # scala delle lunghezze: lunghezza d'onda (forma di Jennings)
    l_jennings = ex_dur * JENNINGS_K / rpm_eff
    l_scale = l_jennings
    hdr_angle = md["hdr_angle"]
    baf_len_auto = (md["baf_frac"] + ch["baf_frac_d"]) * l_scale * baffle_pct / 100.0
    d_ref = math.sqrt(4.0 * 1.12 * ex_area / math.pi)         # flangia "ideale" per quest'area luce
    # La pancia ha due limiti fisici: la portata della luce (Bell: il diffusore deve arrivare a ~2,5 x Ø luce,
    # le pipe moderne di piu') e l'ingombro intorno al cilindro. Vince il piu' piccolo dei due.
    belly_flow = d_ref * (md["belly_ratio"] + ch["belly_delta"]) * ck["belly_mult"]
    belly_room = BELLY_BORE_MAX * bore
    belly_d = min(belly_flow, belly_room)
    if belly_d < 1.8 * flange_d:
        raise InputError("Pancia troppo piccola: con queste misure il diametro automatico risulterebbe "
                         f"{belly_d:.1f} mm, meno di 1,8 volte la flangia ({flange_d:g} mm). "
                         "Controlla area luce, flangia o regime.")
    g = {
        "d_port": d_port, "flange_d": flange_d, "int_duct": int_duct, "belly_d": belly_d,
        "leg_piston": int_duct,   # finestra sulla canna -> flangia
        "hdr_angle": hdr_angle, "baffle_len": baf_len_auto,
        "pk_duct": pk_port,
        "st_len_mult": md["st_len"],
    }
    lh_min = 1.5 * flange_d
    lb_min = max(40.0, 0.5 * belly_d)
    lb_target = max(lb_min, (md["belly_frac"] + ch["belly_frac_d"]) * l_scale * belly_pct / 100.0)
    a_flange_area = math.pi * flange_d ** 2 / 4.0
    st_ratio = md["st_ratio"] + ch["st_d"]
    st_base = 0.5 * (flange_d + d_ref)
    st_min, st_max = 0.25 * a_flange_area, 0.55 * a_flange_area

    def st_loss(d_mm, t_k):
        """Silenziatore + attrito Darcy (Haaland) del condotto di spillo, in serie all'efflusso."""
        re = max(4000.0, 4.0 * mdot / (math.pi * d_mm * 1e-3 * gas_props(t_k)[0]))
        f = (-1.8 * math.log10(6.9 / re)) ** -2
        return math.sqrt(sil_k ** 2 + CD_STINGER ** 2 * f * md["st_len"])

    def stinger_orifice(dp_bar_target, t_k):
        area = mdot / orifice_flux_pulsed(dp_bar_target * 1e5, t_k) * 1e6
        area *= st_loss(math.sqrt(4.0 * area / math.pi), t_k)
        clamped = not st_min <= area <= st_max
        area = min(max(area, st_min), st_max)
        return math.sqrt(4.0 * area / math.pi), "area" if clamped else False

    def dp_of(st_d, t_k):
        return orifice_dp(mdot, t_k, math.pi * st_d ** 2 / 4.0 * 1e-6 / st_loss(st_d, t_k))

    def stinger_for(t_k):
        """Spillo risolto dalla portata e dalla temperatura, per la contropressione del preset:
        segue con continuita' ogni variazione dei dati."""
        return stinger_orifice(md["dp"], t_k)

    stinger_d, st_clamped = stinger_for(STINGER_T0_K)
    env["p_pipe"] = P_AMB + dp_of(stinger_d, STINGER_T0_K)
    if stinger_d >= 0.6 * belly_d:
        raise InputError("Spillo troppo grande rispetto alla pancia: flangia o regime incoerenti "
                         "con l'area luce impostata.")

    def hdr_end_d(lh):
        return flange_d + 2.0 * lh * _tan_side(hdr_angle)

    hint = {}

    def solve(lb, st_d, t_port_k, lh_fix=None):
        """Con la pancia lunga lb: collettore dal ritorno della depressione (o fissato a lh_fix), diffusore
        dal ritorno del controcone. L'angolo del diffusore viene di conseguenza."""
        env_s, env_p = dict(env, ret=-1.0), dict(env, ret=1.0)

        def diff_len_for(lh):
            def f_plug(ld):
                cones = build_pipe(g, lh, lb, ld, st_d)
                return march_path(cones, t_port_k, env_p, baffle_refl_pos(cones))[1] - t_plug
            ld = _solve_monotonic(f_plug, guess=hint.get("ld"))
            if ld is not None:
                hint["ld"] = ld
            return ld

        if lh_fix is not None:
            return lh_fix, diff_len_for(lh_fix), False

        def f_header(lh):
            if hdr_end_d(lh) >= 0.8 * belly_d:
                return t_suc
            ld = diff_len_for(lh)
            if ld is None:
                return t_suc
            cones = build_pipe(g, lh, lb, ld, st_d)
            return march_path(cones, t_port_k, env_s, diffuser_refl_pos(cones))[1] - t_suc

        lh = _solve_monotonic(f_header, guess=hint.get("lh"))
        if lh is not None:
            hint["lh"] = lh
        clamped = lh is None or lh < lh_min
        if clamped:
            lh = lh_min
        return lh, diff_len_for(lh), clamped

    tan_max = _tan_side(MAX_DIFF_ANGLE)

    def margin(lh, ld, tan_lim=tan_max):
        """mm di diffusore oltre il minimo per stare entro l'angolo limite (negativo = troppo ripido)."""
        need = (belly_d - hdr_end_d(lh)) / (2.0 * tan_lim)
        return -need if ld is None else ld - need

    def fit(st_d, t_port_k):
        """Priorita': lunghezza accordata > diffusore entro MAX_DIFF_ANGLE > pancia > sincronismo della
        depressione. Se non ci sta: pancia fino a 0,8 diametri, poi collettore fino al minimo, poi pancia
        fino al minimo assoluto. Ritorna (lh, ld, lb, collettore al minimo, lh ideale se accorciato)."""
        def shrink_belly(lb, floor, lh_fix=None, tan_lim=tan_max):
            def m_of(lb_):
                lh_, ld_, cl_ = solve(lb_, st_d, t_port_k, lh_fix)
                return margin(lh_, ld_, tan_lim), (lh_, ld_, lb_, cl_)

            m0, r0 = m_of(lb)
            if m0 >= -0.5:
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
                if -0.5 <= m <= 1.0:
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
                x = lo + m_lo * (hi - lo) / (m_lo - m_hi)
                x = min(max(x, lo + 0.03 * (hi - lo)), hi - 0.03 * (hi - lo))
            hint["lb"] = r_lo[2]
            return r_lo

        lb_soft = min(lb_target, max(lb_min, 0.8 * belly_d))
        res = shrink_belly(lb_target, lb_soft)
        if res is not None:
            return res + (None,)
        lh_suc, _, _ = solve(lb_soft, st_d, t_port_k)
        if lh_suc > lh_min + 0.5:
            def g_cut(lh):
                return -margin(lh, solve(lb_soft, st_d, t_port_k, lh)[1])
            g_lo = g_cut(lh_min)
            if g_lo <= 0.5:
                lh = _root(g_cut, lh_min, lh_suc, g_lo, None, tol=0.2) if g_lo < 0 else lh_min
                return lh, solve(lb_soft, st_d, t_port_k, lh)[1], lb_soft, False, lh_suc
        res = shrink_belly(lb_soft, lb_min, lh_min)
        if res is None:
            res = shrink_belly(lb_soft, lb_min, lh_min, _tan_side(MAX_DIFF_ANGLE_HARD))
        if res is not None:
            return res[:3] + (False, lh_suc)
        raise InputError(
            "L'espansione non ci sta nella lunghezza accordata: anche con collettore e pancia al minimo "
            f"({lh_min:.0f} e {lb_min:.0f} mm) il diffusore verrebbe piu' ripido di {MAX_DIFF_ANGLE_HARD:.0f}\u00b0"
            "/lato. Il regime e' troppo alto per questa fasatura/flangia: abbassa il regime target, il diametro "
            "flangia o il condotto interno.")

    def design():
        st_d = stinger_d
        t_port_k = port_temp()
        for _ in range(8):
            lh, ld, lb, hdr_clamped, lh_suc = fit(st_d, t_port_k)
            cones = build_pipe(g, lh, lb, ld, st_d)
            t_st = march_path(cones, t_port_k, env, _pos_after(cones, "Baffle"))[0]
            new_d, new_clamped = stinger_for(t_st)
            new_p = P_AMB + dp_of(new_d, t_st)
            converged = abs(new_d - st_d) < 0.01 and abs(new_p - env["p_pipe"]) < 100.0
            st_d = new_d
            env["p_pipe"] = new_p
            if converged:
                break
        state.update(st_clamped=new_clamped, l_diff=ld, stinger_d=st_d, lh_suc=lh_suc)
        return t_port_k, lh, lb, hdr_clamped

    state = {"st_clamped": st_clamped}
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
                return target_k - march_path(cones, port_temp(), env, pos2)[0]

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
        raise InputError("Spillo troppo grande rispetto alla pancia: flangia o regime incoerenti "
                         "con l'area luce impostata.")
    cones = build_pipe(g, lh, lb, l_diff_fit, stinger_d)

    # ---------------- passata finale: profilo termico per sezione ----------------
    samples = [(0.0, cones[0]["d1"], t_port_k)]
    t_k, t_s, x = t_port_k, 0.0, 0.0
    sections = []
    for c in cones:
        t_in = t_k
        t_k, t_s = march_cone(t_k, t_s, c["d1"], c["d2"], c["len"], env, samples, x, pk1=c.get("pk", 1.0))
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
    x_ds = _pos_after(cones, "Header")
    x_dref = diffuser_refl_pos(cones)
    x_be = _pos_after(cones, "Diffuser C")
    x_bend = _pos_after(cones, "Belly")
    x_mid = baffle_mid_pos(cones)
    x_refl = baffle_refl_pos(cones)
    x_end = _pos_after(cones, "Baffle")
    env_s, env_p = dict(env, ret=-1.0), dict(env, ret=1.0)
    ts = march_times(cones, t_port_k, env_s, [x_ds, x_dref, x_be])
    tp = march_times(cones, t_port_k, env_p, [x_bend, x_mid, x_refl, x_end])

    def arr(t_fly, rpm):
        return emit + t_fly * 6.0 * rpm

    def rpm_at(t_fly, angle):
        return (angle - emit) / (6.0 * t_fly)

    sa = [arr(v, target_rpm) for v in ts]
    pa = [arr(v, target_rpm) for v in tp]
    timing = {
        "eo": 0.0, "to": blowdown, "bdc": ex_dur / 2.0, "tc": ex_dur - blowdown, "ec": ex_dur, "emit": emit,
        "rpm": target_rpm, "rpm_tuned": rpm_at(tp[2], ex_dur),
        "suction_start": sa[0], "suction_mid": sa[1], "suction_end": sa[2],
        "plug_start": pa[0], "plug_geo_mid": pa[1], "plug_mid": pa[2], "plug_end": pa[3],
    }

    # ---------------- banda di utilizzo (fuori dal regime di progetto) ----------------
    t_ps, t_pm, t_pe = tp[0], tp[2], tp[3]
    band = {
        "rpm_peak": rpm_at(t_pm, ex_dur),
        "rpm_lo": rpm_at(t_pm + 0.5 * (t_pe - t_pm), ex_dur),
        "rpm_hi": rpm_at(t_pm - 0.5 * (t_pm - t_ps), ex_dur),
        "rpm_suction_lo": rpm_at(ts[2], ex_dur / 2.0),
    }
    f_lo = min(BAND_FACTORS[0], math.floor(min(band["rpm_lo"], band["rpm_suction_lo"]) / target_rpm * 20.0 - 0.5) / 20.0)
    f_hi = max(BAND_FACTORS[-1], math.ceil(band["rpm_hi"] / target_rpm * 20.0 + 0.5) / 20.0)
    rows = []
    for k in range(int(round((max(0.3, f_hi) - max(0.3, f_lo)) * 20.0)) + 1):
        f = max(0.3, f_lo) + k * 0.05
        n = target_rpm * f
        envf = dict(env, mdot=mdot * f)
        sn = [arr(v, n) for v in march_times(cones, t_port_k, dict(envf, ret=-1.0), [x_ds, x_be])]
        pn = [arr(v, n) for v in march_times(cones, t_port_k, dict(envf, ret=1.0), [x_bend, x_refl, x_end])]
        rows.append({
            "rpm": n, "factor": f, "suction_start": sn[0], "suction_end": sn[1],
            "plug_start": pn[0], "plug_mid": pn[1], "plug_end": pn[2],
            "index": _plug_index(ex_dur, pn[0], pn[1], pn[2]),
            "suction_ok": sn[0] <= ex_dur / 2.0 <= sn[1],
        })
    band["rows"] = rows

    # ---------------- grandezze derivate ----------------
    tuned_len = x_refl
    l_build = tuned_len - int_duct                  # quello che tagli in officina, dalla flangia in poi
    if l_build < 150.0:
        raise InputError(f"Lunghezza costruttiva troppo corta ({l_build:.0f} mm): controlla regime, fasatura "
                         "e condotto interno.")
    stage_angles = [sec[n]["angle"] for n in STAGE_NAMES]
    l_diff = sum(sec[n]["len"] for n in STAGE_NAMES)
    d_hend = sec["Header"]["d2"]
    diff_mean = section_angle(d_hend, belly_d, l_diff)
    area_ratio = (belly_d / flange_d) ** 2
    t_st_k = sec["Stinger"]["temp_in_c"] + 273.15
    a_st = math.pi * stinger_d ** 2 / 4.0 * 1e-6
    mach_st = mdot * R_EXH * t_st_k / (env["p_pipe"] * a_st) / sound_speed(t_st_k)
    dp_bar = (env["p_pipe"] - P_AMB) / 1e5
    vol_mm3 = sum(frustum_volume(s["d1"], s["d2"], s["len"]) for s in sections if s["name"] != "Stinger")
    vol_tot_mm3 = vol_mm3 + frustum_volume(stinger_d, stinger_d, sec["Stinger"]["len"])
    l_const_t = position_for_time(cones, t_flange_k, dict(env_p, heat_mult=0.0), t_plug, stinger_d)
    r_fp = a_flange_area / ex_area
    a_wave = 2.0 * x_refl * 1e-3 / t_plug
    jennings_pct = (x_mid / l_jennings - 1.0) * 100.0
    # stessa onda espressa come Jennings: dall'apertura della luce al centro del controcono, senza ritardo
    a_jen_eq = 2.0 * JENNINGS_K * 6.0 / 1000.0 * x_mid / l_jennings
    # scomposizione della differenza (centro controcono) rispetto a Jennings
    x_nodelay = x_refl * t_ex / t_plug
    # stessa scala di tempo con il gas isotermo alla temperatura di flangia: separa il raffreddamento
    # lungo il tubo dalla semplice temperatura dei gas (che e' quella che sposta l'accordo fra 50 e 250 cc)
    x_const_t = l_const_t * t_ex / t_plug if l_const_t is not None else None
    jen_parts = {
        "gas": (x_const_t - l_jennings) if x_const_t is not None else None,
        "cool": x_nodelay - x_const_t if x_const_t is not None else None,
        "delay": x_refl - x_nodelay,
        "centroid": x_mid - x_refl,
    }

    derived = {
        "bore": bore, "piston_area": a_piston, "piston_speed": piston_speed, "x_eo": x_eo,
        "port_height": h_port, "port_width": w_port, "port_width_ratio": w_port / bore,
        "d_port_eq": d_port, "blowdown": blowdown, "cr_eff": cr_eff, "v_clear": v_clear,
        "egt": egt, "egt_auto": egt_auto, "egt_estimated": egt_estimated,
        "egt_port": t_port_k - 273.15, "egt_stinger": sec["Stinger"]["temp_in_c"],
        "egt_end": sec["Stinger"]["temp_out_c"], "a_flange": sound_speed(t_flange_k),
        "a_mean": a_wave, "a_jennings": 2.0 * JENNINGS_K * 6.0 / 1000.0, "a_jennings_eq": a_jen_eq,
        "pulse_amp": PULSE_AMP, "flange_d": flange_d,
        "t_ex_ms": t_ex * 1000.0, "t_fly_ms": t_plug * 1000.0, "emit_deg": emit, "mdot_gs": mdot * 1000.0,
        "dr": dr, "dr_auto": dr_auto, "dr_estimated": dr_ovr is None,
        "rpm_eff": rpm_eff, "rpm_off_pct": md["rpm_off"] * 100.0, "suction_frac": suction_frac,
        "l_tuned": tuned_len, "l_mid": x_mid, "l_refl": x_refl, "refl_offset": x_refl - x_mid, "l_build": l_build,
        "int_duct": int_duct, "leg_piston": g["leg_piston"], "tuned_len_const_t": l_const_t,
        "l_jennings": l_jennings, "jennings_pct": jennings_pct, "jennings_parts": jen_parts,
        "header_len": sec["Header"]["len"], "header_angle": hdr_angle, "d_header_end": d_hend,
        "diff_len": l_diff, "diff_angle": diff_mean, "stage_angles": stage_angles,
        "belly_d": belly_d, "belly_len": sec["Belly"]["len"],
        "belly_flow": belly_flow, "belly_room": belly_room,
        "header_clamped": header_clamped, "header_len_suction": state["lh_suc"],
        "belly_area_ratio": area_ratio,
        "baffle_angle": baf_angle, "baffle_len": sec["Baffle"]["len"],
        "stinger_d": stinger_d, "stinger_len": sec["Stinger"]["len"],
        "stinger_area_ratio": (math.pi * stinger_d ** 2 / 4.0) / a_flange_area, "stinger_mach": mach_st,
        "stinger_jet_mach": jet_mach(env["p_pipe"], t_st_k), "stinger_clamped": st_clamped,
        "pipe_dp": dp_bar, "stinger_ratio_auto": st_ratio,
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
    add("warn", "Modello empirico di prima approssimazione NON validato al banco: i preset di utilizzo/caratere, "
                "la stima EGT, il ritardo d'onda e l'ampiezza dell'impulso sono costanti documentate ricavate "
                "dalla letteratura (Bell, Jennings), non misure sul tuo motore.")
    if not egt_estimated:
        add("info", f"EGT flangia misurata {egt:.0f} \u00b0C (la stima sarebbe {egt_auto:.0f} \u00b0C).")
    else:
        add("info", f"EGT flangia stimata {egt:.0f} \u00b0C (empirica: fasatura, compressione, velocita' pistone "
                    f"{piston_speed:.1f} m/s, alesaggio, DR). Con una misura reale in flangia il calcolo migliora.")
    add("info", f"Portata gas {mdot * 1000:.1f} g/s con rapporto di erogazione {dr:.2f} "
                + ("(stimato da tipologia e carter: se lo conosci impostalo)." if dr_ovr is None else "(impostato)."))
    const_txt = (f"a temperatura costante (= EGT flangia) la riflessione sarebbe a {l_const_t:.0f} mm "
                 f"({l_const_t - x_refl:+.0f} mm dovuti al solo raffreddamento)" if l_const_t is not None else
                 "a temperatura costante la riflessione cadrebbe oltre il tubo")
    add("info", f"Temperatura gas: luce {derived['egt_port']:.0f} \u00b0C \u2192 flangia {egt:.0f} \u00b0C \u2192 "
                f"spillo {derived['egt_stinger']:.0f} \u00b0C; {const_txt}.")
    if heat_calibrated:
        m = env["heat_mult"]
        lvl = "warn" if not 0.4 <= m <= 2.5 else "ok"
        add(lvl, f"Raffreddamento tarato sulla 2\u00aa sonda ({egt_meas2:.0f} \u00b0C a "
                 f"{pos2 - g['leg_piston']:.0f} mm dalla flangia): coefficiente \u00d7{m:.2f} rispetto al modello"
                 + (". Molto lontano dal modello: verifica sonda e posizione." if lvl == "warn" else ".")
                 + " Una sola sonda tara un solo coefficiente globale: non distingue convezione interna, "
                   "esterna e irraggiamento.")
        if not heat_converged:
            add("warn", "La taratura del raffreddamento non e' arrivata a convergenza (la lunghezza accordata e la "
                        "temperatura si influenzano a vicenda): il risultato e' indicativo, ricontrolla la posizione "
                        "della 2\u00aa sonda.")
    else:
        add("info", "Raffreddamento da modello fisico (convezione interna pulsante + aria esterna + irraggiamento), "
                    "non tarato: con una 2\u00aa sonda di temperatura il profilo termico diventa reale.")

    if 1.0 <= r_fp <= 1.25:
        add("ok", f"Flangia/luce: rapporto aree {r_fp:.2f} (ideale 1.0-1.25).")
    elif 0.9 <= r_fp <= 1.4:
        add("info", f"Flangia/luce: rapporto aree {r_fp:.2f}, accettabile ma fuori dall'ideale 1.0-1.25.")
    elif r_fp < 0.9:
        add("warn", f"Flangia piccola: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Strozza lo scarico.")
    else:
        add("warn", f"Flangia molto grande: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). "
                    "Riduce l'intensita' dell'onda.")

    pw = derived["port_width_ratio"]
    if pw > 0.72:
        add("warn", f"Luce di scarico larga {w_port:.1f} mm = {pw * 100:.0f}% dell'alesaggio ({bore:.1f} mm): "
                    "oltre ~70% e' difficile da realizzare. Controlla area e fasatura.")
    else:
        add("ok", f"Luce scarico: {h_port:.1f} mm di altezza x {w_port:.1f} mm di larghezza "
                  f"({pw * 100:.0f}% dell'alesaggio).")

    if blowdown < 20 or blowdown > 45:
        add("warn", f"Blowdown di {blowdown:.0f}\u00b0 fuori dal campo tipico (25-40\u00b0).")
    else:
        add("ok", f"Blowdown {blowdown:.0f}\u00b0 nel campo tipico.")

    if piston_speed > 22.0:
        add("warn", f"Velocita' media pistone {piston_speed:.1f} m/s: oltre i limiti tipici (20-22 m/s).")

    stg = ", ".join(f"{a:.1f}" for a in stage_angles)
    diff_txt = (f"Diffusore risultante: {diff_mean:.1f}\u00b0/lato medio (da \u00d8{d_hend:.1f} a "
                f"\u00d8{belly_d:.1f} mm in {l_diff:.0f} mm), coni a {stg}\u00b0/lato.")
    if diff_mean > MAX_DIFF_ANGLE + 0.05:
        add("warn", diff_txt + f" Oltre il limite di {MAX_DIFF_ANGLE:.0f}\u00b0/lato anche con collettore e pancia "
                               "al minimo: rischio di distacco del flusso e depressione meno efficace. Il regime e' "
                               "troppo alto per questa flangia: riduci regime o diametro flangia.")
    elif diff_mean > 8.5:
        add("info", diff_txt + " Piuttosto ripido: depressione forte ma piu' breve. Per addolcirlo scegli un "
                               "carattere 'Tiro Ai Medi' o abbassa il regime.")
    elif diff_mean < 4.0:
        add("info", diff_txt + " Molto dolce: depressione larga ma meno intensa. Per aprirlo scegli 'Allungo "
                               "Estremo' o alza il regime.")
    else:
        add("ok", diff_txt)
    if lb < lb_target - 1.0:
        add("warn", f"Pancia accorciata da {lb_target:.0f} a {lb:.0f} mm: con la lunghezza proporzionale il "
                    f"diffusore sarebbe venuto piu' ripido di {MAX_DIFF_ANGLE:.0f}\u00b0/lato. La lunghezza "
                    "accordata e' corta per questo \u00d8 pancia: riduci il regime o il diametro flangia.")
    if MAX_STAGE_ANGLE - 0.05 <= stage_angles[-1] and diff_mean <= MAX_DIFF_ANGLE + 0.05:
        add("info", f"Progressione del diffusore appiattita: l'ultimo cono e' stato limitato a "
                    f"{stage_angles[-1]:.1f}\u00b0/lato (oltre ~{MAX_STAGE_ANGLE:.0f}\u00b0 il flusso tende a "
                    "staccarsi dalla parete).")
    if header_clamped:
        add("warn", f"Collettore bloccato al minimo costruttivo ({lh_min:.0f} mm): per far tornare la depressione "
                    f"al {suction_frac * 100:.0f}% della fase di scarico il collettore dovrebbe essere piu' corto. "
                    "Il diffusore e' molto lungo: scegli un carattere piu' allungato o abbassa il regime.")
    lh_suc = state["lh_suc"]
    if lh_suc is not None:
        add("warn", f"Collettore accorciato da {lh_suc:.0f} a {sec['Header']['len']:.0f} mm (e pancia a "
                    f"{lb:.0f} mm) per tenere il diffusore entro {MAX_DIFF_ANGLE:.0f}\u00b0/lato: la depressione "
                    "torna un po' prima del PMI. Il regime e' alto per questa flangia/pancia: riduci il diametro "
                    "flangia o il regime.")
    b_ratio = baf_angle / diff_mean if diff_mean > 0 else 0.0
    if abs(sec["Baffle"]["len"] - baf_len_auto) > 1.0:
        add("warn", f"Controcono portato a {sec['Baffle']['len']:.0f} mm (in proporzione sarebbe "
                    f"{baf_len_auto:.0f} mm) per restare fra {BAFFLE_MIN:.0f} e {BAFFLE_MAX:.0f}\u00b0/lato: "
                    "pancia e spillo sono "
                    + ("molto vicini di diametro." if sec["Baffle"]["len"] < baf_len_auto else
                       "molto diversi per questa lunghezza d'onda: riduci il regime."))
    if 1.4 <= b_ratio <= 2.8:
        add("ok", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore (tipico 1.5-2.5).")
    else:
        add("info", f"Controcono {baf_angle:.1f}\u00b0/lato = {b_ratio:.1f} volte il diffusore: di solito 1.5-2.5 "
                    "volte. Piu' ripido = picco piu' forte ma banda piu' stretta.")

    if 5.0 <= area_ratio <= 15.0:
        add("ok", f"Rapporto aree pancia/flangia {area_ratio:.1f} (Bell classico 5-8, pipe moderne 8-15).")
    else:
        add("warn", f"Rapporto aree pancia/flangia {area_ratio:.1f} fuori dal campo 5-15 "
                    "(Bell classico 5-8, pipe moderne 8-15).")
    if belly_room < belly_flow:
        add("warn", f"Pancia limitata a \u00d8{belly_d:.1f} mm = {BELLY_BORE_MAX:.2f} x alesaggio "
                    f"({bore:.1f} mm): la portata della luce (\u00d8{d_port:.1f} mm, {ex_area:.0f} mm\u00b2) ne "
                    f"chiederebbe \u00d8{belly_flow:.1f} e un tubo cosi' non sta intorno a questo cilindro. "
                    "E' il caso dei 50 con la luce larga 2/3 dell'alesaggio e dei 125 con la luce grande: il "
                    "diffusore viene meno progressivo e il controcono piu' ripido a parita' di lunghezza "
                    "accordata. Bell lo dice chiaro: 'si deve accontentarsi di una camera meno che perfetta'.")
    vol_ratio = derived["volume_ratio"]
    if not 18.0 <= vol_ratio <= 34.0:
        motivo = ("tubo troppo grande per il motore: l'onda si smorza e il gas caldo che ricircola "
                  "rallenta il riempimento." if vol_ratio > 34.0 else
                  "poco volume di espansione: la banda si stringe.")
        add("warn" if not 14.0 <= vol_ratio <= 42.0 else "info",
            f"Volume {derived['volume_l']:.2f} L = {vol_ratio:.0f} x cilindrata, fuori dal campo 18-34 x: "
            + motivo)

    st_how = f"calcolato per {md['dp']:.2f} bar"
    add("info", f"Spillo \u00d8{stinger_d:.1f} mm = {stinger_d / flange_d:.2f} \u00d7 \u00d8 flangia ({st_how}): "
                f"contropressione media risultante {dp_bar:.3f} bar (orifizio Cd {CD_STINGER:g} con pulsazione "
                f"\u00b1{PULSE_DP * 100:.0f}%, stima), Mach medio {mach_st:.2f}, Mach del getto "
                f"{derived['stinger_jet_mach']:.2f}.")
    if st_clamped == "area":
        add("warn", f"Lo spillo calcolato usciva dai limiti (25-55% dell'area flangia) ed e' stato limitato: "
                    f"la contropressione reale e' {dp_bar:.3f} bar.")
    elif st_clamped in ("dp_hi", "dp_lo"):
        d_ratio = st_ratio * st_base
        add("warn", f"Con lo spillo in proporzione (\u00d8{d_ratio:.1f} mm) la contropressione sarebbe "
                    + ("troppo alta" if st_clamped == "dp_hi" else "troppo bassa")
                    + f" per la portata di gas di questo motore ({mdot * 1000:.1f} g/s): spillo portato a "
                      f"\u00d8{stinger_d:.1f} mm per restare a {dp_bar:.2f} bar. Probabilmente la flangia e' "
                    + ("piccola" if st_clamped == "dp_hi" else "grande") + " per questo regime.")
    if dp_bar > DP_HIGH:
        add("warn", f"Contropressione {dp_bar:.2f} bar molto alta per la portata di gas di questo motore: rischio "
                    "di surriscaldamento del pistone.")
    elif dp_bar < DP_LOW:
        add("warn", f"Contropressione {dp_bar:.3f} bar bassa: spillo grande per questa portata, onda di ritorno "
                    "del controcono debole.")

    add("info", f"Lunghezza accordata = punto di riflessione effettivo del controcono, a {x_refl:.0f} mm dal cielo "
                f"del pistone ({g['leg_piston']:.0f} dei quali dentro il cilindro, quindi {l_build:.0f} mm dalla "
                f"flangia): {x_refl - x_mid:.0f} mm oltre il centro geometrico ({x_mid:.0f} mm), perche' il cono "
                "riflette di piu' dove si stringe. Il modello usa il baricentro di riflessione del "
                "controcono; Bell e Jennings usano il centro geometrico dello stesso cono: per questo "
                "la lunghezza nominale puo' differire di qualche decina di mm senza essere sbagliata.")
    jp = jen_parts
    parts_txt = ""
    if jp["gas"] is not None:
        parts_txt = (f"Scomposizione della differenza: gas a {t_flange_k - 273.15:.0f}\u00b0C e onda di ampiezza "
                     f"{PULSE_AMP:g}, invece del suo 510 m/s (= ~450 \u00b0C) \u2192 {jp['gas']:+.0f} mm; "
                     f"raffreddamento lungo il tubo ({t_flange_k - 273.15:.0f} \u2192 "
                     f"{sec['Stinger']['temp_in_c']:.0f}\u00b0C) \u2192 {jp['cool']:+.0f} mm; ")
    add("info", f"Velocita' dell'onda: {a_wave:.0f} m/s e' quella EFFETTIVA (fronte fisico "
                f"{a_wave / (1.0 - WAVE_LAG):.0f} m/s rallentata del {WAVE_LAG * 100:.1f}% per tenere conto che "
                "il picco arriva prima della parte dell'impulso che fa il lavoro utile). Misurata come fa Jennings "
                f"(dall'apertura della luce al centro del controcono) la stessa onda vale {a_jen_eq:.0f} m/s, "
                "contro i suoi 510 m/s.")
    add("info", f"Confronto Bell/Jennings: la sua regola darebbe {l_jennings:.0f} mm fino al centro del "
                f"controcono, qui {x_mid:.0f} mm ({jennings_pct:+.1f}%). " + parts_txt
                + f"il picco di pressione parte {emit:.0f}\u00b0 dopo l'apertura della luce \u2192 "
                  f"{jp['delay']:+.0f} mm; riflessione nel baricentro e non al centro geometrico \u2192 "
                  f"{jp['centroid']:+.0f} mm. La voce che si muove di piu' tra una cilindrata e l'altra e' la "
                  f"temperatura dei gas: \u00b1100 \u00b0C di EGT in flangia vale "
                  f"\u00b1{l_jennings * 0.5 * 100.0 / t_flange_k:.0f} mm di accordo (0,5 x L / T): con una "
                  "termocoppia misurata l'errore cade, con la stima empirica no. Bell e' una regola empirica: "
                  "e' un ordine di grandezza, non una verifica.")

    hdr_coeff = (g["leg_piston"] + sec["Header"]["len"]) / d_port

    def _band(v, lo, hi):
        return "nei ranghi" if lo <= v <= hi else ("sotto" if v < lo else "sopra")

    bs = bell_stinger(cc)
    add("info", "Misure pubblicate (A.G. Bell cap.4, tubi reali quotati in mm) "
                f"\u2192 pancia \u00d8{belly_d:.1f} = {belly_d / d_port:.2f} x \u00d8 luce (Bell 2,2-2,9: "
                f"{_band(belly_d / d_port, 2.2, 2.9)}; lui stesso avvisa che sopra \u00d8110 molti telai non ci "
                "stanno) | collettore {0:.1f} x \u00d8 luce dal pistone (Bell 6,5-8,5: {1}) | diffusore medio "
                "{2:.1f}\u00b0/lato (Bell 6,5-7,5: {3}) | controcono {4:.1f}\u00b0/lato (Bell 9,5-12,0: {5}) | "
                "spillo \u00d8{6:.1f} x {7:.0f} mm (Bell tab.4.6 '{8}' cc: \u00d8{9:.0f}-{10:.0f} su "
                "{11:.0f}-{12:.0f} mm).".format(
                    hdr_coeff, _band(hdr_coeff, 6.5, 8.5), diff_mean, _band(diff_mean, 6.5, 7.5),
                    baf_angle, _band(baf_angle, 9.5, 12.0), stinger_d, sec["Stinger"]["len"], bs[1], bs[2],
                    bs[3], bs[4], bs[5]))

    t = timing
    if t["suction_start"] <= t["bdc"] <= t["suction_end"]:
        add("ok", f"Depressione riflessa da {t['suction_start']:.0f}\u00b0 a {t['suction_end']:.0f}\u00b0: copre "
                  f"il PMI ({t['bdc']:.0f}\u00b0) e aiuta il lavaggio (travasi aperti a {t['to']:.0f}\u00b0).")
    else:
        add("warn", f"La depressione riflessa ({t['suction_start']:.0f}\u00b0-{t['suction_end']:.0f}\u00b0) non "
                    f"copre il PMI ({t['bdc']:.0f}\u00b0): il collettore risulta fuori sincrono a questo regime.")
    lead = t["ec"] - t["plug_mid"]
    if md["rpm_off"] > 0:
        lead_txt = (f"anticipo {lead:.0f}\u00b0 al regime target {target_rpm:.0f} RPM: voluto, perche' per "
                    f"'{mode}' l'espansione e' accordata a {band['rpm_peak']:.0f} RPM (+{md['rpm_off'] * 100:.0f}%)"
                    " e copre l'allungo oltre il picco")
    else:
        lead_txt = f"anticipo {lead:.0f}\u00b0; espansione accordata a {band['rpm_peak']:.0f} RPM"
    add("info", f"Picco di pressione del controcono a {t['plug_mid']:.0f}\u00b0, chiusura scarico a "
                f"{t['ec']:.0f}\u00b0 ({lead_txt}).")
    add("info", f"Banda di accordo dell'onda (indice di sincronismo \u2265 0,5 alla chiusura): "
                f"{band['rpm_lo']:.0f}-{band['rpm_hi']:.0f} RPM. Sotto {band['rpm_suction_lo']:.0f} RPM la "
                "depressione non copre piu' il PMI. E' solo sincronismo d'onda: non considera travasi, "
                "carburazione, accensione ne' risonanze del carter, quindi non e' una curva di potenza.")

    if squish < 0.5:
        add("warn", f"Squish {squish:.2f} mm molto stretto: rischio contatto pistone-testa.")
    elif squish > 1.8:
        add("info", f"Squish {squish:.2f} mm piuttosto aperto (non influenza l'espansione).")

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
        f"Luce scarico: {d['port_height']:.1f} x {d['port_width']:.1f} mm "
        f"({d['port_width_ratio'] * 100:.0f}% alesaggio)",
        f"Compressione effettiva allo scarico: {d['cr_eff']:.2f}:1 | rapporto di erogazione {d['dr']:.2f} "
        f"({'stimato' if d['dr_estimated'] else 'impostato'}) | portata gas {d['mdot_gs']:.1f} g/s "
        f"(aria {p['ambient_t']} \u00b0C)",
        f"EGT: luce {d['egt_port']:.0f} -> flangia {d['egt']:.0f} "
        f"({'stimata' if d['egt_estimated'] else 'misurata'}) -> spillo {d['egt_stinger']:.0f} -> uscita "
        f"{d['egt_end']:.0f} \u00b0C",
        f"Raffreddamento: {'tarato con la 2a sonda' if d['heat_calibrated'] else 'modello fisico non tarato'} "
        f"(coefficiente x{d['heat_mult']:.2f})",
        f"Velocita' del suono in flangia: {d['a_flange']:.0f} m/s | velocita' media dell'onda fino al punto "
        f"di riflessione: {d['a_mean']:.0f} m/s EFFETTIVA (il fronte fisico e' "
        f"{d['a_mean'] / (1.0 - WAVE_LAG):.0f} m/s) = {d['a_jennings_eq']:.0f} m/s nella convenzione di "
        f"Jennings (dall'apertura al centro controcono; lui usa 510 m/s)",
        f"Il picco dell'impulso parte {d['emit_deg']:.0f}\u00b0 dopo l'apertura: tempo di volo disponibile "
        f"{d['t_fly_ms']:.3f} ms su {d['t_ex_ms']:.3f} ms di scarico",
        f"Ampiezza impulso \u0394p/p = {d['pulse_amp']:.2f} (costante empirica del modello) | pancia "
        f"{d['belly_d']:.1f} mm = {d['belly_d'] / d['flange_d']:.2f} x flangia (rapporto aree "
        f"{d['belly_area_ratio']:.1f})",
        f"Contropressione media: {d['pipe_dp']:.3f} bar | regime di accordo: {d['band']['rpm_peak']:.0f} RPM "
        f"(target {p['target_rpm']} + {d['rpm_off_pct']:.0f}%)",
        "",
        "--- GEOMETRIA (\u00d8 INIZIALE -> FINALE | LUNGHEZZA | ANGOLO PER LATO | TEMPERATURA GAS) ---",
    ]
    for s in data["sections"]:
        lines.append(f"{SECTION_LABELS.get(s['name'], s['name']):<19}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | "
                     f"{s['len']:7.2f} mm | {s['angle']:6.2f}\u00b0 | {s['temp_in_c']:4.0f} -> "
                     f"{s['temp_out_c']:4.0f} \u00b0C")
    jp = d["jennings_parts"]
    const_t = (f"{d['tuned_len_const_t']:.1f} mm ({d['tuned_len_const_t'] - d['l_tuned']:+.0f} mm dovuti al "
               "raffreddamento)" if d["tuned_len_const_t"] is not None else "oltre la fine del tubo")
    parts = (f"gas caldo/freddo {jp['gas']:+.0f} / raffreddamento tubo {jp['cool']:+.0f} / "
             if jp["gas"] is not None else "")
    lines += [
        "",
        "--- RIEPILOGO ---",
        f"Lunghezza accordata (finestra scarico -> punto di riflessione del controcono): {d['l_tuned']:.1f} mm",
        f"  di cui {d['leg_piston']:.1f} mm dentro il cilindro (condotto fino alla flangia)",
        f"Lunghezza costruttiva (flangia -> punto di riflessione):                 {d['l_build']:.1f} mm",
        f"Centro geometrico del controcono: {d['l_mid']:.1f} mm dal pistone "
        f"(la riflessione cade {d['refl_offset']:+.0f} mm oltre)",
        f"Formula Bell/Jennings (510 m/s, al centro controcono): {d['l_jennings']:.1f} mm (centro controcono qui "
        f"{d['jennings_pct']:+.1f}% = {parts}partenza picco {jp['delay']:+.0f} / baricentro "
        f"{jp['centroid']:+.0f} mm)",
        f"A temperatura costante (= EGT flangia) la riflessione sarebbe a: {const_t}",
        f"Lunghezza totale flangia -> fine spillo: {d['total_len']:.1f} mm",
        f"Diametro pancia: {d['belly_d']:.1f} mm (rapporto aree {d['belly_area_ratio']:.1f}) | spillo: "
        f"{d['stinger_d']:.1f} mm ({d['stinger_d'] / d['flange_d']:.2f} x flangia, Mach medio "
        f"{d['stinger_mach']:.2f})",
        f"Volume espansione: {d['volume_l']:.2f} L senza spillo ({d['volume_ratio']:.0f} x cilindrata), "
        f"{d['volume_total_l']:.2f} L con lo spillo",
        "",
        f"--- DIAGRAMMA DI FASE (gradi dopo apertura scarico, a {t['rpm']:.0f} RPM target; "
        f"accordo a {t['rpm_tuned']:.0f} RPM) ---",
        f"Travasi aprono {t['to']:.0f}\u00b0 | PMI {t['bdc']:.0f}\u00b0 | travasi chiudono {t['tc']:.0f}\u00b0 | "
        f"scarico chiude {t['ec']:.0f}\u00b0",
        f"Depressione riflessa: {t['suction_start']:.0f}\u00b0 -> {t['suction_end']:.0f}\u00b0",
        f"Pressione di ritorno: {t['plug_start']:.0f}\u00b0 -> {t['plug_end']:.0f}\u00b0 (picco "
        f"{t['plug_mid']:.0f}\u00b0)",
        "",
        "--- BANDA DI UTILIZZO (solo accordo dell'onda: non e' una curva di potenza) ---",
        f"Banda di accordo: {d['band']['rpm_lo']:.0f} - {d['band']['rpm_hi']:.0f} RPM | "
        f"picco {d['band']['rpm_peak']:.0f} RPM",
        "    RPM | picco ritorno | anticipo su chiusura | sincronismo (0-1) | depressione al PMI",
    ]
    for r in d["band"]["rows"]:
        lines.append(f"{r['rpm']:7.0f} | {r['plug_mid']:12.0f}\u00b0 | {t['ec'] - r['plug_mid']:+19.0f}\u00b0 | "
                     f"{r['index']:17.2f} | {'si' if r['suction_ok'] else 'NO'}")
    lines += [
        "Sincronismo = 1 se il picco di ritorno arriva esattamente alla chiusura, 0 se l'onda e' gia' passata o "
        "non e' ancora arrivata: e' un indice di fase, non un'ampiezza di pressione.",
        "",
        "--- VERIFICHE ---",
    ]
    tag = {"ok": "[OK]  ", "info": "[i]   ", "warn": "[!]   ", "err": "[ERR] "}
    for lvl, txt in data["warnings"]:
        lines.append(tag.get(lvl, "") + txt)
    lines += ["", "Nota: modello di PRIMA approssimazione, non validato al banco. Per la messa a punto finale "
                  "servono prove reali: misura l'EGT in flangia (ed eventualmente una seconda sonda) e "
                  "confronta l'erogazione con la banda prevista."]
    return "\n".join(lines)

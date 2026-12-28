"""
2T Exhaust Designer & 2D Pattern Studio Pro
-------------------------------------------
Scheda 1: calcolo dell'espansione per motori 2 tempi
Scheda 2: sviluppo sagome lamiera, export DXF / PDF 1:1

Il motore di calcolo (compute_exhaust) non dipende dalla GUI:
    python master.py --calc        stampa il report del caso di esempio

Dipendenze opzionali:  pip install ezdxf reportlab
"""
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
#
#  L'onda di pressione parte dal cielo del pistone a PMI (la luce e' gia' aperta: il picco
#  esce a meta' del blowdown), viaggia fino al punto di riflessione e torna indietro.
#  Il tempo di andata/ritorno
#  viene integrato a passi di 2 mm: in ogni passo la temperatura del gas
#  (e quindi gamma e velocita' del suono) dipende dal calore gia' ceduto
#  nelle sezioni precedenti; la velocita' del flusso e' quella a luce aperta
#  (la portata passa solo durante la fase di scarico) e l'onda di ampiezza finita
#  viaggia piu' veloce (compressione) o piu' lenta (depressione) del suono.
#
#  Raffreddamento: scambio in serie gas -> parete -> aria
#      interno: Dittus-Boelter (h ~ Re^0.8 / D) amplificato per il flusso pulsante
#      esterno: convezione + irraggiamento della parete (temperatura di parete risolta)
#      dT/dx = -U * perimetro / (mdot * cp) * (T - T_amb)
#  Con una seconda temperatura misurata il coefficiente viene tarato sul tubo reale.
#
#  Angoli: tutti PER LATO (semiangolo del cono), come nella letteratura (Jennings, Blair).
#
#  Riflessione: ogni cono riflette in proporzione alla variazione relativa d(lnA);
#  il punto di riflessione e' il baricentro di questa distribuzione (non il centro
#  geometrico), cioe' spostato verso l'estremita' stretta del cono.
#
#  Scala: i diametri seguono la portata (area luce, flangia), le lunghezze seguono il tempo, cioe' la
#  lunghezza d'onda L_J = durata scarico * K / rpm. Pancia e controcono sono lunghi una frazione fissa di L_J
#  (durata dell'onda di tappo e intervallo depressione-tappo costanti in gradi). Cosi' un motore con diametri
#  grandi rispetto alla lunghezza accordata (125 a 12500 giri) viene "tozzo", con angoli piu' ripidi e pancia
#  corta in diametri, e un 50 cc viene snello, senza coefficienti diversi per cilindrata.
#
#  Lunghezze: il collettore e' dimensionato perche' la depressione riflessa dal diffusore torni a una frazione
#  fissata della durata di scarico, il diffusore perche' l'onda riflessa dal controcono torni alla chiusura della
#  luce (al regime di accordo). Gli angoli di diffusore e controcono sono quindi risultati, non dati.
#
#  Spillo: in proporzione alla media fra flangia e Ø luce equivalente (Jennings 0.58-0.62 sul tubo); la
#  contropressione media che ne risulta viene stimata come orifizio isentropico (Cd 0.82) con pressione
#  pulsante. Se si impone la contropressione, lo spillo viene ricavato dall'orifizio.

R_EXH = 289.0             # J/(kg K) gas combusti 2T
P_AMB = 101325.0          # Pa
AFR = 12.5                # rapporto aria/benzina medio a pieno carico (solo per la portata)
STEP_MM = 2.0
MAX_DIFF_ANGLE = 10.0     # gradi per lato (media del diffusore)
MAX_STAGE_ANGLE = 11.0    # gradi per lato del singolo cono: oltre il flusso si stacca
MAX_DIFF_ANGLE_HARD = 12.0  # ultima risorsa prima dell'errore, con avviso
BAFFLE_MIN, BAFFLE_MAX = 7.0, 18.0   # gradi per lato: campo del controcono automatico
# Il picco d'onda (fronte d'urto) arriva prima della parte dell'impulso che fa il lavoro utile: turbolenza,
# larghezza dell'impulso e miscelazione con la carica fresca rallentano il fronte efetivo. Bell e la tesi di
# Porto accordano i tubi reali con un'onda di 510 m/s sul giro completo ED: tarato su quel campione, il
# modello di fronte + flusso medio + ampiezza finita va ridotto di questa frazione.
WAVE_LAG = 0.055          # frazione di rallentamento dell'onda efettiva (0.055 = -5,5% di velocita')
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
DATA_VERSION = 6          # 4 = angoli per lato, 5 = lunghezza dal cielo del pistone, 6 = pancia x Ø luce +
                          # controcono a angolo di progetto (tarati sui tubi reali quotati in mm)

MODES = ["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"]
CHARACTERS = ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato / Standard", "Allungo Estremo (Volume Ridotto)"]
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
# belly_ratio  : Ø pancia / d_ref (Ø di un'area pari a 1.12 x area luce). Tarato sulle REGOLE PUBBLICATE e sui tubi
#                quotati in mm, NON su una famiglia interna: Bell cap.4 = 2,5 x Ø luce normale, 2,7-2,9 per
#                allargare la banda, 2,2 quando l'ingombro impone; Blair (K2) 2,25 enduro -> 3,25 GP;
#                "Elaborare il 2 Tempi" area 6-7 x = Ø 2,45-2,65; tesi/D2 = sqrt(6) = 2,45.
#                Misure reali: il multiplo NON cresce con la cilindrata, cala quando il tubo e' corto e punto.
#                Hartman 100 kart (bassa, banda larga) 3,6 | Jawa 50 (cono 370 mm, 7,5 krpm) 3,1 | Morbidelli 125
#                GP 2,9 | Bell 125 strada 2,5 | RM125 2,6 | MX360 2,0 | TZ750 2,0.
#                2,70/2,45/2,30 su d_ref = 2,86/2,59/2,43 su Ø luce: dentro tutti i campi sopra.
# suction_frac : ritorno del baricentro della depressione (diffusore) in frazione della durata di scarico
#                (0.50 = al PMI, a meta' della fase di travaso: e' questo a fissare la lunghezza del collettore)
# hdr_angle    : angolo per lato del collettore
# baf_deg      : angolo DI PROGETTO del controcono in gradi/lato, e la lunghezza ne e' il risultato.
#                Prima era baf_frac (lunghezza / L_J): essendo una frazione della lunghezza d'onda, dava un
#                angolo che sale con la cilindrata a parita' di modo (Ø pancia cresce, L no) ed e' il motivo
#                per cui il 125 usciva a 12-13 e il 50 a 8. Bell da' una banda di ANGOLO quasi indipendente
#                dai cc: 9,5-12 per il 125 strada, 10,5-12 per i 50-80 da corsa, e il suo controcono reale
#                misurato (Jawa 50: Ø68 -> Ø22 in 110 mm = 11,8) sta li'.
# belly_frac   : lunghezza pancia / L_J = intervallo tra fine depressione e inizio tappo
# st_ratio     : Ø spillo / media(Ø flangia, d_ref)  (Jennings 0.58-0.62 riferito al tubo)
# st_len       : lunghezza spillo in diametri. Bell tab.4.6 si riprodurre 12,1 x Ø (205-230 su Ø17-19) e la regola
#                12 x Du e' negli appunti di Blair come nella fonte italiana: 12,0-12,6 per tutti i modi.
# dr           : rapporto di erogazione (aria aspirata / cilindrata a densita' ambiente) al regime di picco
MODE_DATA = {
    "Strada Sportiva":      dict(rpm_off=0.00, belly_ratio=2.70, suction_frac=0.52, hdr_angle=1.40, baf_deg=10.0,
                                 belly_frac=0.225, st_ratio=0.632, st_len=12.6, egt=-35.0, dr=0.85),
    "Pista / Racing":       dict(rpm_off=0.02, belly_ratio=2.45, suction_frac=0.50, hdr_angle=1.25, baf_deg=11.0,
                                 belly_frac=0.182, st_ratio=0.611, st_len=12.0, egt=0.0, dr=0.95),
    "Pista Extreme / Drag": dict(rpm_off=0.05, belly_ratio=2.30, suction_frac=0.49, hdr_angle=1.10, baf_deg=12.0,
                                 belly_frac=0.173, st_ratio=0.591, st_len=12.0, egt=35.0, dr=1.00),
}
# tiro ai medi: spillo piu' piccolo, controcono piu' lungo (tappo piu' largo), pancia piu' corta; allungo l'opposto
CHAR_DATA = {
    CHARACTERS[0]: dict(belly_delta=0.10, baf_deg_d=-1.0, suction_delta=0.01, belly_frac_d=-0.014, st_d=-0.02),
    CHARACTERS[1]: dict(belly_delta=0.00, baf_deg_d=0.0, suction_delta=0.0, belly_frac_d=0.0, st_d=0.0),
    CHARACTERS[2]: dict(belly_delta=-0.10, baf_deg_d=1.0, suction_delta=-0.01, belly_frac_d=0.014, st_d=0.02),
}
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
          "Vuoto = il collettore e' lungo quanto serve per far tornare la depressione al PMI. Se lo imposti, "
          "e' il diffusore a riadattarsi. "
          "Si misura DAL CIELO DEL PISTONE alla fine della parte conica, come Bell e come la lunghezza accordata: "
          "Bell usa 6,5-8,5 volte il \u00d8 della luce, pero' tarato su luci da \u00d830-40 mm; su flange piccole "
          "e fasci lunghi la lunghezza d'onda non sta in quelle proporzioni e il tubo reale prende la famiglia "
          "opposta (Jawa 50 misurato: collettore corto e diffusore di 370 mm a 3,5\u00b0/lato). "
          "Un 125 con luce \u00d838: 250-320 mm; dal bordo della "
          "flangia sono 190-260 mm). Il tratto conico reale resta quel valore meno luce e condotto interno."),
    Param("baffle_angle", "Angolo controcono (\u00b0/lato)", "", "entry", None, "geom",
          "Semiangolo del cono di ritorno, per lato. Vuoto = controcono lungo una frazione fissa della lunghezza "
          "d'onda (26% su 'Pista', piu' lungo con tiro ai medi): l'angolo e' un RISULTATO, circa 12\u00b0 su un "
          "77 cc e 17-18\u00b0 su un 125 allo stesso regime (limitato a 7-22\u00b0)."),
    Param("belly_d", "\u00d8 pancia (mm)", "", "entry", None, "geom",
          "Diametro interno della pancia. Vuoto = calcolato dall'area luce secondo tipologia, carattere "
          "e precompressione (circa 3,36 \u00d7 \u00d8 luce equivalente su 'Pista'). Se lo imposti tu, collettore "
          "e diffusore si riorganizzano ma la lunghezza accordata resta quella."),
    Param("belly_factor", "Pancia: fattore (\u00d7)", "1.0", "entry", None, "geom",
          "Moltiplica il diametro di pancia calcolato, senza fissarlo a mano. 1.10 = +10% di diametro "
          "(circa +21% di area). Vale anche quando il calcolo e' limitato dall'ingombro sul cilindro, quindi "
          "e' la strada se sai che il tubo reale e' piu' grasso. Ignorato se imposti tu il \u00d8 pancia."),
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
          "Diametro interno dello spillo. Vuoto = 0,61 \u00d7 media(\u00d8 flangia, \u00d8 luce equivalente) su "
          "'Pista' (0,63 'Strada', 0,59 'Drag'; -0,02 tiro ai medi, +0,02 allungo)."),
    Param("stinger_len", "Lung. spillo (mm)", "", "entry", None, "geom",
          "Lunghezza dello spillo. Vuoto = multiplo del diametro secondo la tipologia."),
    Param("calib", "Taratura lunghezza (%)", "0", "entry", None, "geom",
          "Correzione empirica dei tempi d'onda. Se al banco l'espansione lavora troppo in alto: +%, "
          "troppo in basso: -%."),
    Param("pulse_amp", "Ampiezza impulso onda (\u0394p/p)", f"{PULSE_AMP:g}", "entry", None, "geom",
          "Sovrapressione relativa del picco d'onda in flangia (0,08 = circa 0,8 bar di picco su 10 bar medi). "
          "Le onde di compressione viaggiano piu' veloce del suono di un fattore legato a questo valore: +0,01 di "
          "ampiezza = circa +7 m/s di velocita' d'onda e +3 mm di lunghezza accordata. "
          "E' il parametro meno verificato del modello: taralo su una pipa che conosci."),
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
    # L'angolo e' il progetto, la lunghezza ne e' il risultato (come fa Bell: quota il cono e ne calcola l'angolo).
    # Il tetto 7-18 gradi/lato resta: con pancia e spillo quasi uguali il cono verrebbe lungo chilometri.
    l_baffle = min(max(rise / (2.0 * _tan_side(g["baffle_angle"])),
                       rise / (2.0 * _tan_side(BAFFLE_MAX))),
                   rise / (2.0 * _tan_side(BAFFLE_MIN)))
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
    suction_frac = md["suction_frac"] + ch["suction_delta"]
    t_scale = (1.0 + calib / 100.0) / (6.0 * rpm_eff)       # s per grado al regime di accordo, con taratura
    t_ex = ex_dur * t_scale
    emit = EMIT_FRAC * blowdown                              # gradi tra apertura e partenza del picco
    t_plug = (ex_dur - emit) * t_scale                       # tempo di volo disponibile per il controcono
    t_suc = (suction_frac * ex_dur - emit) * t_scale

    t_flange_k = egt + 273.15
    pk_port = 2.0 * (h_port + w_port) / (math.pi * d_port)

    def port_temp():
        """Temperatura alla luce, ricostruita all'indietro lungo il condotto nel cilindro."""
        decay = sum(cooling_rate(d_port + (flange_d - d_port) * (i + 0.5) / 50.0, t_flange_k, env,
                                 pk_port + (1.0 - pk_port) * (i + 0.5) / 50.0)
                    * (h_port + int_duct) / 50.0 for i in range(50))
        return t_amb + (t_flange_k - t_amb) * math.exp(decay)

    # ---------------- parametri geometrici ----------------
    # scala delle lunghezze: lunghezza d'onda (forma di Jennings), corretta dalla taratura
    l_jennings = ex_dur * JENNINGS_K / rpm_eff
    l_scale = l_jennings * (1.0 + calib / 100.0)
    hdr_angle = hdr_ovr if hdr_ovr is not None else md["hdr_angle"]
    baf_deg = min(max(md["baf_deg"] + ch["baf_deg_d"], BAFFLE_MIN), BAFFLE_MAX)
    d_ref = math.sqrt(4.0 * 1.12 * ex_area / math.pi)       # flangia "ideale" per quest'area luce
    # La pancia ha due limiti fisici: la portata della luce (Bell: il diffusore deve arrivare a ~2,5 x Ø luce,
    # le pipe moderne di piu') e l'ingombro intorno al cilindro. Vince il piu' piccolo dei due; il fattore
    # utente si applica al risultato, cosi' continua a servire anche quando e' l'ingombro a decidere.
    belly_flow = d_ref * (md["belly_ratio"] + ch["belly_delta"]) * ck["belly_mult"]
    belly_room = BELLY_BORE_MAX * bore
    belly_auto = belly_k * min(belly_flow, belly_room)
    belly_flow_k = belly_k * belly_flow
    belly_room_k = belly_k * belly_room
    belly_d = belly_ovr if belly_ovr is not None else belly_auto
    if belly_d < 1.8 * flange_d:
        raise InputError("Pancia troppo piccola: il diametro deve essere almeno 1.8 volte quello della flangia.")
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
    st_base = 0.5 * (flange_d + d_ref)
    st_min, st_max = 0.25 * a_flange_area, 0.55 * a_flange_area

    def stinger_orifice(dp_bar_target, t_k):
        area = mdot / orifice_flux_pulsed(dp_bar_target * 1e5, t_k) * 1e6 * sil_k
        clamped = not st_min <= area <= st_max
        area = min(max(area, st_min), st_max)
        return math.sqrt(4.0 * area / math.pi), "area" if clamped else False

    def stinger_for(t_k):
        """Spillo automatico: proporzione con la flangia, ricavato dall'orifizio solo se la contropressione
        risultante esce dal campo ragionevole; oppure orifizio per la contropressione imposta."""
        if dp_ovr is not None:
            return stinger_orifice(dp_ovr, t_k)
        d_ratio = st_ratio * st_base
        dp_ratio = dp_of(d_ratio, t_k) / 1e5
        if dp_ratio > DP_AUTO_MAX:
            return stinger_orifice(DP_AUTO_MAX, t_k)[0], "dp_hi"
        if dp_ratio < DP_AUTO_MIN:
            return stinger_orifice(DP_AUTO_MIN, t_k)[0], "dp_lo"
        return d_ratio, False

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

    def hdr_end_d(lh):
        return flange_d + 2.0 * lh * _tan_side(hdr_angle)

    hint = {}

    def solve(lb, st_d, t_port_k, lh_fix=None):
        """Con la pancia lunga lb: collettore dal ritorno della depressione (o fissato), diffusore dal
        ritorno del controcono. L'angolo del diffusore viene di conseguenza."""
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

    def fit(st_d, t_port_k, lh_fix=None):
        """Priorita': lunghezza accordata > diffusore entro MAX_DIFF_ANGLE > pancia > sincronismo della
        depressione. Se non ci sta: pancia fino a 0,8 diametri, poi collettore fino al minimo, poi pancia
        fino al minimo assoluto. Ritorna (lh, ld, lb, collettore al minimo, lh ideale se accorciato).
        Con lh_fix il collettore e' imposto: e' il diffusore (e poi la pancia) a riadattarsi."""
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

        if lh_fix is not None:
            res = shrink_belly(lb_target, lb_min, lh_fix)
            return None if res is None else res + (None,)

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
            f"({lh_min:.0f} e {lb_min:.0f} mm) il diffusore verrebbe piu' ripido di {MAX_DIFF_ANGLE_HARD:.0f}\u00b0/lato. "
            "Il regime e' troppo alto per questa fasatura/flangia: abbassa il regime target, il diametro flangia o "
            "il condotto interno" + (f", oppure riduci il \u00d8 pancia impostato ({belly_ovr:g} mm, il calcolo "
                                     f"darebbe {belly_auto:.0f} mm)." if belly_ovr is not None
                                     else ", oppure riduci il fattore pancia."))

    state = {"stinger_d": stinger_d, "st_clamped": st_clamped, "hdr_fixed": None, "hdr_asked": None}
    if hdr_len_ovr is not None:
        lh_cap = (0.90 * (belly_d - flange_d) / (2.0 * _tan_side(hdr_angle)) if hdr_angle >= 0.05
                  else 4.0 * belly_d)
        state["hdr_asked"] = hdr_len_ovr
        state["hdr_fixed"] = min(max(hdr_len_ovr - g["leg_piston"], lh_min), lh_cap)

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
                raise InputError(
                    f"Collettore di {state['hdr_asked']:g} mm dal cielo del pistone non ci sta: se ne andrebbe "
                    "meta' della lunghezza accordata e il diffusore resterebbe lungo meno di zero"
                    + (f"; il massimo che questo motore puo' imporre e' ~{g['leg_piston'] + mx:.0f} mm dal pistone "
                       f"({mx:.0f} dalla flangia)" if mx is not None else
                       ", e gia' il minimo costruttivo non ci sta")
                    + ". Allunga la pancia impostandone la lunghezza, o lascia vuoto questo campo.")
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
        return t_port_k, lh, lb, hdr_clamped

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
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")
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
    # angolo d'arrivo = ritardo di emissione + tempo di volo; i tempi del modello sono corretti dalla taratura
    corr = 1.0 / (1.0 + calib / 100.0)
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
    x_const_t = l_const_t * t_ex / t_plug
    jen_parts = {
        "calib": l_jennings * calib / 100.0,
        "gas": x_const_t - l_jennings * (1.0 + calib / 100.0),
        "cool": x_nodelay - x_const_t,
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
        "pulse_amp": pulse_amp, "flange_d": flange_d,
        "t_ex_ms": t_ex * 1000.0, "t_fly_ms": t_plug * 1000.0, "emit_deg": emit, "mdot_gs": mdot * 1000.0,
        "dr": dr, "dr_auto": dr_auto, "dr_estimated": dr_ovr is None,
        "rpm_eff": rpm_eff, "rpm_off_pct": md["rpm_off"] * 100.0, "suction_frac": suction_frac,
        "l_tuned": tuned_len, "l_mid": x_mid, "l_refl": x_refl, "refl_offset": x_refl - x_mid, "l_build": l_build,
        "int_duct": int_duct, "leg_piston": g["leg_piston"], "tuned_len_const_t": l_const_t,
        "l_jennings": l_jennings, "jennings_pct": jennings_pct, "jennings_parts": jen_parts,
        "header_len": sec["Header"]["len"], "header_angle": hdr_angle, "d_header_end": d_hend,
        "diff_len": l_diff, "diff_angle": diff_mean, "stage_angles": stage_angles,
        "belly_d": belly_d, "belly_auto": belly_ovr is None, "belly_len": sec["Belly"]["len"],
        "belly_flow": belly_flow_k, "belly_room": belly_room_k,
        "belly_len_target": lb_target, "belly_len_auto": lb_ovr is None, "header_clamped": header_clamped,
        "header_len_suction": state["lh_suc"],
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
                    "non tarato: con una 2\u00aa sonda di temperatura il profilo termico diventa reale.")

    if 1.0 <= r_fp <= 1.25:
        add("ok", f"Flangia/luce: rapporto aree {r_fp:.2f} (ideale 1.0-1.25).")
    elif 0.9 <= r_fp <= 1.4:
        add("info", f"Flangia/luce: rapporto aree {r_fp:.2f}, accettabile ma fuori dall'ideale 1.0-1.25.")
    elif r_fp < 0.9:
        add("warn", f"Flangia piccola: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Strozza lo scarico.")
    else:
        add("warn", f"Flangia molto grande: area = {r_fp:.2f} x area luce (ideale 1.0-1.25). Riduce l'intensita' dell'onda.")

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

    stg = ", ".join(f"{a:.1f}" for a in stage_angles)
    diff_txt = (f"Diffusore risultante: {diff_mean:.1f}\u00b0/lato medio (da \u00d8{d_hend:.1f} a \u00d8{belly_d:.1f} mm "
                f"in {l_diff:.0f} mm), coni a {stg}\u00b0/lato.")
    if diff_mean > MAX_DIFF_ANGLE + 0.05:
        add("warn", diff_txt + f" Oltre il limite di {MAX_DIFF_ANGLE:.0f}\u00b0/lato anche con collettore e pancia "
                               "al minimo: rischio di distacco del flusso e depressione meno efficace. Il regime e' "
                               "troppo alto per questa flangia: riduci regime, fattore pancia o diametro flangia.")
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
                    f"\u00b0/lato (oltre ~{MAX_STAGE_ANGLE:.0f}\u00b0 il flusso tende a staccarsi dalla parete).")
    if header_clamped:
        add("warn", f"Collettore bloccato al minimo costruttivo ({lh_min:.0f} mm): per far tornare la depressione "
                    f"al {suction_frac * 100:.0f}% della fase di scarico il collettore dovrebbe essere piu' corto. "
                    "Il diffusore e' molto lungo: allunga la pancia o aumenta il fattore pancia.")
    if state["hdr_fixed"] is not None:
        chiesta_cono = state["hdr_asked"] - g["leg_piston"]
        if abs(state["hdr_fixed"] - chiesta_cono) > 0.5:
            if chiesta_cono < lh_min:
                perche = (f"dalla flangia il minimo montabile sono {lh_min:.0f} mm (1,5 x \u00d8 flangia), quindi dal "
                          f"pistone non si puo' chiedere meno di {g['leg_piston'] + lh_min:.0f} mm")
            else:
                perche = (f"piu' di {lh_cap:.0f} mm dalla flangia il collettore arriverebbe al diametro di pancia e "
                          "il diffusore sparirebbe")
            add("warn", f"Collettore portato da {state['hdr_asked']:g} a "
                        f"{g['leg_piston'] + state['hdr_fixed']:.0f} mm dal cielo del pistone "
                        f"({state['hdr_fixed']:.0f} dalla flangia): {perche}.")
        else:
            add("info", f"Collettore imposto a {state['hdr_asked']:g} mm dal cielo del pistone = "
                        f"{state['hdr_asked'] / d_port:.1f} x \u00d8 luce (Bell: 6,5-8,5), di cui {state['hdr_fixed']:.0f} mm "
                        "dalla flangia: ora e' il diffusore che si adatta e il suo angolo resta un risultato. "
                        "Verifica che la depressione copra ancora il PMI (riga qui sotto).")
    lh_suc = state["lh_suc"]
    if lh_suc is not None:
        add("warn", f"Collettore accorciato da {lh_suc:.0f} a {sec['Header']['len']:.0f} mm (e pancia a "
                    f"{lb:.0f} mm) per tenere il diffusore entro {MAX_DIFF_ANGLE:.0f}\u00b0/lato: la depressione "
                    "torna un po' prima del PMI. Il regime e' alto per questa flangia/pancia: riduci il fattore "
                    "pancia o il diametro flangia.")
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

    if 5.0 <= area_ratio <= 11.0:
        add("ok", f"Rapporto aree pancia/flangia {area_ratio:.1f} (Bell 2,2-2,9 x Ø luce = 4,8-8,4; "
                  "Blair K2 2,25-3,25 = 5,1-10,6; 'Elaborare il 2T' chiede 6-7).")
    else:
        add("warn", f"Rapporto aree pancia/flangia {area_ratio:.1f} fuori dal campo 5-11 "
                    "(Bell 4,8-8,4, Blair 5,1-10,6, fonte italiana 6-7).")
    if belly_ovr is None and belly_room < belly_flow:
        add("warn", f"Pancia limitata a \u00d8{belly_d:.1f} mm = {BELLY_BORE_MAX:.2f} x alesaggio "
                    f"({bore:.1f} mm): la portata della luce (\u00d8{d_port:.1f} mm, {ex_area:.0f} mm\u00b2) ne "
                    f"chiederebbe \u00d8{belly_flow_k:.1f} e un tubo cosi' non sta intorno a questo cilindro. "
                    "E' il caso dei 50 con la luce larga 2/3 dell'alesaggio e dei 125 con la luce grande: il "
                    "diffusore viene meno progressivo e il controcono piu' ripido a parita' di lunghezza "
                    "accordata. Bell lo dice chiaro: 'si deve accontentarsi di una camera meno che perfetta'. "
                    "Se il tubo che hai in mano e' piu' grasso, imposta tu il \u00d8 pancia o alza il fattore.")
    b_port = belly_d / d_port
    if belly_ovr is None and not 2.2 <= b_port <= 2.9:
        add("warn" if not 2.0 <= b_port <= 3.3 else "info",
            f"Pancia \u00d8{belly_d:.1f} = {b_port:.2f} x \u00d8 luce, fuori dal campo 2,2-2,9 "
            "(Bell 2,5 normale e 2,7-2,9 per allargare la banda, 2,2 quando l'ingombro impone; "
            "Blair K2 2,25 enduro-3,25 GP; 'Elaborare il 2T' area 6-7 x = \u00d8 2,45-2,65).")
    vol_ratio = derived["volume_ratio"]
    # Il volume NON e' una multiple della cilindrata: scala con l'area della luce e con la lunghezza d'onda,
    # quindi il x cc cala salendo di cilindrata e con la luce stretta. Va riportato, non imposto.
    add("info", f"Volume {derived['volume_l']:.2f} L = {vol_ratio:.0f} x cilindrata (senza spillo "
                f"{derived['volume_total_l']:.2f} L). Il moltiplicatore non e' una legge: i tubi quotati in mm "
                "fanno 20-24 x su un 50 da corsa a 12000 giri, 24-26 x su un 125, 32 x su un 50 lungo e "
                "basso come il Jawa; scende ancora con la cilindrata perche' il diametro lo decide la "
                "luce, non i cc.")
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
    add("info", f"Spillo \u00d8{stinger_d:.1f} mm = {stinger_d / flange_d:.2f} \u00d7 \u00d8 flangia ({st_how}): "
                f"contropressione media risultante {dp_bar:.3f} bar (orifizio Cd {CD_STINGER:g} con pulsazione "
                f"\u00b1{PULSE_DP * 100:.0f}%, stima), Mach medio {mach_st:.2f}, Mach del getto "
                f"{derived['stinger_jet_mach']:.2f}.")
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
        add("warn", f"Contropressione {dp_bar:.3f} bar bassa: spillo grande per questa portata, onda di ritorno del "
                    "controcono debole.")

    add("info", f"Lunghezza accordata = punto di riflessione effettivo del controcono, a {x_refl:.0f} mm dal cielo del "
                f"pistone ({g['leg_piston']:.0f} dei quali dentro il cilindro, quindi {l_build:.0f} mm dalla flangia): "
                f"{x_refl - x_mid:.0f} mm oltre il centro geometrico ({x_mid:.0f} mm), perche' il cono riflette "
                "di piu' dove si stringe. E' lo stesso riferimento di Bell e Jennings: dal pistone al centro del "
                "controcono.")
    jp = jen_parts
    add("info", f"Velocita' dell'onda: {a_wave:.0f} m/s e' quella EFFETTIVA (fronte fisico {a_wave / (1.0 - WAVE_LAG):.0f} "
                f"m/s rallentata del {WAVE_LAG * 100:.1f}% per tenere conto che il picco arriva prima della parte "
                "dell'impulso che fa il lavoro utile). Misurata come fa Jennings (dall'apertura della luce al centro "
                f"del controcono) la stessa onda vale {a_jen_eq:.0f} m/s, contro i suoi 510 m/s.")
    add("info", f"Confronto Bell/Jennings: la sua regola darebbe {l_jennings:.0f} mm fino al centro del controcono, "
                f"qui {x_mid:.0f} mm ({jennings_pct:+.1f}%). Scomposizione della differenza: gas a "
                f"{t_flange_k - 273.15:.0f}\u00b0C e onda di ampiezza {pulse_amp:g}, invece del suo 510 m/s "
                f"(= ~450 \u00b0C) \u2192 {jp['gas']:+.0f} mm; raffreddamento lungo il tubo "
                f"({t_flange_k - 273.15:.0f} \u2192 {sec['Stinger']['temp_in_c']:.0f}\u00b0C) \u2192 "
                f"{jp['cool']:+.0f} mm; il picco di pressione parte {emit:.0f}\u00b0 dopo l'apertura della luce "
                f"\u2192 {jp['delay']:+.0f} mm; riflessione nel baricentro e non al centro geometrico \u2192 "
                f"{jp['centroid']:+.0f} mm"
                + (f"; taratura manuale {jp['calib']:+.0f} mm" if calib != 0 else "")
                + f". La voce che si muove di piu' tra una cilindrata e l'altra e' la temperatura dei gas: "
                  f"±100 \u00b0C di EGT in flangia vale ±{l_jennings * 0.5 * 100.0 / t_flange_k:.0f} mm di accordo "
                  "(0,5 x L / T): con una termocoppia misurata l'errore cade, con la stima empirica no. "
                  "Bell e' una regola empirica: e' un ordine di grandezza, non una verifica.")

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
        add("ok", f"Depressione riflessa da {t['suction_start']:.0f}\u00b0 a {t['suction_end']:.0f}\u00b0: copre il PMI "
                  f"({t['bdc']:.0f}\u00b0) e aiuta il lavaggio (travasi aperti a {t['to']:.0f}\u00b0).")
    else:
        add("warn", f"La depressione riflessa ({t['suction_start']:.0f}\u00b0-{t['suction_end']:.0f}\u00b0) non copre il PMI "
                    f"({t['bdc']:.0f}\u00b0): controlla collettore e lunghezza pancia.")
    lead = t["ec"] - t["plug_mid"]
    if md["rpm_off"] > 0:
        lead_txt = (f"anticipo {lead:.0f}\u00b0 al regime target {target_rpm:.0f} RPM: voluto, perche' per "
                    f"'{mode}' l'espansione e' accordata a {band['rpm_peak']:.0f} RPM (+{md['rpm_off'] * 100:.0f}%) "
                    "e copre l'allungo oltre il picco")
    else:
        lead_txt = f"anticipo {lead:.0f}\u00b0; espansione accordata a {band['rpm_peak']:.0f} RPM"
    add("info", f"Picco di pressione del controcono a {t['plug_mid']:.0f}\u00b0, chiusura scarico a {t['ec']:.0f}\u00b0 "
                f"({lead_txt}).")
    add("info", f"Banda di accordo dell'onda (indice di sincronismo \u2265 0,5 alla chiusura): {band['rpm_lo']:.0f}-"
                f"{band['rpm_hi']:.0f} RPM. Sotto {band['rpm_suction_lo']:.0f} RPM la depressione non copre piu' il PMI. "
                "E' solo sincronismo d'onda: non considera travasi, carburazione, accensione ne' risonanze del "
                "carter, quindi non e' una curva di potenza.")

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
        f"Compressione effettiva allo scarico: {d['cr_eff']:.2f}:1 | rapporto di erogazione {d['dr']:.2f} "
        f"({'stimato' if d['dr_estimated'] else 'impostato'}) | portata gas {d['mdot_gs']:.1f} g/s "
        f"(aria {p['ambient_t']} \u00b0C)",
        f"EGT: luce {d['egt_port']:.0f} -> flangia {d['egt']:.0f} ({'stimata' if d['egt_estimated'] else 'misurata'}) "
        f"-> spillo {d['egt_stinger']:.0f} -> uscita {d['egt_end']:.0f} \u00b0C",
        f"Raffreddamento: {'tarato con la 2a sonda' if d['heat_calibrated'] else 'modello fisico non tarato'} "
        f"(coefficiente x{d['heat_mult']:.2f})",
        f"Velocita' del suono in flangia: {d['a_flange']:.0f} m/s | velocita' media dell'onda fino al punto "
        f"di riflessione: {d['a_mean']:.0f} m/s EFFETTIVA (il fronte fisico e' {d['a_mean'] / (1.0 - WAVE_LAG):.0f} "
        f"m/s) = {d['a_jennings_eq']:.0f} m/s nella convenzione di "
        f"Jennings (dall'apertura al centro controcono; lui usa 510 m/s)",
        f"Il picco dell'impulso parte {d['emit_deg']:.0f}\u00b0 dopo l'apertura: tempo di volo disponibile "
        f"{d['t_fly_ms']:.3f} ms su {d['t_ex_ms']:.3f} ms di scarico",
        f"Ampiezza impulso \u0394p/p = {d['pulse_amp']:.2f} (parametro di taratura: +0,01 = onda "
        f"+{d['a_mean'] * 0.011:.0f} m/s) | pancia {d['belly_d']:.1f} mm = {d['belly_d'] / d['flange_d']:.2f} x flangia "
        f"(fattore {p['belly_factor']}, rapporto aree {d['belly_area_ratio']:.1f})",
        f"Contropressione media: {d['pipe_dp']:.3f} bar | regime di accordo: {d['band']['rpm_peak']:.0f} RPM "
        f"(target {p['target_rpm']} + {d['rpm_off_pct']:.0f}%)",
        "",
        "--- GEOMETRIA (\u00d8 INIZIALE -> FINALE | LUNGHEZZA | ANGOLO PER LATO | TEMPERATURA GAS) ---",
    ]
    for s in data["sections"]:
        lines.append(f"{SECTION_LABELS.get(s['name'], s['name']):<19}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | "
                     f"{s['len']:7.2f} mm | {s['angle']:6.2f}\u00b0 | {s['temp_in_c']:4.0f} -> {s['temp_out_c']:4.0f} \u00b0C")
    flange = data["sections"][0]["d1"]
    jp = d["jennings_parts"]
    const_t = (f"{d['tuned_len_const_t']:.1f} mm ({d['tuned_len_const_t'] - d['l_tuned']:+.0f} mm dovuti al "
               "raffreddamento)" if d["tuned_len_const_t"] is not None else "oltre la fine del tubo")
    lines += [
        "",
        "--- RIEPILOGO ---",
        f"Lunghezza accordata (cielo pistone -> punto di riflessione del controcono): {d['l_tuned']:.1f} mm",
        f"  di cui {d['leg_piston']:.1f} mm dentro il cilindro (luce + condotto fino alla flangia)",
        f"Lunghezza costruttiva (flangia -> punto di riflessione):                 {d['l_build']:.1f} mm",
        f"Centro geometrico del controcono: {d['l_mid']:.1f} mm dal pistone "
        f"(la riflessione cade {d['refl_offset']:+.0f} mm oltre)",
        f"Formula Bell/Jennings (510 m/s, al centro controcono): {d['l_jennings']:.1f} mm (centro controcono qui "
        f"{d['jennings_pct']:+.1f}% = gas caldo/freddo {jp['gas']:+.0f} / raffreddamento tubo {jp['cool']:+.0f} / "
        f"partenza picco {jp['delay']:+.0f} / baricentro {jp['centroid']:+.0f} / taratura {jp['calib']:+.0f} mm)",
        f"A temperatura costante (= EGT flangia) la riflessione sarebbe a: {const_t}",
        f"Lunghezza totale flangia -> fine spillo: {d['total_len']:.1f} mm",
        f"Diametro pancia: {d['belly_d']:.1f} mm ({'calcolato' if d['belly_auto'] else 'impostato'}, rapporto aree "
        f"{d['belly_area_ratio']:.1f}) | spillo: {d['stinger_d']:.1f} mm ({d['stinger_d'] / flange:.2f} x flangia, "
        f"Mach medio {d['stinger_mach']:.2f})",
        f"Volume espansione: {d['volume_l']:.2f} L senza spillo ({d['volume_ratio']:.0f} x cilindrata), "
        f"{d['volume_total_l']:.2f} L con lo spillo",
        "",
        f"--- DIAGRAMMA DI FASE (gradi dopo apertura scarico, a {t['rpm']:.0f} RPM target; "
        f"accordo a {t['rpm_tuned']:.0f} RPM) ---",
        f"Travasi aprono {t['to']:.0f}\u00b0 | PMI {t['bdc']:.0f}\u00b0 | travasi chiudono {t['tc']:.0f}\u00b0 | "
        f"scarico chiude {t['ec']:.0f}\u00b0",
        f"Depressione riflessa: {t['suction_start']:.0f}\u00b0 -> {t['suction_end']:.0f}\u00b0",
        f"Pressione di ritorno: {t['plug_start']:.0f}\u00b0 -> {t['plug_end']:.0f}\u00b0 (picco {t['plug_mid']:.0f}\u00b0)",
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
        self.calculate_exhaust(new_project=True)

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
        yd_base = cy + max_d / 2.0 * sy + 14
        if duct > 0:
            yd = yd_base + 16
            c.create_line(X(0), yd, X(duct), yd, fill="#78909C")
            for xx in (X(0), X(duct)):
                c.create_line(xx, yd - 3, xx, yd + 3, fill="#78909C")
            c.create_text(X(duct / 2), yd - 7, text=f"{duct:.0f}", font=("Segoe UI", 7), fill="#455A64")
            c.create_text(X(0), yd + 6, text="condotto nel cilindro", anchor="nw", font=("Segoe UI", 7),
                          fill="#78909C")
        for i, s in enumerate(secs):
            x1, x2 = X(pos), X(pos + s["len"])
            r1, r2 = s["d1"] / 2.0 * sy, s["d2"] / 2.0 * sy
            c.create_line(x2, cy - r2, x2, cy + r2, fill="#455A64")
            lbl = SECTION_SHORT.get(s["name"], s["name"])
            if x2 - x1 > self._lbl_font.measure(lbl) + 6:
                # sotto l'asse: sulla linea mediana il tratteggio renderebbe illeggibile l'etichetta
                c.create_text((x1 + x2) / 2, cy + 11, text=lbl, font=("Segoe UI", 8), anchor="n", fill="#263238")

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

        marks = x_["x_marks"]
        x_t = X(x_["l_tuned"])
        c.create_line(x_t, pt - 30, x_t, yd_base + 20, fill="#D81B60", dash=(5, 3), width=1.5)
        c.create_text(x_t + 3, pt - 20, text=f"Lt = {x_['l_tuned']:.0f} mm (riflessione)", anchor="sw",
                      font=("Segoe UI", 9, "bold"), fill="#D81B60")
        x_m = X(marks["mid"])
        c.create_line(x_m, pt - 14, x_m, yd_base + 20, fill="#6A1B9A", dash=(2, 3), width=1.2)
        c.create_text(x_m - 3, pt - 4, text=f"centro controcono {marks['mid']:.0f}", anchor="se",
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
def pattern_outline(pat, num_pts=120):
    """Contorno chiuso dello sviluppo in mm (x a destra, y verso il basso)."""
    miter = pat["miter_rad"]
    rot = pat.get("seam_rot", 0.0)
    if pat["is_cylinder"]:
        R, L = pat["r1"], pat["seg_len"]
        if miter == 0.0:
            return [(0, 0), (2 * math.pi * R, 0), (2 * math.pi * R, L), (0, L)]
        top, bot = [], []
        for i in range(num_pts + 1):
            theta = (i / num_pts - 0.5) * 2.0 * math.pi
            x = theta * R + math.pi * R
            off = R * math.tan(miter) * math.cos(theta + rot)
            top.append((x, -L / 2.0 - off))
            bot.append((x, L / 2.0 + off))
        return top + list(reversed(bot))

    phi = math.radians(pat["angle_deg"])
    sin_half = pat["sin_half"]
    slant_k = pat["seg_len"] / pat["axial_len"]
    outer, inner = [], []
    for i in range(num_pts + 1):
        theta_dev = -phi / 2.0 + phi * i / num_pts
        theta_3d = theta_dev / sin_half + rot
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
    ws, we = pat.get("weld_start", 0.0), pat.get("weld_end", 0.0)
    if ws + we > 0:
        extra.append(f"ritiro saldatura +{ws:.2f}/+{we:.2f} mm inizio/fine (asse {pat['axial_nominal']:.2f}"
                     f" \u2192 {pat['axial_len']:.2f} mm)")
    if pat.get("tab", 0.0) > 0:
        extra.append(f"linguetta di sormonto {pat['tab']:.1f} mm (piega tratteggiata)")
    lines = lines + [" | ".join(extra)]
    if pat.get("stagger"):
        side = "interno" if (not pat.get("seam_rot")) == (pat["miter_rad"] > 0) else "esterno"
        lines.append(f"giunzione sul lato {side} della curva" if pat["miter_rad"] else
                     ("giunzione ruotata di 180\u00b0 rispetto al pezzo precedente" if pat.get("seam_rot")
                      else "giunzione di riferimento (pezzi dispari)"))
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
        self.var_tab = tk.StringVar(value="0")
        self.var_sheet_w = tk.StringVar(value="1000")
        self.var_sheet_h = tk.StringVar(value="2000")
        self.var_stagger = tk.BooleanVar(value=False)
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

    def load_project_from_data(self, data, sync_app1=True, keep_inputs=False, source="caricato"):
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
            tip_bend = ("Angolo TOTALE di curvatura dell'intera sezione (gradi), ripartito in parti uguali tra i suoi "
                        "pezzi. Valore negativo = curva nel verso opposto. Ogni giunto ha un taglio inclinato di "
                        "met\u00e0 dell'angolo del pezzo.")
            for wdg, tip in ((e_len, tip_len), (lbl_bend, tip_bend), (e_bend, tip_bend)):
                ToolTip(wdg, tip)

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
            alerts = []
            try:
                t_len = max(2.0, float(item["var_tlen"].get().replace(",", ".")))
            except ValueError:
                t_len = 30.0
                alerts.append("lunghezza pezzo non valida: uso 30 mm")
            try:
                bend_deg = float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                bend_deg = 0.0
                if item["var_bend"].get().strip():
                    alerts.append("curva non valida: uso 0\u00b0")

            total_len = sec["len"]
            pcs = max(1, round(total_len / t_len))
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
                                     selectbackground="#90CAF9", bd=1, width=40, exportselection=False)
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
        chk.grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ToolTip(chk, "Ruota la linea di giunzione di mezzo giro sui pezzi pari, cos\u00ec le saldature longitudinali "
                     "non si allineano tutte sullo stesso lato. Nei pezzi con curva la giunzione passa dal lato "
                     "interno a quello esterno della curva e la sagoma cambia di conseguenza.")
        self.lbl_build_status = ttk.Label(fc, text="", style="Info.TLabel", wraplength=250)
        self.lbl_build_status.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

        ttk.Button(left, text="Stampa sagoma selezionata (PDF 1:1)", style="Primary.TButton",
                   command=self.export_pdf_1to1).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta sagoma selezionata (.dxf)", command=self.export_selected_dxf).pack(fill=tk.X, pady=3)
        ttk.Button(left, text="Esporta tutte le sagome (.dxf)", style="Success.TButton",
                   command=self.export_dxf).pack(fill=tk.X, pady=3)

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
            return default, f"'{var.get()}' non \u00e8 un numero: uso {default:g} mm"
        if not lo <= v <= hi:
            return min(hi, max(lo, v)), f"{v:g} fuori intervallo {lo:g}-{hi:g} mm: uso {min(hi, max(lo, v)):g}"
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
        prev_sel = self.lst_pieces.curselection()
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)
        weld, e1 = self._mm_var(self.var_weld, 0.0, 5.0, 0.0)
        tab, e2 = self._mm_var(self.var_tab, 0.0, 30.0, 0.0)
        sheet_w, e3 = self._mm_var(self.var_sheet_w, 100.0, 10000.0, 1000.0)
        sheet_h, e4 = self._mm_var(self.var_sheet_h, 100.0, 10000.0, 2000.0)
        errs = [f"{n}: {e}" for n, e in (("Ritiro saldatura", e1), ("Linguetta", e2), ("Foglio larghezza", e3),
                                         ("Foglio altezza", e4)) if e]
        stagger = self.var_stagger.get()

        counts = {}
        n_seg = len(segments)
        n_out, area_tot = 0, 0.0
        for i, seg in enumerate(segments):
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            r1, r2, nominal, miter = seg["r1"], seg["r2"], seg["seg_len"], seg["miter_rad"]
            taper = (r2 - r1) / nominal
            # ritiro solo sui lati saldati a un altro pezzo: inizio collettore (flangia) e uscita spillo sono liberi
            w_start = weld / 2.0 if i > 0 else 0.0
            w_end = weld / 2.0 if i < n_seg - 1 else 0.0
            axial = nominal + w_start + w_end
            r1, r2 = r1 - taper * w_start, r2 + taper * w_end
            diff_r = abs(r2 - r1)
            label = SECTION_LABELS.get(name, name.replace("Belly Start Bevel", "Raccordo iniziale pancia")
                                       .replace("Belly End Bevel", "Raccordo finale pancia"))
            pat = {"num": i + 1, "section": label, "name": f"{label} - pezzo {counts[name]}",
                   "r1": r1, "r2": r2, "miter_rad": miter, "axial_len": axial, "axial_nominal": nominal,
                   "weld": weld, "weld_start": w_start, "weld_end": w_end, "tab": tab,
                   "seam_rot": math.pi if stagger and i % 2 else 0.0, "stagger": stagger,
                   "is_cylinder": diff_r < 0.01}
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

        if errs:
            self.lbl_build_status.config(text="\u26a0 " + "\n\u26a0 ".join(errs), foreground="#C62828")
        elif self.flat_patterns:
            txt = (f"{len(self.flat_patterns)} pezzi \u00b7 superficie sagome {area_tot / 1e6:.3f} m\u00b2 "
                   f"(foglio {sheet_w:.0f}\u00d7{sheet_h:.0f} = {sheet_w * sheet_h / 1e6:.2f} m\u00b2: servono almeno "
                   f"{max(1, math.ceil(area_tot / (sheet_w * sheet_h)))} fogli, stima per area senza nesting)")
            if n_out:
                txt += f"\n\u26a0 {n_out} pezzi non entrano nel foglio nemmeno ruotati"
            self.lbl_build_status.config(text=txt, foreground="#C62828" if n_out else "#607D8B")
        else:
            self.lbl_build_status.config(text="")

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


if __name__ == "__main__":
    if "--calc" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        print(format_report(compute_exhaust(dict(DEFAULTS))))
    else:
        root = tk.Tk()
        app = CombinedApp(root)
        root.mainloop()

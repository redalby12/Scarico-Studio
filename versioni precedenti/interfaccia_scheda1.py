"""Scheda 1 - Calcolo espansione: interfaccia + motore nuovo a cascata.

Cascata (dal ragionamento dell'utente):
  1. Cilindrata + precompressione carter  -> quanta miscela viaggia e come.
  2. Mappa fasature OBBLIGATORIA col programma esistente (diagramma_fasature).
  3. Dalla mappa: numero travasi, aree, time-area, gradi, blowdown.
  4. Regime target + utilizzo (strada/pista/drag) -> temperatura gas e target.
  5. Costanti per cilindrata + utilizzo -> geometria dello scarico.

Pezzi mancanti nel ragionamento, inseriti e annotato dove servono:
  - AFR e condizioni ambiente (passo 1): servono per la portata in massa.
  - Coefficiente di efflusso luci/spillo (passo 3/5): lega area geometrica e flusso.
  - Temperatura gas / EGT (passo 4): serve per la velocita' del suono e l'accordo.
  - Flangia e condotto interno (passo 5): convertono la lunghezza accordata in
    lunghezza costruttiva e fissano l'inizio del collettore.
  - Silenziatore / contropressione target (passo 5): dimensiona lo spillo.
  - Confronto pressione carter vs cilindro al blowdown (passo 3, usa il passo 1).

Non importa i vecchi motori scarico (v13/v16): importa solo diagramma_fasature
(geometria luci, richiesto come fonte obbligatoria) e scrive qui le formule nuove.

Avvio: python interfaccia_scheda1.py
"""
import json
import math
import os
import tkinter as tk
from collections import namedtuple
from tkinter import filedialog, messagebox, ttk

import diagramma_fasature as fas

ACCENT = "#1565C0"
LEVEL_COLOR = {"ok": "#2E7D32", "info": "#1565C0", "warn": "#EF6C00", "err": "#C62828"}

# ---------------------------------------------------------------- passo 1 e 4
GAMMA = 1.30
R_GAS = 287.0
P_AMB = 101325.0
AFR = 14.7                      # pezzo mancante: rapporto stechiometrico benzina
POLYTROPIC_N = 1.30             # compressione politropica del carter
WAVE_FRICTION = 0.04            # strato limite 3-5%: scelto 4%
WAVE_TEMP_DROP_C = 90.0         # temperatura media dell'onda sotto l'EGT
STINGER_TEMP_DROP_C = 115.0     # caduta termica fino allo spillo
FLANGE_K = 450000.0             # D in cm: D=2*sqrt(cc*RPM/K)
CD_PORT = 0.70                  # pezzo mancante: coeff. efflusso luci
CD_STINGER = 0.65               # pezzo mancante: coeff. efflusso spillo

CCR_PRESET = {
    "Bassa / Originale (~1.25:1)": 1.25,
    "Media / Sport (~1.35:1)": 1.35,
    "Alta / Spalle Piene (~1.50:1)": 1.50,
}
USAGE_KEY = {
    "Strada Sportiva": "strada",
    "Pista / Racing": "pista",
    "Pista Extreme / Drag": "drag",
}
USAGE = {
    "strada": dict(rpm=10000, t_gas=480.0, ta_ex=1.50e-4, ta_bd=0.90e-5,
                   dp=0.120, dr=0.85),
    "pista": dict(rpm=12000, t_gas=570.0, ta_ex=1.80e-4, ta_bd=1.00e-5,
                  dp=0.115, dr=0.95),
    "drag": dict(rpm=14000, t_gas=650.0, ta_ex=2.20e-4, ta_bd=1.20e-5,
                 dp=0.105, dr=1.00),
}
# passo 5: costanti geometriche per utilizzo, ritoccate per fascia di cilindrata
GEO_USAGE = {
    "strada": dict(hdr_mult=3.60, hdr_angle=2.10, belly_ratio=2.55, belly_frac=0.225,
                   baffle=10.0, st_len=12.6, diff_max=11.0),
    "pista": dict(hdr_mult=3.10, hdr_angle=2.80, belly_ratio=2.75, belly_frac=0.182,
                  baffle=11.0, st_len=12.0, diff_max=11.0),
    "drag": dict(hdr_mult=2.80, hdr_angle=3.00, belly_ratio=3.25, belly_frac=0.173,
                 baffle=12.0, st_len=12.0, diff_max=11.0),
}


def geo_constants(cc, usage):
    g = dict(GEO_USAGE[usage])
    if cc < 60.0:
        g["belly_ratio"] *= 1.06
        g["hdr_mult"] *= 1.05
    elif cc > 150.0:
        g["belly_ratio"] *= 0.94
        g["hdr_mult"] *= 0.97
    return g


class InputError(Exception):
    pass


def _num(params, key, lo, hi, optional=False, default=None):
    raw = str(params.get(key, "")).strip().replace(",", ".")
    if not raw:
        if optional:
            return default
        raise InputError(f"Campo '{key}' vuoto: serve un numero.")
    try:
        value = float(raw)
    except ValueError:
        raise InputError(f"Campo '{key}': '{raw}' non e' un numero.")
    if not math.isfinite(value) or not lo <= value <= hi:
        raise InputError(f"Campo '{key}': {value:g} fuori campo ({lo:g}-{hi:g}).")
    return value


Param = namedtuple("Param", "key label default kind choices group tip")

GROUPS = [
    ("engine", "Motore & distribuzione"),
    ("use", "Utilizzo & carattere"),
    ("thermo", "Termodinamica (stima)"),
    ("geom", "Geometria & taratura  (campi vuoti = calcolo automatico)"),
]

PARAM_SPECS = [
    Param("cc", "Cilindrata per cilindro (cc)", "77.0", "entry", None, "engine",
          "Cilindrata del singolo cilindro servito da questa espansione."),
    Param("stroke", "Corsa albero (mm)", "39.2", "entry", None, "engine",
          "Corsa dell'albero motore."),
    Param("rod_len", "Interasse biella (mm)", "85.0", "entry", None, "engine",
          "Interasse biella, usato per la cinematica del pistone."),
    Param("comp_ratio", "Rapp. compress. geom. (:1)", "13.0", "entry", None, "engine",
          "Rapporto di compressione geometrico (non usato dal nuovo motore)."),
    Param("ex_dur", "Fasatura scarico (\u00b0)", "194", "entry", None, "engine",
          "Usata solo per seminare la mappa; fa fede la mappa fasature."),
    Param("tr_dur", "Fasatura travasi (\u00b0)", "128", "entry", None, "engine",
          "Usata solo per seminare la mappa; fa fede la mappa fasature."),
    Param("ex_area", "Area luce scarico (mm\u00b2)", "510", "entry", None, "engine",
          "Usata solo per seminare la mappa; fa fede la mappa fasature."),
    Param("target_rpm", "Regime target (RPM)", "", "entry", None, "engine",
          "Vuoto = regime nominale del preset di utilizzo."),
    Param("flange_d", "Diametro flangia (mm)", "28.0", "entry", None, "engine",
          "Diametro del condotto alla flangia."),
    Param("int_duct", "Lung. condotto int. (mm)", "40.0", "entry", None, "engine",
          "Lunghezza del condotto interno al cilindro fino alla flangia."),
    Param("mode", "Tipologia utilizzo", "Pista / Racing", "combo",
          ["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"], "use",
          "Preset di utilizzo: Strada, Pista o Drag."),
    Param("character", "Carattere erogazione", "Bilanciato / Standard", "combo",
          ["Tiro Ai Medi (Volume Maggiorato)", "Bilanciato / Standard",
           "Allungo Estremo (Volume Ridotto)"], "use",
          "Impostazione del carattere di erogazione."),
    Param("silencer", "Silenziatore", "Silenziatore Race corto", "combo",
          ["Nessuno (scarico libero)", "Silenziatore Race corto",
           "Silenziatore Strada / Omologato"], "use",
          "Tipo di silenziatore a valle dello spillo."),
    Param("crank_comp", "Precompress. carter", "Media / Sport (~1.35:1)", "combo",
          list(CCR_PRESET), "use",
          "Primary compression ratio = (V_cil + V_carter_min)/V_carter_min."),
    Param("squish", "Altezza squish (mm)", "0.8", "entry", None, "thermo",
          "Altezza di squish."),
    Param("material", "Materiale cilindro", "Alluminio", "combo",
          ["Alluminio", "Ghisa"], "thermo", "Materiale del cilindro."),
    Param("cooling", "Raffreddamento", "Liquido (LC)", "combo",
          ["Liquido (LC)", "Aria (AC)"], "thermo", "Tipo di raffreddamento."),
    Param("piston", "Tipo pistone", "Monofascia", "combo",
          ["Monofascia", "Bifascia"], "thermo", "Configurazione fasce pistone."),
    Param("ambient_t", "Temp. aria ambiente (\u00b0C)", "20", "entry", None, "thermo",
          "Pezzo mancante inserito al passo 1: densita' aria per la portata."),
    Param("dr", "Rapp. di erogazione (DR)", "", "entry", None, "thermo",
          "Vuoto = stimato da precompressione e utilizzo."),
    Param("egt_meas", "EGT misurata flangia (\u00b0C)", "", "entry", None, "thermo",
          "Pezzo mancante inserito al passo 4: temperatura gas per l'accordo."),
    Param("egt_meas2", "EGT misurata 2\u00b0 punto (\u00b0C)", "", "entry", None, "thermo",
          "Seconda sonda, non usata dal nuovo motore."),
    Param("egt_meas2_pos", "Posiz. 2\u00aa sonda (mm da flangia)", "", "entry", None, "thermo",
          "Distanza seconda sonda, non usata dal nuovo motore."),
    Param("hdr_angle", "Angolo collettore (\u00b0/lato)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("hdr_len", "Lung. collettore dal pistone (mm)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("baffle_angle", "Angolo controcono (\u00b0/lato)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("belly_d", "\u00d8 pancia (mm)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("belly_factor", "Pancia: fattore (\u00d7)", "1.0", "entry", None, "geom",
          "Moltiplicatore del diametro pancia automatico."),
    Param("belly_len", "Lung. pancia (mm)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("pipe_dp", "Contropressione media (bar)", "", "entry", None, "geom",
          "Vuoto = target del preset. Dimensiona lo spillo."),
    Param("stinger_d", "\u00d8 spillo (mm)", "", "entry", None, "geom",
          "Vuoto = automatico dalla portata."),
    Param("stinger_len", "Lung. spillo (mm)", "", "entry", None, "geom",
          "Vuoto = automatico."),
    Param("calib", "Taratura lunghezza (%)", "0", "entry", None, "geom",
          "Correzione percentuale della lunghezza accordata."),
]


# ---------------------------------------------------------------- seme mappa
def build_map_from_params(params):
    """Progetto fasature iniziale coerente con i campi motore (passo 2)."""
    cc = _num(params, "cc", 5, 2000)
    stroke = _num(params, "stroke", 10, 200)
    rod = _num(params, "rod_len", 20, 400)
    ex_dur = _num(params, "ex_dur", 120, 260)
    tr_dur = _num(params, "tr_dur", 80, 250)
    ex_area = _num(params, "ex_area", 20, 10000)
    bore = math.sqrt(4.0 * cc * 1000.0 / (math.pi * stroke))
    ex_top = fas.crown_height_for_duration(ex_dur, stroke, rod)
    ex_height = stroke - ex_top
    tr_top = fas.crown_height_for_duration(tr_dur, stroke, rod)
    tr_height = stroke - tr_top
    if ex_height <= 1e-6 or tr_height <= 1e-6:
        raise InputError("Fasature troppo basse: luce quasi inesistente.")
    radius = bore / 2.0
    ex_arc = ex_area / ex_height
    ex_width = (0.999 * bore if ex_arc >= math.pi * radius
                else max(0.5, 2.0 * radius * math.sin(ex_arc / (2.0 * radius))))
    tr_width = max(0.5, min(0.225 * bore, 0.98 * bore))

    def port(name, kind, angle, duration, width, height):
        return dict(nome=name, tipo=kind, angolo=angle, durata=duration,
                    larghezza=width, larghezza_inf=width, spostamento_inf=0.0,
                    altezza=height, finestre=1, traversino=0.0,
                    raggio_sup=0.0, raggio_inf=0.0, tetto="piatto", sagitta=0.0)

    return dict(
        cilindro=dict(alesaggio=bore, corsa=stroke, biella=rod, piano_cielo=0.8),
        luci=[port("Scarico", "scarico", 0.0, ex_dur, ex_width, ex_height),
              port("Travaso DX", "travaso", 110.0, tr_dur, tr_width, tr_height),
              port("Travaso SX", "travaso", -110.0, tr_dur, tr_width, tr_height)],
    )


# ---------------------------------------------------------------- motore nuovo
def compute_scarico(params, mappa):
    """Cascata 1-5. 'mappa' e' il progetto fasature grezzo (fonte obbligatoria)."""
    warns = []

    def add(level, text):
        warns.append((level, text))

    # passo 1: cilindrata, precompressione, ambiente -> miscela
    cc = _num(params, "cc", 5, 2000)
    stroke = _num(params, "stroke", 10, 200)
    rod = _num(params, "rod_len", 20, 400)
    ambient = _num(params, "ambient_t", -40, 60, optional=True, default=20.0)
    ccr = CCR_PRESET.get(params.get("crank_comp"), 1.35)
    usage = USAGE_KEY.get(params.get("mode"), "pista")
    preset = USAGE[usage]
    rho_amb = P_AMB / (R_GAS * (ambient + 273.15))
    v_carter = cc / (ccr - 1.0)
    p_to_bar = P_AMB * (ccr ** POLYTROPIC_N) / 1e5
    dr = _num(params, "dr", 0.3, 1.3, optional=True,
              default=min(1.15, preset["dr"] * (ccr / 1.35) ** 0.5))

    # passo 2: mappa fasature obbligatoria
    if not isinstance(mappa, dict):
        raise InputError("Passo 2 obbligatorio: crea o carica la mappa fasature "
                         "(pulsante 'Mappa fasature' o 'Carica mappa').")
    book = fas.compute_project(mappa)
    cyl = book["cilindro"]
    luci = book["luci"]
    exhaust = next((p for p in luci if p["tipo"] == "scarico"), None)
    transfers = [p for p in luci if p["tipo"] in ("travaso", "booster")]
    if exhaust is None:
        raise InputError("La mappa fasature non contiene una luce di scarico.")
    bore_map = cyl["alesaggio"]
    stroke_map = cyl["corsa"]
    rod_map = cyl["biella"]
    cc_map = math.pi * bore_map * bore_map * stroke_map / 4000.0
    if abs(cc_map - cc) / cc > 0.03:
        add("warn", f"Cilindrata campi {cc:.1f} cc vs mappa {cc_map:.1f} cc: "
                    "allinea alesaggio/corsa o la mappa.")

    # passo 3: dalla mappa aree, time-area, gradi, blowdown
    ex_law = fas.opening_law(exhaust, cyl)
    tr_laws = [fas.opening_law(p, cyl) for p in transfers]
    ex_area = exhaust["area_mm2"]
    tr_area = sum(p["area_mm2"] for p in transfers)
    n_tr = len(transfers)
    ex_int = ex_law["area_integrale"]
    tr_int = sum(l["area_integrale"] for l in tr_laws)
    ex_open = ex_law["apertura"]
    tr_open = min((l["apertura"] for l in tr_laws), default=ex_open)
    blowdown = tr_open - ex_open
    bd_int = 0.0
    ang, aree = ex_law["angoli"], ex_law["aree"]
    for i in range(len(ang) - 1):
        lo, hi = max(ang[i], ex_open), min(ang[i + 1], tr_open)
        if hi > lo:
            bd_int += (aree[i] + aree[i + 1]) / 2.0 * (hi - lo)
    d_port = math.sqrt(4.0 * ex_area / math.pi)
    if not transfers:
        add("warn", "Mappa senza travasi: blowdown e time-area travasi non valutabili.")

    # passo 4: regime target + utilizzo -> temperatura gas e target
    rpm = _num(params, "target_rpm", 2000, 30000, optional=True, default=preset["rpm"])
    t_gas = _num(params, "egt_meas", 200, 900, optional=True, default=preset["t_gas"])
    ta_ex = ex_int / (6.0 * rpm * 100.0 * cc)
    ta_tr = tr_int / (6.0 * rpm * 100.0 * cc)
    ta_bd = bd_int / (6.0 * rpm * 100.0 * cc)
    mdot = rho_amb * (cc * 1e-6) * (rpm / 60.0) * dr * (1.0 + 1.0 / AFR)

    # passo 5: costanti per cilindrata + utilizzo -> geometria
    g = geo_constants(cc, usage)
    calib = _num(params, "calib", -20, 20, optional=True, default=0.0)
    flange_d = _num(params, "flange_d", 8, 150)
    int_duct = _num(params, "int_duct", 0, 300)
    dp = _num(params, "pipe_dp", 0.02, 0.5, optional=True, default=preset["dp"])
    belly_factor = _num(params, "belly_factor", 0.5, 2.0, optional=True, default=1.0)
    belly_ovr = _num(params, "belly_d", 20, 400, optional=True)
    stinger_ovr = _num(params, "stinger_d", 4, 80, optional=True)
    hdr_len_ovr = _num(params, "hdr_len", 10, 600, optional=True)
    baffle_ovr = _num(params, "baffle_angle", 3, 30, optional=True)

    t_eff_k = (t_gas - WAVE_TEMP_DROP_C) + 273.15
    a_eff = math.sqrt(GAMMA * R_GAS * t_eff_k) * (1.0 - WAVE_FRICTION)
    ex_dur = ex_law["durata_max"]
    tuned_len = ex_dur * a_eff * 1000.0 / (12.0 * rpm) * (1.0 + calib / 100.0)
    x_eo = fas.piston_x(ex_open, stroke_map, rod_map)
    h_port = stroke_map - x_eo
    leg = h_port + int_duct
    build_len = tuned_len - leg

    flange_ideal = 2.0 * math.sqrt(cc * rpm / FLANGE_K) * 10.0
    flange_ratio = flange_d / flange_ideal
    d_hend = max(flange_d * 1.05, d_port * 1.25)
    hdr_ext = hdr_len_ovr - leg if hdr_len_ovr is not None else g["hdr_mult"] * d_port
    hdr_ext = max(10.0, hdr_ext)
    belly_d = (belly_ovr if belly_ovr is not None
               else d_port * g["belly_ratio"] * belly_factor)
    belly_len = g["belly_frac"] * tuned_len
    baffle_angle = baffle_ovr if baffle_ovr is not None else g["baffle"]

    # spillo dalla portata (pezzo mancante: coeff. efflusso + contropressione)
    t_st_k = (t_gas - STINGER_TEMP_DROP_C) + 273.15
    dp_pa = dp * 1e5
    rho_st = (P_AMB + dp_pa) / (R_GAS * t_st_k)
    a_req = mdot / (CD_STINGER * math.sqrt(2.0 * rho_st * dp_pa))
    stinger_d = stinger_ovr if stinger_ovr is not None else math.sqrt(4.0 * a_req / math.pi) * 1000.0
    st_clamped = not 4.0 <= stinger_d <= 60.0
    stinger_d = min(60.0, max(4.0, stinger_d))
    stinger_len = g["st_len"] * stinger_d

    belly_original = belly_d
    for _ in range(60):
        baffle_len = (belly_d - stinger_d) / 2.0 / math.tan(math.radians(baffle_angle))
        baffle_start = tuned_len - 0.5 * baffle_len
        belly_start = baffle_start - belly_len
        diff_len = belly_start - (leg + hdr_ext)
        if diff_len <= 1.0:
            raise InputError("Lunghezza accordata troppo corta per collettore+pancia: "
                             "alza il regime o accorcia il collettore.")
        diff_angle = math.degrees(math.atan2((belly_d - d_hend) / 2.0, diff_len))
        if diff_angle <= g["diff_max"] or belly_ovr is not None:
            break
        belly_d *= 0.98
        if belly_d < max(20.0, 2.10 * d_port):
            raise InputError("Diffusore troppo ripido: nessuna pancia automatica realizzabile.")
    else:
        raise InputError("Impossibile ridurre il diffusore sotto il limite.")
    if belly_d < belly_original - 1e-9:
        add("warn", f"Pancia ridotta da {belly_original:.1f} a {belly_d:.1f} mm per tenere "
                    f"il diffusore sotto {g['diff_max']:.0f} gradi/lato.")
    total_len = build_len + 0.5 * baffle_len + stinger_len

    def rpm_at(x):
        return ex_dur * a_eff * 1000.0 / (12.0 * x) if x > 0 else 0.0
    rpm_lo = rpm_at(tuned_len + 0.5 * baffle_len)
    rpm_hi = rpm_at(tuned_len - 0.5 * baffle_len)

    sections = [
        dict(name="Collettore", d1=flange_d, d2=d_hend, len=hdr_ext),
        dict(name="Diffusore", d1=d_hend, d2=belly_d, len=diff_len),
        dict(name="Pancia", d1=belly_d, d2=belly_d, len=belly_len),
        dict(name="Controcono", d1=belly_d, d2=stinger_d, len=baffle_len),
        dict(name="Spillo", d1=stinger_d, d2=stinger_d, len=stinger_len),
    ]
    pos = 0.0
    volume_mm3 = 0.0
    for s in sections:
        s["pos"] = pos
        s["angle"] = math.degrees(math.atan2((s["d2"] - s["d1"]) / 2.0, s["len"]))
        r1, r2 = s["d1"] / 2.0, s["d2"] / 2.0
        volume_mm3 += math.pi * s["len"] / 3.0 * (r1 * r1 + r1 * r2 + r2 * r2)
        pos += s["len"]
    volume_l = volume_mm3 / 1e6

    t_end = t_gas - STINGER_TEMP_DROP_C - 25.0
    k_cool = math.log((t_gas - ambient) / (t_st_k - 273.15 - ambient)) / max(1.0, pos - stinger_len)
    profile = []
    x = 0.0
    for d1, d2, ln in [(d_port, flange_d, leg)] + [(s["d1"], s["d2"], s["len"]) for s in sections]:
        steps = max(2, int(ln / 10.0))
        for i in range(steps + 1):
            px = x + ln * i / steps
            pd = d1 + (d2 - d1) * i / steps
            temp = ambient + (t_gas - ambient) * math.exp(-k_cool * max(0.0, px - leg))
            point = [round(px, 1), round(pd, 2), round(temp, 1)]
            if profile and abs(point[0] - profile[-1][0]) < 1e-9:
                profile[-1] = point
            else:
                profile.append(point)
        x += ln

    # verifiche
    if ta_ex < preset["ta_ex"]:
        add("warn", f"Time-area scarico {ta_ex:.3e} s/cm = {ta_ex/preset['ta_ex']*100:.0f}% "
                    f"del target {preset['ta_ex']:.2e}: allarga la luce o alza la fasatura.")
    else:
        add("ok", f"Time-area scarico {ta_ex:.3e} s/cm >= target {preset['ta_ex']:.2e}.")
    if ta_bd < preset["ta_bd"]:
        add("warn", f"Time-area blowdown {ta_bd:.3e} s/cm sotto target {preset['ta_bd']:.2e}: "
                    "la pressione non scende abbastanza prima dei travasi.")
    if not 25.0 <= blowdown <= 40.0:
        add("warn", f"Blowdown {blowdown:.0f} gradi fuori dal campo tipico 25-40.")
    else:
        add("ok", f"Blowdown {blowdown:.0f} gradi nel campo tipico.")
    if flange_ratio > 1.10 or flange_ratio < 0.90:
        add("warn", f"Flangia {flange_d:.1f} mm vs ideale {flange_ideal:.1f} mm "
                    f"({flange_ratio:.2f}): verifica l'attacco reale.")
    if diff_angle > g["diff_max"]:
        add("warn", f"Diffusore {diff_angle:.1f} gradi/lato oltre {g['diff_max']:.0f}.")
    piston_speed = 2.0 * stroke_map * 1e-3 * rpm / 60.0
    if piston_speed > 22.0:
        add("warn", f"Velocita' media pistone {piston_speed:.1f} m/s oltre i limiti tipici.")
    if st_clamped:
        add("warn", "Spillo automatico fuori limiti 4-60 mm: limitato al bordo.")
    add("info", f"Portata miscela {mdot*1000:.1f} g/s con DR {dr:.2f} e precompressione "
                f"{ccr:.2f} (pressione carter ai travasi ~{p_to_bar:.2f} bar).")
    add("info", f"Mappa fasature: {n_tr} travasi, area scarico {ex_area:.0f} mm2, "
                f"area travasi {tr_area:.0f} mm2, blowdown {blowdown:.0f} gradi.")
    add("warn", "Predimensionamento non validato al banco: mancano onde di pressione, "
                "EGT reale e prove. Il modello e' fisico semplificato, non una certificazione.")

    results = dict(
        tuned_length_theory=tuned_len, tuned_length_build=build_len,
        total_length=total_len,
        belly_diameter=belly_d, stinger_diameter=stinger_d, diffuser_angle=diff_angle,
        egt_flange=t_gas, egt_stinger=t_st_k - 273.15, wave_speed=a_eff, tuned_rpm=rpm,
        pipe_dp_bar=dp, volume_l=volume_l, rpm_lo=rpm_lo, rpm_hi=rpm_hi,
        time_area_exhaust=ta_ex, time_area_transfer=ta_tr, time_area_blowdown=ta_bd,
        blowdown_deg=blowdown, n_transfers=n_tr, ex_area=ex_area, tr_area=tr_area,
        mdot_gs=mdot * 1000.0, ccr=ccr, p_to_bar=p_to_bar, dr=dr,
        flange_ideal_diameter=flange_ideal, header_ideal_ratio=flange_ratio,
    )
    return dict(engine="scheda1_cascata", parameters=dict(params), results=results,
                sections=sections, profile=profile, warnings=warns,
                timing=dict(ex=ex_law, tr=tr_laws, blowdown=(ex_open, tr_open),
                            ec=ex_law["chiusura"], pmi=180.0),
                derived=dict(bore=bore_map, leg=leg, d_port=d_port, cc_map=cc_map))


def format_report(data):
    r = data["results"]
    lines = [
        "SCARICO 2T - motore a cascata (scheda 1)",
        f"Accordo: {r['tuned_length_theory']:.1f} mm (pistone->riflessione); "
        f"costruttiva {r['tuned_length_build']:.1f} mm (flangia->riflessione); "
        f"totale fino a fine spillo {r['total_length']:.1f} mm.",
        f"Regime {r['tuned_rpm']:.0f} RPM; banda {r['rpm_lo']:.0f}-{r['rpm_hi']:.0f}; "
        f"velocita' onda {r['wave_speed']:.0f} m/s.",
        f"Pancia {r['belly_diameter']:.1f} mm; spillo {r['stinger_diameter']:.1f} mm; "
        f"diffusore {r['diffuser_angle']:.1f} gradi/lato; volume {r['volume_l']:.2f} L.",
        f"EGT flangia {r['egt_flange']:.0f} C -> spillo {r['egt_stinger']:.0f} C; "
        f"contropressione {r['pipe_dp_bar']:.3f} bar.",
        f"Time-area: scarico {r['time_area_exhaust']:.3e}, travasi {r['time_area_transfer']:.3e}, "
        f"blowdown {r['time_area_blowdown']:.3e} s/cm.",
        f"Mappa: {r['n_transfers']} travasi, scarico {r['ex_area']:.0f} mm2, "
        f"travasi {r['tr_area']:.0f} mm2, blowdown {r['blowdown_deg']:.0f} gradi.",
        f"Miscela: {r['mdot_gs']:.1f} g/s, DR {r['dr']:.2f}, precompressione {r['ccr']:.2f}, "
        f"carter ai travasi ~{r['p_to_bar']:.2f} bar.",
        "",
        "Sezioni (da flangia):",
    ]
    for s in data["sections"]:
        lines.append(f"  {s['name']:<11} {s['d1']:6.1f} -> {s['d2']:6.1f} mm  "
                     f"L {s['len']:6.1f}  pos {s['pos']:6.1f}  {s['angle']:5.1f} gradi/lato")
    lines.append("")
    for level, text in data["warnings"]:
        lines.append(f"[{level}] {text}")
    return "\n".join(lines)


# ---------------------------------------------------------------- UI helpers
def bind_wheel_scroll(container, canvas):
    def _wheel(event):
        try:
            widget = container.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        while widget is not None and widget is not container:
            widget = widget.master
        if widget is None:
            return
        num = getattr(event, "num", 0)
        if num == 4:
            step = -1
        elif num == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1
        canvas.yview_scroll(step, "units")

    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        container.bind_all(sequence, _wheel, add="+")


class ToolTip:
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
        tk.Label(self.tip, text=self.text, justify="left", background="#FFFDE7",
                 relief="solid", borderwidth=1, font=("Segoe UI", 9),
                 wraplength=340, padx=6, pady=4).pack()

    def _hide(self, _event=None):
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


def temp_color(temp, lo, hi):
    frac = 0.0 if hi <= lo else min(1.0, max(0.0, (temp - lo) / (hi - lo)))
    stops = [(0.0, (33, 102, 172)), (0.5, (255, 255, 191)), (1.0, (215, 48, 39))]
    for (f0, c0), (f1, c1) in zip(stops, stops[1:]):
        if frac <= f1:
            t = 0.0 if f1 == f0 else (frac - f0) / (f1 - f0)
            rgb = [int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3)]
            return "#%02x%02x%02x" % tuple(rgb)
    return "#d73027"


class SchedaEspansioneUI:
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

    def __init__(self, parent):
        self.parent = parent
        self.vars = {}
        self.mappa = None
        self.editor = None
        self.calculated_data = None
        self.var_auto = tk.BooleanVar(value=False)
        self.var_true_scale = tk.BooleanVar(value=True)
        self._build_ui()
        self._draw_placeholders()
        self._show_interface_notice()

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
                   command=self.on_calculate_pressed).pack(fill=tk.X, padx=8, pady=(0, 4))
        row2 = ttk.Frame(bar)
        row2.pack(fill=tk.X, padx=8)
        ttk.Button(row2, text="Ripristina esempio 77 cc",
                   command=self.reset_defaults).pack(side=tk.LEFT)
        ttk.Button(row2, text="Carica progetto (.json)",
                   command=self.load_project_file).pack(side=tk.LEFT, padx=6)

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

        mapframe = ttk.LabelFrame(inner, text=" Mappa fasature (passo 2 - obbligatoria) ",
                                  style="Section.TLabelframe")
        mapframe.pack(fill=tk.X, padx=8, pady=5)
        actions = ttk.Frame(mapframe)
        actions.pack(fill=tk.X, padx=4, pady=2)
        ttk.Button(actions, text="Mappa fasature (editor)", style="Primary.TButton",
                   command=self.open_map_editor).pack(side=tk.LEFT)
        ttk.Button(actions, text="Carica mappa (.json)",
                   command=self.load_map_file).pack(side=tk.LEFT, padx=6)
        self.map_status = tk.StringVar(value="Nessuna mappa: creala con l'editor o carica un JSON.")
        ttk.Label(mapframe, textvariable=self.map_status, style="Info.TLabel",
                  wraplength=560, justify="left").pack(anchor="w", padx=6, pady=(0, 4))

        for group_key, group_title in GROUPS:
            frame = ttk.LabelFrame(inner, text=f" {group_title} ", style="Section.TLabelframe")
            frame.pack(fill=tk.X, padx=8, pady=5)
            grid = ttk.Frame(frame)
            grid.pack(fill=tk.X, padx=4, pady=2)
            row, slot = 0, 0
            for spec in [p for p in PARAM_SPECS if p.group == group_key]:
                var = tk.StringVar(value=spec.default)
                self.vars[spec.key] = var
                wide = spec.kind == "combo" and max(len(c) for c in spec.choices) > 18
                if wide and slot == 1:
                    row += 1
                    slot = 0
                col = slot * 2
                label = ttk.Label(grid, text=spec.label + ":")
                label.grid(row=row, column=col, sticky="w", padx=5, pady=4)
                if spec.kind == "entry":
                    widget = ttk.Entry(grid, textvariable=var, width=12, justify="right")
                else:
                    widget = ttk.Combobox(grid, textvariable=var, values=spec.choices,
                                          state="readonly", width=34 if wide else 16)
                widget.grid(row=row, column=col + 1, sticky="w", padx=5, pady=4,
                            columnspan=3 if wide else 1)
                ToolTip(label, spec.tip)
                ToolTip(widget, spec.tip)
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
        self.btn_export = ttk.Button(bar, text="ESPORTA PROGETTO (.JSON)",
                                     style="Success.TButton", state=tk.DISABLED,
                                     command=self.export_json)
        self.btn_export.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        self.btn_report = ttk.Button(bar, text="Salva report (.txt)", state=tk.DISABLED,
                                     command=self.export_report)
        self.btn_report.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_csv = ttk.Button(bar, text="Tabella sezioni (.csv)", state=tk.DISABLED,
                                  command=self.export_csv)
        self.btn_csv.pack(side=tk.LEFT, padx=(0, 4))

        cards = ttk.Frame(right)
        cards.pack(side=tk.TOP, fill=tk.X, padx=2, pady=(2, 4))
        self.kpi = {}
        self.kpi_caption = {}
        for index, (key, caption) in enumerate(self.KPI):
            card = tk.Frame(cards, bg="white", highlightbackground="#CFD8DC", highlightthickness=1)
            card.grid(row=index // 4, column=index % 4, sticky="nsew", padx=3, pady=3)
            cards.columnconfigure(index % 4, weight=1, uniform="kpi")
            value = tk.Label(card, text="\u2013", font=("Segoe UI", 14, "bold"), bg="white", fg=ACCENT)
            value.pack(padx=8, pady=(5, 0))
            cap = tk.Label(card, text=caption, font=("Segoe UI", 8), bg="white",
                           fg="#546E7A", wraplength=190)
            cap.pack(padx=8, pady=(0, 5))
            card.bind("<Configure>", lambda e, lb=cap: lb.configure(wraplength=max(80, e.width - 16)))
            self.kpi[key] = value
            self.kpi_caption[key] = cap

        frame_chk = ttk.LabelFrame(right, text=" Verifiche & suggerimenti ", style="Section.TLabelframe")
        frame_chk.pack(side=tk.TOP, fill=tk.X, padx=2, pady=4)
        self.txt_checks = tk.Text(frame_chk, height=9, wrap="word", font=("Segoe UI", 9),
                                  bd=0, bg="#FAFAFA", padx=8, pady=6, state=tk.DISABLED)
        scroll = ttk.Scrollbar(frame_chk, orient="vertical", command=self.txt_checks.yview)
        self.txt_checks.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt_checks.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0), pady=4)
        for level, color in LEVEL_COLOR.items():
            self.txt_checks.tag_configure(level, foreground=color)

        notebook = ttk.Notebook(right)
        notebook.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=2, pady=4)
        tab_profile = ttk.Frame(notebook)
        tab_timing = ttk.Frame(notebook)
        tab_sections = ttk.Frame(notebook)
        tab_report = ttk.Frame(notebook)
        notebook.add(tab_profile, text=" Profilo e temperatura ")
        notebook.add(tab_timing, text=" Diagramma di fase ")
        notebook.add(tab_sections, text=" Tabella sezioni ")
        notebook.add(tab_report, text=" Report ")
        top = ttk.Frame(tab_profile)
        top.pack(fill=tk.X)
        ttk.Checkbutton(top, text="Proporzioni reali (altezze non esagerate)",
                        variable=self.var_true_scale, command=self._draw_profile).pack(
            side=tk.LEFT, padx=6, pady=2)
        self.cv_profile = tk.Canvas(tab_profile, bg="#FFFFFF", highlightthickness=1,
                                    highlightbackground="#CFD8DC")
        self.cv_profile.pack(fill=tk.BOTH, expand=True, padx=4, pady=(2, 4))
        self.cv_timing = tk.Canvas(tab_timing, bg="#FFFFFF", highlightthickness=1,
                                   highlightbackground="#CFD8DC")
        self.cv_timing.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.cv_profile.bind("<Configure>", lambda e: self._draw_profile())
        self.cv_timing.bind("<Configure>", lambda e: self._draw_timing())

        columns = [("sec", "Sezione", 140, "w"), ("d1", "\u00d8 inizio (mm)", 90, "e"),
                   ("d2", "\u00d8 fine (mm)", 85, "e"), ("len", "Lunghezza (mm)", 100, "e"),
                   ("ang", "Angolo/lato (\u00b0)", 85, "e"), ("pos", "Da flangia (mm)", 100, "e")]
        self.tree = ttk.Treeview(tab_sections, columns=[c[0] for c in columns],
                                 show="headings", height=12)
        for key, title, width, anchor in columns:
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, stretch=True)
        self.tree.tag_configure("odd", background="#F4F7FB")
        self.tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.txt_summary = tk.Text(tab_report, font=("Consolas", 10), bg="#1E1E1E",
                                   fg="#00FFCC", insertbackground="white", bd=0, padx=10, pady=10)
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

    # ---------------- mappa fasature ----------------
    def _params(self):
        return {key: var.get() for key, var in self.vars.items()}

    def _current_map(self):
        if self.editor is not None:
            try:
                if self.editor.root.winfo_exists():
                    return self.editor._project_data()
            except tk.TclError:
                self.editor = None
        return self.mappa

    def open_map_editor(self):
        try:
            seed = self._current_map() or build_map_from_params(self._params())
        except (InputError, fas.InputError) as error:
            messagebox.showerror("Mappa fasature", str(error))
            return
        top = tk.Toplevel(self.parent)
        top.transient(self.parent.winfo_toplevel())
        top.title("Mappa fasature 1:1 (passo 2)")
        try:
            self.editor = fas.FasatureApp(top, project=seed)
        except Exception as error:
            top.destroy()
            self.editor = None
            messagebox.showerror("Mappa fasature", f"Impossibile aprire l'editor:\n{error}")
            return
        self.map_status.set("Editor aperto: modella le luci, poi premi CALCOLA nella scheda 1.")

    def load_map_file(self):
        path = filedialog.askopenfilename(filetypes=[("Mappa fasature", "*.json")])
        if not path:
            return
        try:
            self.mappa = fas.load_project(path)
            self.editor = None
        except (fas.InputError, OSError, ValueError) as error:
            messagebox.showerror("Carica mappa", str(error))
            return
        self._update_map_status()

    def _update_map_status(self):
        m = self._current_map()
        if not m:
            self.map_status.set("Nessuna mappa: creala con l'editor o carica un JSON.")
            return
        try:
            book = fas.compute_project(m)
        except fas.InputError as error:
            self.map_status.set(f"Mappa non valida: {error}")
            return
        n_tr = sum(1 for p in book["luci"] if p["tipo"] in ("travaso", "booster"))
        ex = next((p for p in book["luci"] if p["tipo"] == "scarico"), None)
        area = ex["area_mm2"] if ex else 0.0
        self.map_status.set(f"Mappa pronta: {n_tr} travasi, scarico {area:.0f} mm2, "
                            f"alesaggio {book['cilindro']['alesaggio']:.1f} mm.")

    # ---------------- calcolo ----------------
    def on_calculate_pressed(self):
        params = self._params()
        mappa = self._current_map()
        if mappa is None:
            self._write_checks([("err", "Passo 2 obbligatorio: crea la mappa con 'Mappa fasature' "
                                        "o carica un JSON con 'Carica mappa', poi ricalcola.")])
            return
        try:
            data = compute_scarico(params, mappa)
        except (InputError, fas.InputError) as error:
            self._write_checks([("err", str(error))])
            return
        self.calculated_data = data
        self._update_map_status()
        self._refresh_outputs()
        for btn in (self.btn_export, self.btn_report, self.btn_csv):
            btn.config(state=tk.NORMAL)

    def _refresh_outputs(self):
        data = self.calculated_data
        if not data:
            return
        r = data["results"]
        self.kpi["tuned"].config(text=f"{r['tuned_length_theory']:.0f} mm")
        self.kpi["build"].config(text=f"{r['tuned_length_build']:.0f} mm")
        self.kpi["belly"].config(text=f"\u00d8 {r['belly_diameter']:.1f}")
        self.kpi["stinger"].config(text=f"\u00d8 {r['stinger_diameter']:.1f}")
        self.kpi["diff"].config(text=f"{r['diffuser_angle']:.1f}\u00b0/lato")
        self.kpi["egt"].config(text=f"{r['egt_flange']:.0f} \u2192 {r['egt_stinger']:.0f} \u00b0C")
        self.kpi["band"].config(text=f"{r['rpm_lo']/1000:.1f}\u2013{r['rpm_hi']/1000:.1f}k")
        self.kpi["vol"].config(text=f"{r['volume_l']:.2f} L")
        self._write_checks(data["warnings"])
        self._draw_profile()
        self._draw_timing()
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(data["sections"]):
            self.tree.insert("", tk.END, values=(s["name"], f"{s['d1']:.1f}", f"{s['d2']:.1f}",
                                                f"{s['len']:.1f}", f"{s['angle']:.1f}",
                                                f"{s['pos']:.1f}"),
                             tags=("odd",) if i % 2 else ())
        self.txt_summary.delete("1.0", tk.END)
        self.txt_summary.insert("1.0", format_report(data))

    def _write_checks(self, lines):
        self.txt_checks.configure(state=tk.NORMAL)
        self.txt_checks.delete("1.0", tk.END)
        for level, text in lines:
            self.txt_checks.insert(tk.END, "- " + text + "\n", level)
        self.txt_checks.configure(state=tk.DISABLED)

    def reset_defaults(self):
        for spec in PARAM_SPECS:
            self.vars[spec.key].set(spec.default)
        self.calculated_data = None
        self._show_interface_notice()
        self._draw_placeholders()

    def load_project_file(self):
        path = filedialog.askopenfilename(filetypes=[("Progetto", "*.json")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except (OSError, ValueError) as error:
            messagebox.showerror("Carica progetto", str(error))
            return
        params = payload.get("parameters", payload)
        for key, var in self.vars.items():
            if key in params:
                var.set("" if params[key] is None else str(params[key]))
        if "mappa" in payload:
            self.mappa = payload["mappa"]
        self.on_calculate_pressed()

    # ---------------- export ----------------
    def export_json(self):
        if not self.calculated_data:
            return
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            filetypes=[("Progetto", "*.json")])
        if not path:
            return
        payload = dict(self.calculated_data)
        payload["mappa"] = self._current_map()
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)

    def export_report(self):
        if not self.calculated_data:
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                            filetypes=[("Report", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(format_report(self.calculated_data))

    def export_csv(self):
        if not self.calculated_data:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("sezione;d1;d2;lunghezza;angolo;pos\n")
            for s in self.calculated_data["sections"]:
                handle.write(f"{s['name']};{s['d1']:.2f};{s['d2']:.2f};"
                             f"{s['len']:.2f};{s['angle']:.2f};{s['pos']:.2f}\n")

    # ---------------- disegni ----------------
    def _show_interface_notice(self):
        self._write_checks([
            ("info", "Scheda 1: interfaccia + motore a cascata. Passo 2 obbligatorio: mappa fasature."),
            ("info", "Crea la mappa con l'editor o carica un JSON, poi premi CALCOLA."),
        ])

    def _draw_placeholders(self):
        for cv, title in ((self.cv_profile, "Profilo dell'espansione e temperatura"),
                          (self.cv_timing, "Diagramma di fase")):
            cv.delete("all")
            w = max(cv.winfo_width(), 320)
            h = max(cv.winfo_height(), 180)
            cv.create_rectangle(20, 20, w - 20, h - 20, outline="#CFD8DC")
            cv.create_text(w / 2, h / 2 - 10, text=title, fill="#78909C",
                           font=("Segoe UI", 12, "bold"))
            cv.create_text(w / 2, h / 2 + 14, text="In attesa di mappa fasature + calcolo",
                           fill="#B0BEC5", font=("Segoe UI", 9))

    def _draw_profile(self):
        cv = self.cv_profile
        cv.delete("all")
        data = self.calculated_data
        if not data:
            self._draw_placeholders()
            return
        prof = data["profile"]
        w = max(cv.winfo_width(), 320)
        h = max(cv.winfo_height(), 180)
        x_max = prof[-1][0]
        d_max = max(p[1] for p in prof)
        temps = [p[2] for p in prof]
        lo, hi = min(temps), max(temps)
        mx, my = 40, 30
        sx = (w - 2 * mx) / x_max
        sy = (h - 2 * my) / d_max
        cy = h / 2
        for i in range(len(prof) - 1):
            x0, d0, t0 = prof[i]
            x1, d1, t1 = prof[i + 1]
            poly = [mx + x0 * sx, cy - d0 / 2 * sy, mx + x1 * sx, cy - d1 / 2 * sy,
                    mx + x1 * sx, cy + d1 / 2 * sy, mx + x0 * sx, cy + d0 / 2 * sy]
            cv.create_polygon(poly, fill=temp_color((t0 + t1) / 2, lo, hi), outline="")
        cv.create_line(mx, cy, mx + x_max * sx, cy, fill="#37474F", dash=(4, 3))
        cv.create_text(w / 2, 14, text="Profilo dal pistone - colore = temperatura gas",
                       fill="#37474F", font=("Segoe UI", 9, "bold"))
        cv.create_text(60, h - 12, text=f"{hi:.0f} C", fill="#C62828", font=("Segoe UI", 8))
        cv.create_text(w - 60, h - 12, text=f"{lo:.0f} C", fill="#1565C0", font=("Segoe UI", 8))

    def _draw_timing(self):
        cv = self.cv_timing
        cv.delete("all")
        data = self.calculated_data
        if not data:
            self._draw_placeholders()
            return
        t = data["timing"]
        w = max(cv.winfo_width(), 320)
        h = max(cv.winfo_height(), 180)
        mx, my = 46, 26
        sx = (w - 2 * mx) / 360.0
        all_areas = t["ex"]["aree"] + [a for law in t["tr"] for a in law["aree"]]
        a_max = max(all_areas) or 1.0
        sy = (h - 2 * my) / a_max

        def X(a):
            return mx + a * sx

        def Y(a):
            return h - my - a * sy

        b0, b1 = t["blowdown"]
        cv.create_rectangle(X(b0), my, X(b1), h - my, fill="#FDEDEC", outline="")
        for law, color in [(t["ex"], "#B03A2E")] + [(l, "#1F618D") for l in t["tr"]]:
            pts = []
            for a, area in zip(law["angoli"], law["aree"]):
                pts += [X(a), Y(area)]
            cv.create_line(pts, fill=color, width=2)
        cv.create_line(X(180), my, X(180), h - my, fill="#111827", dash=(4, 3))
        cv.create_text(X(180), my - 8, text="PMI", fill="#111827", font=("Segoe UI", 8))
        cv.create_text(X((b0 + b1) / 2), my + 8, text="blowdown", fill="#B03A2E",
                       font=("Segoe UI", 8))
        cv.create_line(mx, h - my, w - mx, h - my, fill="#37474F")
        cv.create_line(mx, my, mx, h - my, fill="#37474F")
        for a in range(0, 361, 90):
            cv.create_text(X(a), h - my + 12, text=str(a), fill="#546E7A", font=("Segoe UI", 8))
        cv.create_text(w / 2, 12, text="Area aperta (mm2) vs angolo manovella - rosso scarico, blu travasi",
                       fill="#37474F", font=("Segoe UI", 9, "bold"))


def setup_styles(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 9))
    style.configure("TNotebook.Tab", padding=(14, 6), font=("Segoe UI", 10))
    style.configure("Section.TLabelframe", padding=8)
    style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"), foreground=ACCENT)
    style.configure("Info.TLabel", foreground="#607D8B", font=("Segoe UI", 8))
    style.configure("Title.TLabel", font=("Segoe UI", 11, "bold"), foreground="#263238")
    style.configure("Treeview", rowheight=24)
    style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
    for name, background, active in (("Primary", "#1E88E5", "#1565C0"),
                                     ("Success", "#43A047", "#2E7D32")):
        style.configure(f"{name}.TButton", background=background, foreground="white",
                        font=("Segoe UI", 10, "bold"), padding=(10, 7), borderwidth=0)
        style.map(f"{name}.TButton", background=[("disabled", "#B0BEC5"), ("active", active)],
                  foreground=[("disabled", "#ECEFF1")])
    style.configure("TButton", padding=(10, 6))


def main():
    root = tk.Tk()
    root.title("2T Suite - Scheda 1: Calcolo espansione (motore a cascata)")
    root.geometry("1560x980")
    root.minsize(1320, 820)
    setup_styles(root)
    notebook = ttk.Notebook(root)
    notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
    tab1 = ttk.Frame(notebook)
    notebook.add(tab1, text="1. Calcolo espansione")
    SchedaEspansioneUI(tab1)
    root.mainloop()


if __name__ == "__main__":
    main()
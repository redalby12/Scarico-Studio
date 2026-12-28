"""motore_v18_avanzato - dimensionamento espansioni 2T per sezioni, preset-driven.

Catena sequenziale: fasature -> onda accordata -> collettore -> pancia ->
stinger -> controcono -> diffusore multi-stadio (<=5.5 gradi/lato).
Riusa core verificati: diagramma_fasature (75/75 test), exhaust_model (21/21).
Helper portati da master_v13 (Darcy/orifizio) e motore_v16 (onda/layout).
Solo libreria standard. CLI: --calc; senza argomenti apre la GUI tkinter.
"""
import argparse
import bisect
import csv
import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass, field, asdict

import diagramma_fasature as fas
import exhaust_model as em

VERSION = 18
WAVE_TEMP_DROP_C = 90.0      # [CORRELAZIONE] v16: T efficace onda sotto T gas
WAVE_FRICTION = 0.04         # [CORRELAZIONE] v16: rallentamento onda effettiva
STINGER_T0_DROP_C = 115.0    # [STIMA] v16: raffreddamento fino allo spillo
MAX_STAGE_ANGLE = 5.5        # [VINCOLO] distacco strato limite, per lato
STAGE_FRAC = (0.12, 0.26, 0.31, 0.31)
STAGE_MULT = (0.45, 0.80, 1.10, 1.40)
DP_HIGH_BAR = 0.35           # oltre: il pistone scalda troppo
SIL_K = 1.0                  # K silenziatore (1 = nessuno)
CC_REF = 77.0                # riferimento AM6: sweet spot byte-identico a s=1
SCALE_EXP = 1.0 / 3.0        # similitudine geometrica: lunghezze ~ Vd^(1/3)
SEV_BELLY_CUT = 0.08         # oltre questo taglio-Ø scatta la leva pista; sotto, taglio storico che preserva il volume


class InputError(Exception):
    pass


def _num(value, label, lo, hi):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise InputError(f"{label}: valore richiesto.")
    if isinstance(value, str):
        value = value.strip().replace(",", ".")
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise InputError(f"{label}: numero richiesto.")
    if not math.isfinite(v):
        raise InputError(f"{label}: valore finito richiesto.")
    if not lo <= v <= hi:
        raise InputError(f"{label}: fuori intervallo ({lo:g}-{hi:g}).")
    return v


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _bisect(f, lo, hi, iters=50):
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        if f(mid) < 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def scala_cilindrata(cc):
    """Fattore di scala lineare per i clamp assoluti: (cc/77)^(1/3). s(77)=1."""
    return (cc / CC_REF) ** SCALE_EXP


@dataclass(frozen=True)
class Preset:
    nome: str
    rpm: float
    rpm_lo: float
    rpm_hi: float
    t_gas_c: float
    dr: float
    k_belly: float
    belly_frac: float
    beta_deg: float
    hdr_mult: float
    hdr_angle: float
    dp_bar: float
    st_len_mult: float
    ta_ex: float
    ta_bd: float


PRESETS = {
    "TROFEO_PISTA": Preset("TROFEO_PISTA", 12500, 11500, 13500, 680, 0.95,
                           2.9, 0.20, 14.0, 2.9, 0.5, 0.12, 12.0, 2.0e-4, 1.1e-5),
    "STRADA_SPORTIVA": Preset("STRADA_SPORTIVA", 10000, 9500, 10500, 520, 0.85,
                              2.8, 0.25, 12.0, 3.6, 2.1, 0.11, 12.6, 1.5e-4, 0.9e-5),
    "COPPIA_MEDI": Preset("COPPIA_MEDI", 8500, 8000, 9500, 480, 0.80,
                          2.5, 0.30, 10.0, 3.8, 2.1, 0.10, 13.0, 1.3e-4, 0.8e-5),
}


@dataclass
class InputMotore:
    cc: float = 77.0
    preset: str = "TROFEO_PISTA"
    rpm: float = None
    flange_d: float = 32.0
    t_gas_c: float = None
    ex_dur: float = 200.0
    tr_dur: float = 132.0
    ex_area: float = 506.0
    stroke: float = 39.2
    rod_len: float = 85.0
    deck: float = 0.8
    int_duct: float = 40.0    # condotto interno canna->flangia: AM6 ~35-42 mm (0 allunga l'espansione di ~4 cm)
    fasature_path: str = ""
    overrides: dict = field(default_factory=dict)


@dataclass
class Sezione:
    nome: str
    len_mm: float
    d_in_mm: float
    d_out_mm: float
    angolo_lato_deg: float
    volume_cc: float
    label: str = "STIMA"


@dataclass
class Risultato:
    preset: str
    sezioni: list
    warnings: list
    checks: dict
    totali: dict
    input: dict

    def to_dict(self):
        return dict(versione=VERSION, preset=self.preset,
                    sezioni=[asdict(s) for s in self.sezioni],
                    warnings=self.warnings, checks=self.checks,
                    totali=self.totali, input=self.input)


# ---------------------------------------------------------------- fisica portati
def stinger_effective_area(d_mm, length_mm, mdot, t_k, sil_k=SIL_K):
    """Porting master_v13:593. Darcy (laminare 64/Re, turbolento Haaland liscio)
    + Sutherland + Cd orifizio in serie. Ritorna area efficace m2."""
    d_m = d_mm * 1e-3
    mu = em.gas_props(t_k)[0]
    re = 4.0 * mdot / (math.pi * d_m * mu)
    friction = 64.0 / re if re < 2300.0 else (-1.8 * math.log10(6.9 / re)) ** -2
    resistance = sil_k ** 2 + em.CD_STINGER ** 2 * friction * length_mm / d_mm
    return math.pi * d_m ** 2 / (4.0 * math.sqrt(resistance))


def orifice_dp(mdot, t0, area_m2):
    """Porting master_v13:585 (solleva, non clamp silenzioso)."""
    if em.orifice_flux_pulsed(5.0e5, t0) * area_m2 < mdot:
        raise InputError("Spillo insufficiente: la portata richiederebbe oltre 5 bar, "
                         "fuori dal modello. Aumenta il diametro.")
    return _bisect(lambda dp: em.orifice_flux_pulsed(dp, t0) * area_m2 - mdot, 0.0, 5.0e5, 40)


def diffuser_stage_angles(th_avg, max_stage=MAX_STAGE_ANGLE):
    """Porting exhaust_model:399 con cap parametrico (default 5.5, originale 11).
    4 stadi progressivi con media pesata dei tan conservata."""
    target = math.tan(math.radians(th_avg))

    def stages(w):
        mults = [1.0 + w * (mm - 1.0) for mm in STAGE_MULT]

        def f(s):
            return sum(fr * math.tan(math.radians(s * mm * th_avg))
                       for fr, mm in zip(STAGE_FRAC, mults)) - target
        s = _bisect(f, 0.2, 2.0, 60)
        return tuple(s * mm * th_avg for mm in mults)

    angles = stages(1.0)
    if max(angles) <= max_stage:
        return angles
    w = _bisect(lambda w_: max(stages(w_)) - max_stage, 0.0, 1.0, 30)
    return stages(w)


def lunghezza_accordata(ed, rpm, t_gas_c):
    a_eff = em.sound_speed(t_gas_c + 273.15 - WAVE_TEMP_DROP_C) * (1.0 - WAVE_FRICTION)
    return ed * a_eff * 1000.0 / (12.0 * rpm)


def portata(cc, rpm, dr, amb_c=20.0):
    rho = em.P_AMB / (287.0 * (amb_c + 273.15))
    return rho * (cc * 1e-6) * (rpm / 60.0) * dr * (1.0 + 1.0 / em.AFR)


# ---------------------------------------------------------------- fasature
EXHAUST_TYPES = ("scarico", "booster", "ausiliario")


def _legge_combinata(ports, cyl):
    """Somma istante per istante le curve area-apertura di piu' luci (stessa griglia)."""
    laws = [fas.opening_law(p, cyl) for p in ports]
    angoli = laws[0]["angoli"]
    n = min(len(law["aree"]) for law in laws)
    aree = [sum(law["aree"][i] for law in laws) for i in range(n)]
    return dict(angoli=angoli[:n], aree=aree, area_max=max(aree))


def dati_fasature(inp):
    if inp.fasature_path:
        proj = fas.compute_project(fas.load_project(inp.fasature_path))
        cyl = proj["cilindro"]
        ex = [p for p in proj["luci"] if p["tipo"] in EXHAUST_TYPES]
        if not ex:
            raise InputError("Il progetto fasature non contiene una luce di scarico.")
        tr = [p for p in proj["luci"] if p["tipo"] == "travaso"]
        # l'onda parte quando si scopre il punto piu' alto: durata massima, non quella al centro
        ed = max(p["durata"] for p in ex)
        ex_area = sum(p["area_mm2"] for p in ex)
        tr_dur = max((p["durata"] for p in tr), default=inp.tr_dur)
        primo = max(ex, key=lambda p: p["durata"])
        h_port = cyl["corsa"] - primo["crown_top"]
        return dict(ed=ed, ex_area=ex_area, tr_dur=tr_dur, h_port=h_port,
                    law_ex=_legge_combinata(ex, cyl),
                    law_tr=_legge_combinata(tr, cyl) if tr else None,
                    avvisi=list(proj["avvisi"]))
    h_port = inp.stroke - fas.crown_height_for_duration(inp.ex_dur, inp.stroke, inp.rod_len)
    return dict(ed=inp.ex_dur, ex_area=inp.ex_area, tr_dur=inp.tr_dur,
                h_port=h_port, law_ex=None, law_tr=None, avvisi=[])


def area_tempo(law, th0, th1, rpm, cc):
    """Integrale A(mm2)*dt(s) / (100*cc) -> s/cm (Blair)."""
    if th1 <= th0 or law is None:
        return 0.0
    ang, aree = law["angoli"], law["aree"]

    def a_at(th):
        i = bisect.bisect_left(ang, th)
        if i <= 0:
            return aree[0]
        if i >= len(ang):
            return aree[-1]
        f = (th - ang[i - 1]) / (ang[i] - ang[i - 1])
        return aree[i - 1] + f * (aree[i] - aree[i - 1])

    steps = max(120, int(math.ceil((th1 - th0) * 8)))
    dth = (th1 - th0) / steps
    dt = dth / (6.0 * rpm)
    integ = sum(a_at(th0 + (i + 0.5) * dth) * dt for i in range(steps))
    return integ / (100.0 * cc)


# ---------------------------------------------------------------- catena sequenziale
def calcola(inp):
    if inp.preset not in PRESETS:
        raise InputError(f"Preset sconosciuto: {inp.preset!r}.")
    p = PRESETS[inp.preset]
    cc = _num(inp.cc, "Cilindrata", 5, 2000)
    rpm = _num(inp.rpm if inp.rpm is not None else p.rpm, "Regime", 2000, 30000)
    flange = _num(inp.flange_d, "Ø flangia", 8, 150)
    t_gas = _num(inp.t_gas_c if inp.t_gas_c is not None else p.t_gas_c, "T gas", 350, 900)
    ov = {k: _num(v, k, 0.1, 2000) for k, v in inp.overrides.items()}
    warnings = []
    s = scala_cilindrata(cc)
    bore = math.sqrt(4.0 * cc * 1000.0 / (math.pi * inp.stroke))
    fb = flange / bore
    if not (0.45 <= fb <= 0.85):
        warnings.append(f"Flangia Ø{flange:.1f} incoerente con {cc:.0f} cc: alesaggio stimato "
                        f"{bore:.1f} mm, rapporto flangia/alesaggio {fb:.2f} fuori 0.45-0.85. "
                        "Verifica il Ø di scarico reale.")
    fd = dati_fasature(inp)
    ed, ex_area, tr_dur = fd["ed"], fd["ex_area"], fd["tr_dur"]
    warnings += fd["avvisi"]
    mdot = portata(cc, rpm, p.dr)
    leg = fd["h_port"] + inp.int_duct
    beta = ov.get("beta", p.beta_deg)
    dp_target = ov.get("dp", p.dp_bar)
    t_st = t_gas - STINGER_T0_DROP_C + 273.15
    belly_d0 = ov.get("belly_d", p.k_belly * flange)

    def st_len_for(d):
        return ov.get("stinger_len", d * p.st_len_mult)

    if "stinger_d" in ov:
        st_d = ov["stinger_d"]
    else:
        flux = em.orifice_flux_pulsed(dp_target * 1e5, t_st)

        def deficit(d):
            return flux * stinger_effective_area(d, st_len_for(d), mdot, t_st) - mdot
        lo, hi = max(4 * s, 0.15 * flange), min(60 * s, 1.2 * flange)
        st_d = _bisect(deficit, lo, hi, 50)
    if st_d >= 0.6 * belly_d0:
        raise InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro.")

    # --- lunghezza accordata: integratore fisico di exhaust_model (non formula chiusa) ---
    # L'onda parte dal cielo del pistone, picco a meta' blowdown (EMIT_FRAC); andata+ritorno
    # integrati a passi di 2 mm con raffreddamento gas-parete-aria, gamma(T), flusso medio e
    # ampiezza finita. Si cerca la lunghezza il cui tempo di volo pareggia la fase di scarico.
    d_port = math.sqrt(4.0 * ex_area / math.pi)
    h_port = fd["h_port"]
    w_port = ex_area / h_port if h_port > 0 else 0.0
    pk_port = 2.0 * (h_port + w_port) / (math.pi * d_port) if d_port > 0 else 1.0
    t_amb = 293.15
    t_flange_k = t_gas + 273.15
    env = {"mdot": mdot, "t_amb": t_amb, "heat_mult": 1.0,
           "p_pipe": em.P_AMB + dp_target * 1e5, "u_mult": 360.0 / ed,
           "amp": em.PULSE_AMP * flange, "ret": 1.0}
    decay = sum(em.cooling_rate(d_port + (flange - d_port) * (i + 0.5) / 50.0, t_flange_k, env,
                                pk_port + (1.0 - pk_port) * (i + 0.5) / 50.0) * leg / 50.0
                for i in range(50))
    t_port = t_amb + (t_flange_k - t_amb) * math.exp(decay)
    emit = em.EMIT_FRAC * (ed - tr_dur) / 2.0
    t_plug = (ed - emit) / (6.0 * rpm)

    def nominal(lt_):
        lb = lt_ - leg
        if lb <= 0:
            return None
        hl = min(ov.get("hdr_len", _clamp(p.hdr_mult * flange, 55 * s, 160 * s)), 0.22 * lb)
        dh = flange + 2 * hl * math.tan(math.radians(p.hdr_angle))
        bd = belly_d0
        bl = ov.get("belly_len", _clamp(p.belly_frac * lb, max(40 * s, 0.5 * bd), 0.32 * lb))
        cone = (bd - st_d) / (2 * math.tan(math.radians(beta)))
        if cone <= 0:
            return None
        bstart = lb - em.cone_reflection_frac(bd, st_d) * cone
        dl = bstart - hl - bl
        if dl <= 1.0:
            return None
        mean = em.section_angle(dh, bd, dl)
        return dict(hdr_len=hl, d_hend=dh, belly_d=bd, belly_len=bl, cone=cone,
                    diff_len=dl, stages=diffuser_stage_angles(mean))

    def cones_of(g):
        cones = [{"name": "Duct", "d1": d_port, "d2": flange, "len": leg, "pk": pk_port},
                 {"name": "Header", "d1": flange, "d2": g["d_hend"], "len": g["hdr_len"]}]
        d = g["d_hend"]
        for i, (fr, ang) in enumerate(zip(STAGE_FRAC, g["stages"])):
            li = fr * g["diff_len"]
            d2 = g["belly_d"] if i == len(STAGE_FRAC) - 1 else d + 2 * li * math.tan(math.radians(ang))
            cones.append({"name": f"Diff{i + 1}", "d1": d, "d2": d2, "len": li})
            d = d2
        cones.append({"name": "Belly", "d1": g["belly_d"], "d2": g["belly_d"], "len": g["belly_len"]})
        cones.append({"name": "Baffle", "d1": g["belly_d"], "d2": st_d, "len": g["cone"]})
        cones.append({"name": "Stinger", "d1": st_d, "d2": st_d, "len": st_len_for(st_d)})
        return cones

    def f_time(lt_):
        g = nominal(lt_)
        if g is None:
            return -1.0
        return em.march_path(cones_of(g), t_port, env, stop=lt_)[1] - t_plug

    lo = leg + 180 * s
    if f_time(lo) >= 0:
        raise InputError(f"Lunghezza accordata troppo corta ({lo:.0f} mm dal pistone): "
                         "controlla regime, fasatura, temperatura e condotto interno.")
    hi = max(lunghezza_accordata(ed, rpm, t_gas), lo + 100.0)
    for _ in range(40):
        if f_time(hi) >= 0:
            break
        hi *= 1.25
    else:
        raise InputError("Accordo non raggiungibile: controlla regime, fasatura e condotto interno.")
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if f_time(mid) < 0:
            lo = mid
        else:
            hi = mid
    lt = 0.5 * (lo + hi)
    lb_total = lt - leg

    hdr_len = ov.get("hdr_len", _clamp(p.hdr_mult * flange, 55 * s, 160 * s))
    hdr_len = min(hdr_len, 0.22 * lb_total)
    d_hend = flange + 2 * hdr_len * math.tan(math.radians(p.hdr_angle))

    belly_d = belly_d0
    belly_len = ov.get("belly_len", _clamp(p.belly_frac * lb_total,
                                           max(40 * s, 0.5 * belly_d), 0.32 * lb_total))

    def layout(bd, bl):
        cone = (bd - st_d) / (2 * math.tan(math.radians(beta)))
        if cone <= 0:
            raise InputError("Controcono nullo: pancia e spillo stesso diametro.")
        refl = em.cone_reflection_frac(bd, st_d)
        bstart = lb_total - refl * cone
        return cone, refl, bstart, bstart - hdr_len - bl

    min_diff = max(60 * s, 0.12 * lb_total)
    belly_orig = belly_d
    belly_len_target = belly_len
    manual = "belly_d" in ov
    belly_min = max(d_hend * 1.05, st_d * 1.1, 20 * s)

    def attempt(bd):
        cone, refl, bstart, diff_len = layout(bd, belly_len)
        bl, shortened = belly_len, False
        if diff_len < min_diff:
            fit = bstart - hdr_len - min_diff
            if fit < max(30 * s, 0.4 * bd):
                return None
            bl, diff_len, shortened = fit, min_diff, True
        return cone, refl, bstart, diff_len, bl, shortened

    geo = attempt(belly_d)
    if geo is None:
        if manual:
            raise InputError("Pancia e controcono occupano tutta l'accordo: "
                             "riduci regime o Ø pancia.")
        for _ in range(80):
            belly_d *= 0.98
            if belly_d < belly_min:
                break
            geo = attempt(belly_d)
            if geo is not None:
                break
        if geo is None:
            raise InputError("Nessuna pancia automatica realizzabile: "
                             "accordo troppo corto per la pancia.")
    cone, refl, bstart, diff_len, belly_len, shortened = geo
    if shortened:
        warnings.append("Pancia accorciata per garantire il diffusore minimo.")

    mean = em.section_angle(d_hend, belly_d, diff_len)
    if mean > MAX_STAGE_ANGLE:
        if manual:
            raise InputError(f"Diffusore a {mean:.1f}°/lato con pancia impostata: "
                             "riduci Ø pancia o allunga l'accordo.")
        d_cut = belly_d
        for _ in range(60):
            d_cut *= 0.98
            _, _, _, dl_cut = layout(d_cut, belly_len)
            if em.section_angle(d_hend, d_cut, dl_cut) <= MAX_STAGE_ANGLE:
                break
        else:
            raise InputError("Nessuna pancia automatica realizzabile sotto 5.5°/lato.")
        severe = (belly_orig - d_cut) / belly_orig > SEV_BELLY_CUT
        blend = False
        if severe and p.nome == "TROFEO_PISTA":
            bl_blend = max(min(belly_len, max(40 * s, 0.5 * belly_orig)), 20 * s)

            def feasible(bd):
                _, _, _, dl = layout(bd, bl_blend)
                if dl < min_diff:
                    return False
                mn = em.section_angle(d_hend, bd, dl)
                return max(diffuser_stage_angles(mn)) <= MAX_STAGE_ANGLE + 1e-9

            if feasible(belly_orig):
                bd_best = belly_orig
            elif feasible(belly_min):
                lo, hi = belly_min, belly_orig
                for _ in range(60):
                    mid = (lo + hi) / 2
                    if feasible(mid):
                        lo = mid
                    else:
                        hi = mid
                bd_best = lo
            else:
                bd_best = None
            if bd_best is not None:
                belly_d, belly_len = bd_best, bl_blend
                blend = True
        if not blend:
            belly_d = d_cut
        cone, refl, bstart, diff_len = layout(belly_d, belly_len)
        mean = em.section_angle(d_hend, belly_d, diff_len)
        if blend:
            warnings.append(f"Pancia accorciata a {belly_len:.1f} mm e Ø preservato a "
                            f"{belly_d:.1f} mm (leva pista) per rispettare 5.5°/lato.")
    if belly_d < belly_orig - 1e-9:
        warnings.append(f"Pancia ridotta da {belly_orig:.1f} a {belly_d:.1f} mm "
                        "per rispettare 5.5°/lato.")
    stages = diffuser_stage_angles(mean)
    if not (50 <= cc <= 125) and belly_d < belly_orig - 1e-9:
        diff_req = (belly_orig - d_hend) / (2 * math.tan(math.radians(MAX_STAGE_ANGLE)))
        cone_o = (belly_orig - st_d) / (2 * math.tan(math.radians(beta)))
        refl_o = em.cone_reflection_frac(belly_orig, st_d)
        lt_req = leg + hdr_len + belly_len_target + diff_req + refl_o * cone_o
        a_wave = em.sound_speed(t_gas + 273.15 - WAVE_TEMP_DROP_C) * (1.0 - WAVE_FRICTION)
        rpm_sugg = ed * a_wave * 1000.0 / (12.0 * lt_req)
        if rpm_sugg < rpm:
            warnings.append(f"[STIMA] Per una pancia in proporzione (~{belly_orig:.0f} mm) "
                            f"accorda a ~{rpm_sugg:.0f} rpm invece di {rpm:.0f}.")

    sez = [Sezione("Collettore", hdr_len, flange, d_hend, p.hdr_angle,
                   em.frustum_volume(flange, d_hend, hdr_len) / 1000, "VINCOLO")]
    d = d_hend
    for i, (fr, ang) in enumerate(zip(STAGE_FRAC, stages), 1):
        li = fr * diff_len
        d2 = d + 2 * li * math.tan(math.radians(ang))
        sez.append(Sezione(f"Diffusore {i}", li, d, d2, ang,
                           em.frustum_volume(d, d2, li) / 1000, "VINCOLO"))
        d = d2
    belly_v = math.pi / 4 * belly_d ** 2 * belly_len / 1000
    sez.append(Sezione("Pancia", belly_len, belly_d, belly_d, 0, belly_v, "STIMA"))
    sez.append(Sezione("Controcono", cone, belly_d, st_d, beta,
                       em.frustum_volume(belly_d, st_d, cone) / 1000, "CORRELAZIONE"))
    st_len = st_len_for(st_d)
    sez.append(Sezione("Stinger", st_len, st_d, st_d, 0,
                       math.pi / 4 * st_d ** 2 * st_len / 1000, "CORRELAZIONE"))

    a_geom = math.pi / 4 * (st_d * 1e-3) ** 2
    a_eff = stinger_effective_area(st_d, st_len, mdot, t_st)
    dp_bar = orifice_dp(mdot, t_st, a_eff) / 1e5
    rho_exh = em.P_AMB / (em.R_EXH * t_st)
    v_st = mdot / (rho_exh * a_geom)
    mach = v_st / em.sound_speed(t_st)
    if dp_bar > DP_HIGH_BAR:
        warnings.append(f"Contropressione {dp_bar:.2f} bar oltre {DP_HIGH_BAR}: il pistone scalda.")
    if mach >= 1.0:
        warnings.append("Flusso sonico nello stinger: perde di validità il modello.")
    ratio = st_d / flange
    if not 0.45 <= ratio <= 0.75:
        warnings.append(f"Rapporto stinger/flangia {ratio:.2f} fuori campo 0.45-0.75.")
    xvd = belly_v / cc
    if not 10 <= xvd <= 20:
        warnings.append(f"Volume pancia {xvd:.1f}×Vd fuori campo 10-20.")
    checks = dict(l_tuned_mm=lt, l_build_mm=lb_total, rpm=rpm, ed=ed,
                  dp_bar=dp_bar, mach=mach, belly_xvd=xvd, stinger_ratio=ratio)
    if fd["law_ex"] is not None:
        eo = (360 - ed) / 2
        to = (360 - tr_dur) / 2
        checks["ta_ex"] = area_tempo(fd["law_ex"], eo, 360 - eo, rpm, cc)
        checks["ta_bd"] = area_tempo(fd["law_ex"], eo, to, rpm, cc)
        if checks["ta_ex"] < p.ta_ex:
            warnings.append("Area-tempo scarico sotto target Blair: alza/allarga la luce o scendi di regime.")
        if checks["ta_bd"] < p.ta_bd:
            warnings.append("Blowdown insufficiente: pressione non scende prima dei travasi.")
    totali = dict(l_tot_mm=sum(s.len_mm for s in sez), v_tot_cc=sum(s.volume_cc for s in sez),
                  belly_d_mm=belly_d, belly_len_mm=belly_len, stinger_d_mm=st_d,
                  stinger_len_mm=st_len, flange_d_mm=flange, d_hend_mm=d_hend)
    return Risultato(p.nome, sez, warnings, checks, totali, asdict(inp))


# ---------------------------------------------------------------- export
def export_json(res, path):
    data = json.dumps(res.to_dict(), ensure_ascii=False, indent=2)
    dirn = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=dirn, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _fmt(v):
    return f"{v:.2f}".replace(".", ",")


def export_txt(res, path):
    L = []
    L.append(f"REPORT ESPANSIONE v{VERSION} - preset {res.preset}")
    L.append(f"Accordo: L_tuned={res.checks['l_tuned_mm']:.0f} mm [CORRELAZIONE], "
             f"rpm={res.checks['rpm']:.0f}, Ed={res.checks['ed']:.1f}")
    L.append("")
    for s in res.sezioni:
        L.append(f"{s.nome:<12} L={s.len_mm:7.1f}  D_in={s.d_in_mm:6.1f}  D_out={s.d_out_mm:6.1f}  "
                 f"ang={s.angolo_lato_deg:5.2f}°/lato  V={s.volume_cc:7.1f} cc  [{s.label}]")
    L.append("")
    L.append(f"Totale L={res.totali['l_tot_mm']:.0f} mm  V={res.totali['v_tot_cc']:.0f} cc")
    L.append(f"Pancia {res.totali['belly_d_mm']:.1f} mm = {res.checks['belly_xvd']:.1f}×Vd [STIMA]")
    L.append(f"Stinger {res.totali['stinger_d_mm']:.1f} mm, dp={res.checks['dp_bar']:.3f} bar [STIMA target]")
    L.append(f"Rapporto stinger/flangia={res.checks['stinger_ratio']:.2f}, Mach={res.checks['mach']:.2f}")
    if "ta_ex" in res.checks:
        L.append(f"Area-tempo scarico={res.checks['ta_ex']:.2e} s/cm, blowdown={res.checks['ta_bd']:.2e} [CORRELAZIONE Blair]")
    L.append("")
    L.append("AVVISI:")
    L += [" - " + w for w in res.warnings] or [" - nessuno"]
    L.append("")
    L.append("ONESTA': L_tuned viene dall'integratore d'onda di exhaust_model (raffreddamento "
             "gas-parete-aria, gamma(T), flusso medio, ampiezza finita, ritardo d'emissione); la "
             "formula chiusa (-90C, -4%) resta solo come innesco e stima rpm. Target dp, k, drop T "
             "e temperatura preset sono correlazioni empiriche non validate al banco; Sutherland con "
             "costanti aria e' approssimazione per gas combusti. Nessuna CFD.")
    txt = "\n".join(L)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(txt)
    return txt


def export_csv(res, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow([f"preset {res.preset}", f"rpm {_fmt(res.checks['rpm'])}",
                    f"flangia {_fmt(res.totali['flange_d_mm'])}"])
        w.writerow(["Sezione", "L_mm", "D_in_mm", "D_out_mm", "Angolo_lato_deg", "Volume_cc", "Cumulata_mm"])
        cum = 0.0
        for s in res.sezioni:
            cum += s.len_mm
            w.writerow([s.nome, _fmt(s.len_mm), _fmt(s.d_in_mm), _fmt(s.d_out_mm),
                        _fmt(s.angolo_lato_deg), _fmt(s.volume_cc), _fmt(cum)])


# ---------------------------------------------------------------- CLI
def _build_parser():
    ap = argparse.ArgumentParser(description="Motore v18 espansioni 2T per sezioni.")
    ap.add_argument("--calc", action="store_true", help="calcola da CLI (senza: GUI)")
    ap.add_argument("--preset", default="TROFEO_PISTA", choices=list(PRESETS))
    ap.add_argument("--cc", type=float, default=77.0)
    ap.add_argument("--rpm", type=float, default=None)
    ap.add_argument("--flangia", type=float, default=32.0)
    ap.add_argument("--t-gas", type=float, default=None)
    ap.add_argument("--ex-dur", type=float, default=200.0)
    ap.add_argument("--tr-dur", type=float, default=132.0)
    ap.add_argument("--ex-area", type=float, default=506.0)
    ap.add_argument("--stroke", type=float, default=39.2, help="corsa albero (mm)")
    ap.add_argument("--rod", type=float, default=85.0, help="interasse biella (mm)")
    ap.add_argument("--int-duct", type=float, default=40.0, help="condotto interno canna->flangia (mm)")
    ap.add_argument("--deck", type=float, default=0.8, help="piano-cielo (mm)")
    ap.add_argument("--fasature", default="", help="progetto fasature JSON")
    ap.add_argument("--out", default="", help="prefisso export JSON/TXT/CSV")
    ap.add_argument("--json", action="store_true", help="stampa JSON su stdout")
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = _build_parser().parse_args(argv)
    if not args.calc:
        return build_gui()
    try:
        inp = InputMotore(cc=args.cc, preset=args.preset, rpm=args.rpm,
                          flange_d=args.flangia, t_gas_c=args.t_gas, ex_dur=args.ex_dur,
                          tr_dur=args.tr_dur, ex_area=args.ex_area, stroke=args.stroke,
                          rod_len=args.rod, int_duct=args.int_duct, deck=args.deck,
                          fasature_path=args.fasature)
        res = calcola(inp)
        if args.out:
            export_json(res, args.out + ".json")
            export_txt(res, args.out + ".txt")
            export_csv(res, args.out + ".csv")
        if args.json:
            print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(export_txt(res, None))
        return 0
    except InputError as e:
        print(f"Errore: {e}", file=sys.stderr)
        return 2


# ---------------------------------------------------------------- GUI tkinter
def build_gui():
    import tkinter as tk
    root = tk.Tk()
    root.title(f"Motore v{VERSION} - Espansioni 2T per sezioni")
    AppV18(root)
    root.mainloop()
    return 0


class AppV18:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk, filedialog
        self.tk, self.ttk, self.filedialog = tk, ttk, filedialog
        self.root = root
        self.res = None
        self.exag = tk.BooleanVar(value=False)
        self.vars = {}
        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        self._tab_motore(nb)
        self._tab_fasature(nb)
        self._tab_sezioni(nb)
        self._tab_profilo(nb)
        self._tab_report(nb)
        nb.bind("<<NotebookTabChanged>>", lambda e: self._on_tab())
        self.compute()

    def _entry(self, parent, key, label, default):
        import tkinter as tk
        row = self.ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        self.ttk.Label(row, text=label, width=28).pack(side="left")
        v = tk.StringVar(value=str(default))
        self.vars[key] = v
        self.ttk.Entry(row, textvariable=v).pack(side="left", fill="x", expand=True)
        return v

    def _tab_motore(self, nb):
        import tkinter as tk
        f = self.ttk.Frame(nb)
        nb.add(f, text="Motore&Preset")
        self.preset_var = tk.StringVar(value="TROFEO_PISTA")
        self.ttk.Combobox(f, textvariable=self.preset_var, values=list(PRESETS),
                          state="readonly").pack(fill="x", pady=4)
        self._entry(f, "cc", "Cilindrata (cc)", 77)
        self._entry(f, "rpm", "Regime (rpm, vuoto=preset)", "")
        self._entry(f, "flange_d", "Ø flangia (mm)", 32)
        self._entry(f, "t_gas_c", "T gas (°C, vuoto=preset)", "")
        self._entry(f, "ex_dur", "Durata scarico (°)", 200)
        self._entry(f, "tr_dur", "Durata travasi (°)", 132)
        self._entry(f, "ex_area", "Area scarico (mm²)", 506)
        self._entry(f, "stroke", "Corsa (mm)", 39.2)
        self._entry(f, "rod_len", "Interasse biella (mm)", 85)
        self._entry(f, "int_duct", "Condotto interno canna→flangia (mm)", 40)
        self._entry(f, "deck", "Piano-cielo (mm)", 0.8)
        self.ttk.Button(f, text="Calcola", command=self.compute).pack(fill="x", pady=6)

    def _tab_fasature(self, nb):
        f = self.ttk.Frame(nb)
        nb.add(f, text="Fasature")
        self.ttk.Button(f, text="Carica progetto fasature JSON…",
                        command=self._load_fas).pack(fill="x", pady=4)
        self.fas_label = self.ttk.Label(f, text="Nessun progetto: uso valori manuali.")
        self.fas_label.pack(fill="x")
        self.fas_text = self.ttk.Treeview(f, columns=("val",), show="headings", height=8)
        self.fas_text.heading("val", text="Valore derivato")
        self.fas_text.pack(fill="both", expand=True)

    def _load_fas(self):
        p = self.filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if p:
            if "fasature_path" not in self.vars:
                self.vars["fasature_path"] = self.tk.StringVar()
            self.vars["fasature_path"].set(p)
            self.fas_label.config(text=p)
            self.compute()

    def _tab_sezioni(self, nb):
        f = self.ttk.Frame(nb)
        nb.add(f, text="Sezioni")
        for k, lab in (("hdr_len", "L collettore"), ("belly_d", "Ø pancia"),
                       ("belly_len", "L pancia"), ("beta", "β controcono"),
                       ("stinger_d", "Ø stinger"), ("stinger_len", "L stinger"),
                       ("dp", "dp target (bar)")):
            self._entry(f, k, lab + " (vuoto=auto)", "")

    def _tab_profilo(self, nb):
        import tkinter as tk
        f = self.ttk.Frame(nb)
        nb.add(f, text="Profilo 2D")
        bar = self.ttk.Frame(f)
        bar.pack(fill="x")
        self.ttk.Checkbutton(bar, text="Esagerazione diametri ×3 (non in scala)",
                             variable=self.exag, command=self.draw_profile).pack(side="left")
        self.ttk.Button(bar, text="Fit", command=self.draw_profile).pack(side="right")
        self.canvas = tk.Canvas(f, bg="white")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.draw_profile())

    def _tab_report(self, nb):
        import tkinter as tk
        f = self.ttk.Frame(nb)
        nb.add(f, text="Report&Export")
        self.report = tk.Text(f, wrap="none")
        self.report.pack(fill="both", expand=True)
        bar = self.ttk.Frame(f)
        bar.pack(fill="x")
        for lab, fn in (("JSON", export_json), ("TXT", export_txt), ("CSV", export_csv)):
            self.ttk.Button(bar, text=lab,
                            command=lambda fn=fn: self._export(fn)).pack(side="left")

    def _export(self, fn):
        if not self.res:
            return
        ext = {export_json: ".json", export_txt: ".txt", export_csv: ".csv"}[fn]
        p = self.filedialog.asksaveasfilename(defaultextension=ext)
        if p:
            fn(self.res, p)

    def _on_tab(self):
        if self.nb.index(self.nb.select()) == 3:
            self.draw_profile()

    def _inp(self):
        def g(k, default=None):
            v = self.vars[k].get().strip() if k in self.vars else ""
            if not v:
                return default
            return float(v.replace(",", "."))
        ov = {k: g(k) for k in ("hdr_len", "belly_d", "belly_len", "beta",
                                "stinger_d", "stinger_len", "dp") if g(k) is not None}
        fas_path = self.vars["fasature_path"].get() if "fasature_path" in self.vars else ""
        return InputMotore(cc=g("cc", 77), preset=self.preset_var.get(),
                           rpm=g("rpm"), flange_d=g("flange_d", 32),
                           t_gas_c=g("t_gas_c"), ex_dur=g("ex_dur", 200),
                           tr_dur=g("tr_dur", 132), ex_area=g("ex_area", 506),
                           stroke=g("stroke", 39.2), rod_len=g("rod_len", 85.0),
                           int_duct=g("int_duct", 40.0), deck=g("deck", 0.8),
                           fasature_path=fas_path, overrides=ov)

    def compute(self):
        try:
            self.res = calcola(self._inp())
        except (InputError, ValueError) as e:
            self.res = None
            self.report.delete("1.0", "end")
            self.report.insert("1.0", f"Errore: {e}")
            return
        self.report.delete("1.0", "end")
        self.report.insert("1.0", export_txt(self.res, None))
        self.fas_text.delete(*self.fas_text.get_children())
        for k, v in self.res.checks.items():
            self.fas_text.insert("", "end", values=(f"{k}: {v:.4g}",))
        self.draw_profile()

    def draw_profile(self):
        c = self.canvas
        c.delete("all")
        if not self.res:
            return
        W = c.winfo_width() or 800
        H = c.winfo_height() or 300
        L = self.res.totali["l_tot_mm"]
        D = self.res.totali["belly_d_mm"]
        s = min((W * 0.9) / L, (H * 0.8) / D)   # scala 1:1
        ymult = 3.0 if self.exag.get() else 1.0
        x0 = W * 0.05
        cy = H / 2
        pts_top, pts_bot = [], []
        x = 0.0
        for sez in self.res.sezioni:
            r_in = sez.d_in_mm / 2 * s * ymult
            r_out = sez.d_out_mm / 2 * s * ymult
            xa, xb = x0 + x * s, x0 + (x + sez.len_mm) * s
            pts_top += [(xa, cy - r_in), (xb, cy - r_out)]
            pts_bot += [(xa, cy + r_in), (xb, cy + r_out)]
            x += sez.len_mm
        poly = pts_top + pts_bot[::-1]
        c.create_polygon([v for pt in poly for v in pt], fill="#E8EEF6", outline="#1F2933")
        c.create_line(x0, cy, x0 + L * s, cy, dash=(4, 3), fill="#6B7280")
        c.create_text(x0, 12, anchor="w",
                      text=f"scala 1:1 (y×{ymult:g})  L={L:.0f} mm  Ømax={D:.1f} mm")


if __name__ == "__main__":
    raise SystemExit(main())
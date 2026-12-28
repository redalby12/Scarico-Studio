"""
Motore di calcolo v16 - espansione 2T a onde acustiche.

Cascata:
  1. dati motore e fasature
  2. preset Strada / Pista / Drag (regime, temperatura gas, area-tempo)
  3. velocita' del suono e lunghezza accordata
  4. controllo area-tempo di Blair e blowdown
  5. ripartizione collettore / diffusore / pancia / controcono / spillo

Il modulo non modifica la v13: usa solo le funzioni geometriche e di efflusso
generiche (piston_x, cono, orifizio, Bell). Restituisce lo stesso dizionario
del motore v13, cosi' la GUI, le sagome e gli export restano compatibili.

Nota sulle costanti:
- La formula della flangia della specifica (D = 2*sqrt(cc*RPM/K), K=200-250k)
  e' usata con D in cm e K=450.000: con K=200-250k e D in mm il risultato e'
  dimensionalmente incompatibile (pochi mm). K=450.000 riproduce 28 mm su un
  72 cc a 12.500 giri e 44-45 mm su un 250 cc a 9.000.
- La temperatura del preset e' quella del gas caldo. Per l'accordo si usa una
  temperatura efficace media (T_gas - 90 C) e un'attrito del 4%: il fronte
  attraversa gas piu' freddo e strato limite. Senza questa correzione L
  verrebbe 730-740 mm su un 72 cc a 12.500 giri, contro i 650-670 mm dei
  riferimenti reali. Il profilo termico segue la stessa idea: dalla flangia
  (T_gas + 20) il gas scende di ~140 C fino alla fine dello spillo, quindi allo
  spillo arriva a ~T_gas - 105 C.
"""
import math

import master_v13_chiarezza_quote as base

GAMMA_GAS = 1.30
R_GAS = 287.0
P_AMB = base.P_AMB
AFR = base.AFR

# Costante della flangia ideale: D_mm = 10 * 2 * sqrt(cc * RPM / K).
FLANGE_K = 450000.0
# Correzione empirica di strato limite (specifica: 3-5%).
WAVE_FRICTION = 0.04
# Differenza media tra gas caldo alla luce e temperatura efficace dell'onda.
WAVE_TEMP_DROP_C = 90.0

STINGER_DP = {"strada": 0.120, "pista": 0.115, "extreme": 0.105}
# Raffreddamento lungo il tubo: allo spillo il gas e' sceso di ~115 C rispetto
# alla flangia, coerente con la temperatura media usata per l'onda (~90 C sotto
# il gas caldo) e con i profili misurati sui due tempi.
STINGER_T0_DROP_C = 115.0
MAX_DIFF_ANGLE = 11.0
TA_EX_TARGET = {"strada": 1.50e-4, "pista": 1.80e-4, "extreme": 2.20e-4}
TA_BD_TARGET = {"strada": 0.90e-5, "pista": 1.00e-5, "extreme": 1.20e-5}
TA_TR_FACTOR = 0.50
TRANSFER_AREA_FACTOR = 0.72

MODE_PRESETS = {
    "Strada Sportiva": dict(
        kind="strada", rpm_nom=10000, rpm_lo=9500, rpm_hi=10500,
        t_gas_c=480.0, dr=0.85, ta_ex=TA_EX_TARGET["strada"], ta_bd=TA_BD_TARGET["strada"],
        dp=STINGER_DP["strada"], hdr_mult=3.60, hdr_angle=2.10,
        belly_ratio=2.55, belly_frac=0.225, baffle_angle=10.0, st_len=12.6,
    ),
    "Pista / Racing": dict(
        kind="pista", rpm_nom=12000, rpm_lo=11500, rpm_hi=12500,
        t_gas_c=570.0, dr=0.95, ta_ex=TA_EX_TARGET["pista"], ta_bd=TA_BD_TARGET["pista"],
        dp=STINGER_DP["pista"], hdr_mult=3.10, hdr_angle=2.80,
        belly_ratio=2.75, belly_frac=0.182, baffle_angle=11.0, st_len=12.0,
    ),
    "Pista Extreme / Drag": dict(
        kind="extreme", rpm_nom=14000, rpm_lo=13500, rpm_hi=16000,
        t_gas_c=650.0, dr=1.00, ta_ex=TA_EX_TARGET["extreme"], ta_bd=TA_BD_TARGET["extreme"],
        dp=STINGER_DP["extreme"], hdr_mult=2.80, hdr_angle=3.00,
        belly_ratio=3.25, belly_frac=0.173, baffle_angle=12.0, st_len=12.0,
    ),
}

CHAR_DATA = {
    base.CHARACTERS[0]: dict(belly_delta=0.10, belly_frac_d=-0.014, baffle_d=-1.0, hdr_d=0.20),
    base.CHARACTERS[1]: dict(belly_delta=0.00, belly_frac_d=0.000, baffle_d=0.0, hdr_d=0.00),
    base.CHARACTERS[2]: dict(belly_delta=-0.10, belly_frac_d=0.014, baffle_d=1.0, hdr_d=-0.20),
}
CRANK_TEMP = {"Bassa": -12.0, "Media": 0.0, "Alta": 18.0}

_LABELS = {
    "target_rpm": (
        "Regime target (RPM)",
        "Regime di accordo. Preset: Strada 10.000 (9.500-10.500), Pista 12.000 "
        "(11.500-12.500), Drag 14.000 (>13.500). Il valore scritto comanda; il preset "
        "d\u00e0 il campo consigliato e la temperatura del gas.",
    ),
    "ex_area": (
        "Area luce scarico (mm\u00b2)",
        "Area massima aperta al PMI. Il motore v16 la usa anche per l'area-tempo di "
        "Blair: target 1,5/1,8/2,2 x 10\u207b\u2074 s/cm secondo l'utilizzo. Se sei sotto, "
        "alza o allarga la luce oppure abbassa il regime.",
    ),
    "tr_dur": (
        "Fasatura travasi (\u00b0)",
        "Durata totale dei travasi. Il blowdown = (scarico - travasi)/2 viene "
        "verificato con l'area-tempo: deve bastare a far scendere la pressione "
        "prima dell'apertura dei travasi.",
    ),
    "hdr_len": (
        "Lung. collettore dal pistone (mm)",
        "Dal cielo del pistone al termine del collettore. Vuoto = 3,6/3,1/2,8 x "
        "il \u00d8 flangia ideale (circa 80-110 mm esterni) secondo Strada/Pista/Drag. "
        "Una quota manuale resta dal pistone, come nella v13.",
    ),
    "hdr_angle": (
        "Angolo collettore (\u00b0/lato)",
        "Conicita' per lato. Vuoto = 2,1\u00b0 Strada, 2,8\u00b0 Pista, 3,0\u00b0 Drag. "
        "Il diffusore parte dallo stesso diametro e cresce in modo progressivo.",
    ),
    "belly_d": (
        "\u00d8 pancia (mm)",
        "Diametro interno. Vuoto = EXD x 2,55 Strada, 2,75 Pista, 3,25 Drag "
        "(campo empirico Blair 2,25-3,25), con ritocco del carattere.",
    ),
    "belly_len": (
        "Lung. pancia (mm)",
        "Vuoto = 22,5% della lunghezza accordata in Strada, 18,2% Pista, 17,3% "
        "Drag, con ritocco del carattere. Il diffusore occupa lo spazio rimanente: "
        "il suo angolo e' un risultato, non un input.",
    ),
    "baffle_angle": (
        "Angolo controcono (\u00b0/lato)",
        "Vuoto = 10\u00b0 Strada, 11\u00b0 Pista, 12\u00b0 Drag. La lunghezza deriva da "
        "pancia e spillo; il baricentro di riflessione cade sulla lunghezza accordata.",
    ),
    "pipe_dp": (
        "Contropressione media (bar)",
        "Vuoto = 0,120 Strada, 0,115 Pista, 0,105 Drag. Lo spillo viene risolto "
        "come orifizio pulsante + attrito Darcy per ottenere questa pressione.",
    ),
    "stinger_d": (
        "\u00d8 spillo (mm)",
        "Vuoto = calcolato dalla portata di gas, dalla temperatura allo spillo e "
        "dal silenziatore per la contropressione target. Non deriva dal diametro "
        "flangia. Un valore manuale resta sovrano.",
    ),
    "stinger_len": (
        "Lung. spillo (mm)",
        "Vuoto = \u00d8 spillo x 12,6 Strada, 12,0 Pista/Drag.",
    ),
    "calib": (
        "Taratura lunghezza (%)",
        "Correzione empirica dell'accordo. Se al banco il tubo lavora troppo in "
        "alto: +%; troppo in basso: -%.",
    ),
}

_PARAM_TIPS = {key: value[1] for key, value in _LABELS.items()}
_PARAM_LABELS = {key: value[0] for key, value in _LABELS.items()}

PARAM_SPECS = [
    spec._replace(label=_PARAM_LABELS.get(spec.key, spec.label),
                  tip=_PARAM_TIPS.get(spec.key, spec.tip),
                  default="12000" if spec.key == "target_rpm" else spec.default)
    for spec in base.PARAM_SPECS
    if spec.key != "pulse_amp"
]
SPEC_BY_KEY = {spec.key: spec for spec in PARAM_SPECS}
DEFAULTS = {spec.key: spec.default for spec in PARAM_SPECS}


def nominal_rpm(mode):
    preset = MODE_PRESETS.get(str(mode))
    return float(preset["rpm_nom"]) if preset else None


def mode_kind(mode):
    preset = MODE_PRESETS.get(str(mode))
    return preset["kind"] if preset else None


def _auto(value):
    return value is None or str(value).strip() == "" or str(value).strip().lower() == "auto"


def _num(params, key, lo=None, hi=None, optional=False):
    spec = SPEC_BY_KEY[key]
    raw = params.get(key, spec.default)
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "auto")):
        if optional:
            return None
        raise base.InputError(f"Manca il valore di \u00ab{spec.label}\u00bb")
    try:
        value = float(str(raw).strip().replace(",", "."))
    except ValueError:
        raise base.InputError(f"Valore non numerico per \u00ab{spec.label}\u00bb: {raw!r}") from None
    if not math.isfinite(value):
        raise base.InputError(f"\u00ab{spec.label}\u00bb deve essere un numero finito")
    if lo is not None and value < lo:
        raise base.InputError(f"\u00ab{spec.label}\u00bb deve essere almeno {lo:g}")
    if hi is not None and value > hi:
        raise base.InputError(f"\u00ab{spec.label}\u00bb deve essere al massimo {hi:g}")
    return value


def normalize_params(params):
    out = {}
    for spec in PARAM_SPECS:
        raw = params.get(spec.key, spec.default)
        if spec.kind == "entry":
            if raw is None or str(raw).strip().lower() in ("", "auto"):
                out[spec.key] = ""
            else:
                try:
                    out[spec.key] = float(str(raw).replace(",", "."))
                except ValueError:
                    out[spec.key] = str(raw)
        else:
            out[spec.key] = str(raw)
    return out


def _clamp(value, lo, hi):
    return min(max(value, lo), hi)


def _sound_speed(t_c):
    return math.sqrt(GAMMA_GAS * R_GAS * (t_c + 273.15))


def _ideal_flange(cc, rpm):
    """Diametro flangia ideale in mm, formula della specifica con K calibrato."""
    return 10.0 * 2.0 * math.sqrt(max(cc, 0.0) * max(rpm, 0.0) / FLANGE_K)


def _integral_area(theta0, theta1, area_func, rpm):
    """Integrale di A(mm2) dt(s) su un intervallo di gradi albero."""
    if theta1 <= theta0:
        return 0.0
    steps = max(120, int(math.ceil((theta1 - theta0) * 8.0)))
    dtheta = (theta1 - theta0) / steps
    dt = dtheta / (6.0 * rpm)
    return sum(area_func(theta0 + (i + 0.5) * dtheta) * dt for i in range(steps))


def _specific_time_area(integral_mm2_s, cc):
    """s/cm: A(cm2) * dt(s) / V(cm3)."""
    return integral_mm2_s / (100.0 * cc)


def _mode_name(mode):
    return mode if mode in MODE_PRESETS else base.MODES[1]


def _stage_angles(mean_angle):
    return base.diffuser_stage_angles(round(mean_angle, 4))


def _stinger_diameter(mdot, t_st_k, dp_bar, length_for, sil_k):
    flux = base.orifice_flux_pulsed(dp_bar * 1e5, t_st_k)

    def deficit(diameter):
        return flux * base.stinger_effective_area(
            diameter, length_for(diameter), mdot, t_st_k, sil_k) - mdot

    lo, hi = 4.0, 60.0
    if deficit(lo) >= 0.0:
        return lo, "area"
    if deficit(hi) <= 0.0:
        return hi, "area"
    return base._bisect(deficit, lo, hi, iters=50), False


def compute_exhaust(params):
    """Calcola l'espansione con il modello a onde v16 e restituisce il progetto."""
    for spec in PARAM_SPECS:
        if spec.kind == "combo":
            value = params.get(spec.key, spec.default)
            if not isinstance(value, str) or value not in spec.choices:
                raise base.InputError(f"{spec.label}: scegli uno dei valori previsti.")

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
    hdr_ovr = _num(params, "hdr_angle", 0, 6, optional=True)
    hdr_len_ovr = _num(params, "hdr_len", 15, 900, optional=True)
    baf_ovr = _num(params, "baffle_angle", 5, 25, optional=True)
    belly_ovr = _num(params, "belly_d", 20, 400, optional=True)
    belly_k = _num(params, "belly_factor", 0.6, 1.8)
    lb_ovr = _num(params, "belly_len", 10, 1000, optional=True)
    dp_ovr = _num(params, "pipe_dp", 0.02, 0.30, optional=True)
    st_d_ovr = _num(params, "stinger_d", 4, 80, optional=True)
    st_len_ovr = _num(params, "stinger_len", 5, 600, optional=True)
    calib = _num(params, "calib", -30, 30)

    mode = _mode_name(str(params.get("mode", base.MODES[1])))
    preset = MODE_PRESETS[mode]
    character = str(params.get("character", base.CHARACTERS[1]))
    silencer = str(params.get("silencer", base.SILENCERS[1]))
    crank = str(params.get("crank_comp", base.CRANKS[1]))
    material = str(params.get("material", base.MATERIALS[0]))
    cooling = str(params.get("cooling", base.COOLINGS[0]))
    piston = str(params.get("piston", base.PISTONS[0]))
    ch = CHAR_DATA.get(character, CHAR_DATA[base.CHARACTERS[1]])
    sil_short = ("Nessuno" if "Nessuno" in silencer
                 else ("Strada" if "Strada" in silencer else "Race"))
    sil_k = base.SILENCER_K[sil_short]

    if tr_dur >= ex_dur:
        raise base.InputError("La fasatura dei travasi deve essere minore di quella di scarico.")
    if rod_len < stroke * 0.9:
        raise base.InputError("L'interasse biella e' troppo corto rispetto alla corsa.")

    warns = []

    def add(level, text):
        warns.append((level, text))

    # ---------------- geometria cilindro e aree ----------------
    bore = math.sqrt(4.0 * cc * 1000.0 / (math.pi * stroke))
    piston_area = math.pi * bore * bore / 4.0
    x_eo = base.piston_x(180.0 - ex_dur / 2.0, stroke, rod_len)
    h_port = stroke - x_eo
    if h_port < 2.0:
        raise base.InputError("Fasatura di scarico troppo bassa: la luce risulta quasi inesistente.")
    w_port = ex_area / h_port
    d_port = math.sqrt(4.0 * ex_area / math.pi)
    blowdown = (ex_dur - tr_dur) / 2.0
    v_clear = cc / (cr_geo - 1.0)
    cr_eff = 1.0 + (piston_area * x_eo / 1000.0) / v_clear
    piston_speed = 2.0 * stroke * 1e-3 * target_rpm / 60.0
    x_to = base.piston_x(180.0 - tr_dur / 2.0, stroke, rod_len)
    h_tr = stroke - x_to
    tr_area = TRANSFER_AREA_FACTOR * ex_area
    w_tr = tr_area / h_tr if h_tr > 0 else 0.0

    def area_ex(theta):
        return w_port * max(0.0, min(h_port, base.piston_x(theta, stroke, rod_len) - x_eo))

    def area_tr(theta):
        return w_tr * max(0.0, min(h_tr, base.piston_x(theta, stroke, rod_len) - x_to))

    ta_ex = _specific_time_area(
        _integral_area(180.0 - ex_dur / 2.0, 180.0 + ex_dur / 2.0, area_ex, target_rpm), cc)
    ta_bd = _specific_time_area(
        _integral_area(180.0 - ex_dur / 2.0, 180.0 - tr_dur / 2.0, area_ex, target_rpm), cc)
    ta_tr = _specific_time_area(
        _integral_area(180.0 - tr_dur / 2.0, 180.0 + tr_dur / 2.0, area_tr, target_rpm), cc)
    ta_ex_target = preset["ta_ex"]
    ta_bd_target = preset["ta_bd"]
    ta_tr_target = TA_TR_FACTOR * ta_ex_target

    # ---------------- temperatura e velocita' dell'onda ----------------
    ck_key = "Bassa" if "Bassa" in crank else ("Alta" if "Alta" in crank else "Media")
    ck_dr = base.CRANK_DATA[ck_key]["dr"]
    dr_auto = preset["dr"] * ck_dr
    dr = dr_ovr if dr_ovr is not None else dr_auto
    egt_estimated = egt_meas is None
    if egt_estimated:
        t_gas_c = preset["t_gas_c"] + CRANK_TEMP[ck_key]
        if material == "Ghisa":
            t_gas_c += 20.0
        if cooling.startswith("Aria"):
            t_gas_c += 25.0
        if piston == "Monofascia":
            t_gas_c += 10.0
    else:
        t_gas_c = egt_meas
    t_gas_c = _clamp(t_gas_c, 350.0, 900.0)
    t_flange_c = t_gas_c + 20.0
    t_port_c = t_flange_c + 15.0
    t_wave_c = max(150.0, t_gas_c - WAVE_TEMP_DROP_C)
    a_gas = _sound_speed(t_wave_c)
    a_eff = a_gas * (1.0 - WAVE_FRICTION)
    a_flange = _sound_speed(t_flange_c)
    t_amb = amb_c + 273.15

    # ---------------- portata e flangia ----------------
    rho_amb = P_AMB / (287.0 * t_amb)
    mdot = rho_amb * (cc * 1e-6) * (target_rpm / 60.0) * dr * (1.0 + 1.0 / AFR)
    flange_ideal = _ideal_flange(cc, target_rpm)
    flange_ratio = flange_d / flange_ideal

    # ---------------- lunghezza accordata ----------------
    leg_piston = h_port + int_duct
    tuned_len = ex_dur * a_eff * 1000.0 / (12.0 * target_rpm) * (1.0 + calib / 100.0)
    if tuned_len < leg_piston + 180.0:
        raise base.InputError(
            f"Lunghezza accordata troppo corta ({tuned_len:.0f} mm dal pistone): "
            "controlla regime, fasatura, temperatura e condotto interno.")
    l_build = tuned_len - leg_piston

    # ---------------- collettore ----------------
    header_auto = hdr_len_ovr is None
    if header_auto:
        hdr_ext = _clamp((preset["hdr_mult"] + ch["hdr_d"]) * flange_d, 55.0, 160.0)
        hdr_ext = min(hdr_ext, 0.22 * tuned_len)
    else:
        hdr_ext = hdr_len_ovr - leg_piston
        if hdr_ext < 20.0:
            raise base.InputError(
                f"Collettore impostato troppo corto: minimo {leg_piston + 20.0:.1f} mm dal pistone.")
    hdr_angle = hdr_ovr if hdr_ovr is not None else preset["hdr_angle"]
    header_clamped = False
    d_hend = flange_d + 2.0 * hdr_ext * math.tan(math.radians(hdr_angle))

    # ---------------- pancia e spillo ----------------
    belly_auto = belly_ovr is None
    belly_d = (belly_ovr if belly_ovr is not None
               else belly_k * d_port * (preset["belly_ratio"] + ch["belly_delta"]))
    if belly_d <= 20.0:
        raise base.InputError("Diametro pancia non valido.")
    if d_hend >= 0.92 * belly_d:
        max_hdr = 0.80 * (belly_d - flange_d) / (2.0 * math.tan(math.radians(hdr_angle))) \
            if hdr_angle > 0.0 else hdr_ext
        if max_hdr < 20.0:
            raise base.InputError(
                "Il collettore raggiunge il diametro della pancia: riduci lunghezza o angolo.")
        hdr_ext = max_hdr
        d_hend = flange_d + 2.0 * hdr_ext * math.tan(math.radians(hdr_angle))
        header_clamped = True
        add("warn", "Collettore accorciato automaticamente per non raggiungere il \u00d8 pancia.")

    st_auto = st_d_ovr is None
    st_len_mult = preset["st_len"]
    t_st_guess = t_gas_c - STINGER_T0_DROP_C
    dp_target = dp_ovr if dp_ovr is not None else preset["dp"]

    def length_for(diameter):
        return st_len_ovr if st_len_ovr is not None else diameter * st_len_mult

    if st_auto:
        stinger_d, st_clamped = _stinger_diameter(
            mdot, t_st_guess + 273.15, dp_target, length_for, sil_k)
    else:
        stinger_d, st_clamped = st_d_ovr, False
    if stinger_d >= 0.6 * belly_d:
        raise base.InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro dello spillo.")
    baffle_angle = baf_ovr if baf_ovr is not None else preset["baffle_angle"] + ch["baffle_d"]
    baffle_angle = _clamp(baffle_angle, 5.0, 25.0)

    def layout(st_d):
        baffle_len = (belly_d - st_d) / (2.0 * math.tan(math.radians(baffle_angle)))
        if baffle_len <= 0.0:
            raise base.InputError("Controcono nullo: pancia e spillo hanno lo stesso diametro.")
        refl_frac = base.cone_reflection_frac(belly_d, st_d)
        baffle_start = tuned_len - refl_frac * baffle_len
        lb_auto = _clamp((preset["belly_frac"] + ch["belly_frac_d"]) * tuned_len,
                         max(40.0, 0.5 * belly_d), 0.32 * tuned_len)
        lb_target = lb_ovr if lb_ovr is not None else lb_auto
        lb = lb_target
        min_diff = max(60.0, 0.12 * tuned_len)
        diff_len = baffle_start - hdr_ext - lb
        adjusted = False
        if diff_len < min_diff:
            lb_fit = baffle_start - hdr_ext - min_diff
            if lb_fit < max(30.0, 0.4 * belly_d):
                raise base.InputError(
                    "Pancia e controcono occupano tutta la lunghezza accordata: "
                    "riduci il regime o il diametro pancia.")
            lb = lb_fit
            diff_len = min_diff
            adjusted = True
        if diff_len <= 10.0:
            raise base.InputError("Diffusore nullo: collettore, pancia e controcono esauriscono l'accordo.")
        diff_angle = math.degrees(math.atan((belly_d - d_hend) / (2.0 * diff_len)))
        stinger_len = st_len_ovr if st_len_ovr is not None else st_d * st_len_mult
        return dict(
            st_d=st_d, st_len=stinger_len, baffle_len=baffle_len, refl_frac=refl_frac,
            baffle_start=baffle_start, belly_len=lb, belly_len_target=lb_target,
            belly_adjusted=adjusted, diff_len=diff_len, diff_angle=diff_angle,
        )

    # Se la pancia automatica rende il diffusore troppo ripido, si riduce il
    # diametro finche' l'angolo rientra: meglio una pancia meno generosa che un
    # diffusore al limite del distacco.
    belly_original = belly_d
    geo = None
    for _ in range(60):
        geo = layout(stinger_d)
        if geo["diff_angle"] <= MAX_DIFF_ANGLE:
            break
        if not belly_auto:
            raise base.InputError(
                f"Diffusore a {geo['diff_angle']:.1f}\u00b0/lato con la pancia impostata: "
                "riduci il \u00d8 pancia, allunga l'accordo o accorcia la pancia.")
        belly_d *= 0.98
        if belly_d < max(20.0, 2.10 * d_port, d_hend / 0.90):
            raise base.InputError(
                f"Diffusore a {geo['diff_angle']:.1f}\u00b0/lato: con questo accordo non esiste "
                "una pancia automatica realizzabile. Alza il regime, allunga il collettore "
                "o imposta il \u00d8 pancia a mano.")
    else:
        raise base.InputError("Impossibile ridurre il diffusore sotto il limite con la pancia automatica.")
    belly_reduced = belly_d < belly_original - 1e-9

    # Lo spillo dipende dalla temperatura allo spillo, che dipende dalla geometria:
    # due o tre passate sono sufficienti.
    t_stinger_c = t_gas_c - STINGER_T0_DROP_C
    for _ in range(4):
        x_baffle_end = (leg_piston + hdr_ext + geo["diff_len"] + geo["belly_len"]
                        + geo["baffle_len"])
        total_x = x_baffle_end + geo["st_len"]
        t_stinger_c = t_gas_c - STINGER_T0_DROP_C
        if not st_auto:
            break
        new_d, st_clamped = _stinger_diameter(
            mdot, t_stinger_c + 273.15, dp_target, length_for, sil_k)
        if abs(new_d - stinger_d) < 0.05:
            stinger_d = new_d
            break
        stinger_d = new_d
        if stinger_d >= 0.6 * belly_d:
            raise base.InputError("Spillo troppo grande rispetto alla pancia: riduci il diametro.")
        geo = layout(stinger_d)

    geo = layout(stinger_d)
    stinger_len = geo["st_len"]
    baffle_len = geo["baffle_len"]
    baffle_start = geo["baffle_start"]
    belly_len = geo["belly_len"]
    diff_len = geo["diff_len"]
    diff_angle = geo["diff_angle"]
    if diff_angle > MAX_DIFF_ANGLE:
        raise base.InputError(
            f"Diffusore a {diff_angle:.1f}\u00b0/lato: troppo ripido. Riduci il \u00d8 pancia, "
            "allunga l'accordo o accorcia la pancia.")
    x_header_end = leg_piston + hdr_ext
    x_diff_end = x_header_end + diff_len
    x_belly_end = x_diff_end + belly_len
    x_baffle_end = x_belly_end + baffle_len
    x_stinger_end = x_baffle_end + stinger_len

    # ---------------- profilo termico ----------------
    t_stinger_default = t_gas_c - STINGER_T0_DROP_C
    if t_flange_c - amb_c <= 1.0:
        raise base.InputError("Temperatura gas troppo vicina a quella ambiente.")

    def cooling_k(x_end):
        if egt_meas2 is not None:
            x2 = leg_piston + (egt_meas2_pos if egt_meas2_pos is not None
                               else (x_baffle_end - leg_piston))
            if x2 <= leg_piston + 1.0:
                raise base.InputError("La seconda sonda deve essere a valle della flangia.")
            ratio = (egt_meas2 - amb_c) / (t_flange_c - amb_c)
            if not 0.0 < ratio < 1.0:
                raise base.InputError(
                    "La temperatura della seconda sonda non e' compatibile con l'EGT in flangia.")
            k = -math.log(ratio) / (x2 - leg_piston)
            return _clamp(k, 1e-6, 0.05), x2
        ratio = (t_stinger_default - amb_c) / (t_flange_c - amb_c)
        if not 0.0 < ratio < 1.0:
            ratio = 0.85
        k = -math.log(ratio) / max(x_end - leg_piston, 1.0)
        return k, None

    k_cool, probe2 = cooling_k(x_stinger_end)

    def temp_at(x):
        if x <= leg_piston:
            f = x / leg_piston if leg_piston > 0 else 1.0
            return t_port_c + (t_flange_c - t_port_c) * f
        return amb_c + (t_flange_c - amb_c) * math.exp(-k_cool * (x - leg_piston))

    t_stinger_c = temp_at(x_baffle_end)
    t_end_c = temp_at(x_stinger_end)
    t_stinger_k = t_stinger_c + 273.15

    # ---------------- spillo e contropressione finali ----------------
    if st_auto:
        # ultima passata con la temperatura reale allo spillo
        stinger_d, st_clamped = _stinger_diameter(
            mdot, t_stinger_k, dp_target, length_for, sil_k)
        geo = layout(stinger_d)
        stinger_len = geo["st_len"]
        baffle_len = geo["baffle_len"]
        baffle_start = geo["baffle_start"]
        belly_len = geo["belly_len"]
        diff_len = geo["diff_len"]
        diff_angle = geo["diff_angle"]
        x_belly_end = x_diff_end + belly_len
        x_baffle_end = x_belly_end + baffle_len
        x_stinger_end = x_baffle_end + stinger_len
        k_cool, probe2 = cooling_k(x_stinger_end)
        t_stinger_c = temp_at(x_baffle_end)
        t_end_c = temp_at(x_stinger_end)
        t_stinger_k = t_stinger_c + 273.15

    eff_area = base.stinger_effective_area(stinger_d, stinger_len, mdot, t_stinger_k, sil_k)
    try:
        pipe_dp = base.orifice_dp(mdot, t_stinger_k, eff_area) / 1e5
    except base.InputError as error:
        raise base.InputError(str(error)) from None
    if pipe_dp >= 0.35:
        add("warn", f"Contropressione {pipe_dp:.2f} bar molto alta: rischio di surriscaldamento.")
    stinger_area = math.pi * (stinger_d * 1e-3) ** 2 / 4.0
    stinger_mach = mdot * R_GAS * t_stinger_k / ((P_AMB + pipe_dp * 1e5) * stinger_area) \
        / _sound_speed(t_stinger_c)
    stinger_jet_mach = base.jet_mach(P_AMB + pipe_dp * 1e5, t_stinger_k)
    if stinger_mach >= 1.0 or stinger_jet_mach >= 1.0:
        raise base.InputError(
            "Spillo in regime sonico: il modello orifizio + Darcy non regge. Aumenta il diametro.")

    # ---------------- coni finali ----------------
    stage_angles = _stage_angles(diff_angle)
    cones = [
        {"name": "Duct", "d1": d_port, "d2": flange_d, "len": leg_piston,
         "pk": 2.0 * (h_port + w_port) / (math.pi * d_port) if d_port > 0 else 1.0},
        {"name": "Header", "d1": flange_d, "d2": d_hend, "len": hdr_ext},
    ]
    d = d_hend
    for name, frac, ang in zip(base.STAGE_NAMES, base.STAGE_FRAC, stage_angles):
        seg = frac * diff_len
        d2 = d + 2.0 * seg * math.tan(math.radians(ang))
        cones.append({"name": name, "d1": d, "d2": d2, "len": seg})
        d = d2
    cones[-1]["d2"] = belly_d
    cones.append({"name": "Belly", "d1": belly_d, "d2": belly_d, "len": belly_len})
    cones.append({"name": "Baffle", "d1": belly_d, "d2": stinger_d, "len": baffle_len})
    cones.append({"name": "Stinger", "d1": stinger_d, "d2": stinger_d, "len": stinger_len})

    # ---------------- sezioni e profilo ----------------
    sections = []
    x = 0.0
    for cone in cones:
        x0 = x
        x += cone["len"]
        if cone["name"] == "Duct":
            continue
        t_in = temp_at(x0)
        t_out = temp_at(x)
        sections.append({
            "name": cone["name"], "d1": cone["d1"], "d2": cone["d2"], "len": cone["len"],
            "target_len": base.DEFAULT_TARGET_LEN[cone["name"]], "bend": 0.0,
            "angle": base.section_angle(cone["d1"], cone["d2"], cone["len"]),
            "temp_in_c": t_in, "temp_out_c": t_out,
            "sound_speed": _sound_speed(0.5 * (t_in + t_out)),
        })
    sec = {s["name"]: s for s in sections}
    baf_angle = sec["Baffle"]["angle"]

    profile = []
    x0 = 0.0
    for cone in cones:
        steps = max(1, int(math.ceil(cone["len"] / 5.0)))
        for i in range(steps + 1):
            f = i / steps
            px = x0 + cone["len"] * f
            pd = cone["d1"] + (cone["d2"] - cone["d1"]) * f
            point = [round(px, 1), round(pd, 2), round(temp_at(px), 1)]
            if profile and abs(point[0] - profile[-1][0]) < 1e-9:
                profile[-1] = point
            else:
                profile.append(point)
        x0 += cone["len"]

    # ---------------- tempi e banda ----------------
    def arrival(x_mm, rpm):
        return 12.0 * rpm * (x_mm * 1e-3) / a_eff

    x_ds = x_header_end
    x_dref = base.diffuser_refl_pos(cones)
    if x_dref is None:
        x_dref = x_diff_end
    x_be = x_diff_end
    x_bend = x_belly_end
    x_mid = x_belly_end + baffle_len / 2.0
    x_refl = tuned_len
    x_end = x_baffle_end

    timing = {
        "eo": 0.0, "to": blowdown, "bdc": ex_dur / 2.0, "tc": ex_dur - blowdown, "ec": ex_dur,
        "emit": 0.0, "rpm": target_rpm, "rpm_tuned": target_rpm,
        "suction_start": arrival(x_ds, target_rpm),
        "suction_mid": arrival(x_dref, target_rpm),
        "suction_end": arrival(x_be, target_rpm),
        "plug_start": arrival(x_bend, target_rpm),
        "plug_geo_mid": arrival(x_mid, target_rpm),
        "plug_mid": arrival(x_refl, target_rpm),
        "plug_end": arrival(x_end, target_rpm),
    }

    def phase_at(rpm):
        ps = arrival(x_bend, rpm)
        pm = arrival(x_refl, rpm)
        pe = arrival(x_end, rpm)
        ss = arrival(x_ds, rpm)
        se = arrival(x_be, rpm)
        return {
            "rpm": rpm, "factor": rpm / target_rpm,
            "suction_start": ss, "suction_end": se,
            "plug_start": ps, "plug_mid": pm, "plug_end": pe,
            "index": base._plug_index(ex_dur, ps, pm, pe),
            "suction_ok": ss <= ex_dur / 2.0 <= se,
        }

    def rpm_at(x_mm, angle):
        return angle * a_eff * 1000.0 / (12.0 * x_mm) if x_mm > 0.0 else 0.0

    # Stessi punti della v13: baricentro del controcono, media con la fine e con
    # l'inizio del ritorno. Qui i tempi di volo sono lineari in x, quindi si
    # risolvono direttamente invece di cercare la radice.
    rpm_peak = rpm_at(x_refl, ex_dur)
    rpm_lo = rpm_at(0.5 * (x_mid + x_end), ex_dur)
    rpm_hi = rpm_at(0.5 * (x_bend + x_refl), ex_dur)
    rpm_suction_lo = rpm_at(x_be, ex_dur / 2.0)
    f_lo = min(base.BAND_FACTORS[0],
               math.floor(min(rpm_lo, rpm_suction_lo) / target_rpm * 20.0 - 0.5) / 20.0)
    f_hi = max(base.BAND_FACTORS[-1],
               math.ceil(rpm_hi / target_rpm * 20.0 + 0.5) / 20.0)
    f_lo = max(0.1, f_lo)
    rows = [phase_at(target_rpm * (f_lo + i * 0.05))
            for i in range(int(round((f_hi - f_lo) / 0.05)) + 1)]
    band = {
        "rpm_peak": rpm_peak, "rpm_lo": rpm_lo, "rpm_hi": rpm_hi,
        "rpm_suction_lo": rpm_suction_lo, "rows": rows,
    }

    # ---------------- grandezze derivate ----------------
    volume_mm3 = sum(base.frustum_volume(s["d1"], s["d2"], s["len"])
                     for s in sections if s["name"] != "Stinger")
    volume_total_mm3 = volume_mm3 + base.frustum_volume(stinger_d, stinger_d, stinger_len)
    d_hend_final = sec["Header"]["d2"]
    a_flange_area = math.pi * flange_d ** 2 / 4.0
    area_ratio = (belly_d / flange_d) ** 2
    l_jennings = ex_dur * base.JENNINGS_K / target_rpm
    l_bell = x_mid
    tuned_rpm = target_rpm

    derived = {
        "bore": bore, "piston_area": piston_area, "piston_speed": piston_speed, "x_eo": x_eo,
        "port_height": h_port, "port_width": w_port, "port_width_ratio": w_port / bore,
        "d_port_eq": d_port, "blowdown": blowdown, "cr_eff": cr_eff, "v_clear": v_clear,
        "egt": t_flange_c, "egt_auto": t_gas_c, "egt_estimated": egt_estimated,
        "egt_port": t_port_c, "egt_stinger": t_stinger_c, "egt_end": t_end_c,
        "a_flange": a_flange, "a_mean": a_eff, "a_jennings": 510.0,
        "a_jennings_eq": 2.0 * base.JENNINGS_K * 6.0 / 1000.0,
        "a_gas": a_gas, "t_wave_c": t_wave_c, "wave_temp_drop_c": WAVE_TEMP_DROP_C,
        "wave_friction": WAVE_FRICTION,
        "pulse_amp": 0.0,
        "wave_requested_u_a_max": 0.0, "wave_u_a_ceiling": 0.5, "wave_u_limited": False,
        "t_ex_ms": ex_dur / (6.0 * target_rpm) * 1000.0,
        "t_fly_ms": 2.0 * tuned_len * 1e-3 / a_eff * 1000.0,
        "emit_deg": 0.0, "mdot_gs": mdot * 1000.0,
        "dr": dr, "dr_auto": dr_auto, "dr_estimated": dr_ovr is None,
        "rpm_eff": target_rpm, "rpm_off_pct": 0.0, "rpm_nom": preset["rpm_nom"],
        "rpm_lo_preset": preset["rpm_lo"], "rpm_hi_preset": preset["rpm_hi"],
        "l_tuned": tuned_len, "l_mid": x_mid, "l_bell_refl": l_bell,
        "l_refl": x_refl, "refl_offset": x_refl - x_mid, "l_build": l_build,
        "int_duct": int_duct, "leg_piston": leg_piston, "tuned_len_const_t": None,
        "l_jennings": l_jennings, "jennings_pct": (tuned_len / l_jennings - 1.0) * 100.0,
        "jennings_parts": {"calib": l_jennings * calib / 100.0, "gas": None, "cool": None,
                           "delay": 0.0, "centroid": 0.0},
        "header_len": sec["Header"]["len"], "header_angle": hdr_angle,
        "d_header_end": d_hend_final, "header_ext": hdr_ext, "header_auto": header_auto,
        "header_clamped": header_clamped, "header_ideal_d": flange_ideal,
        "header_ideal_ratio": flange_ratio,
        "diff_len": diff_len, "diff_angle": diff_angle, "stage_angles": stage_angles,
        "belly_d": belly_d, "belly_auto": belly_auto, "belly_len": belly_len,
        "belly_len_target": geo["belly_len_target"], "belly_len_auto": lb_ovr is None,
        "belly_area_ratio": area_ratio, "belly_ratio_exd": belly_d / d_port,
        "baffle_angle": baf_angle, "baffle_len": baffle_len,
        "stinger_d": stinger_d, "stinger_len": stinger_len, "stinger_auto": st_auto,
        "stinger_area_ratio": (math.pi * stinger_d ** 2 / 4.0) / a_flange_area,
        "stinger_mach": stinger_mach, "stinger_jet_mach": stinger_jet_mach,
        "stinger_clamped": st_clamped,
        "pipe_dp": pipe_dp, "pipe_dp_target": dp_target if st_auto else None,
        "stinger_ratio_auto": stinger_d / flange_d,
        "heat_mult": 1.0, "heat_calibrated": egt_meas2 is not None, "heat_converged": True,
        "total_len": sum(s["len"] for s in sections),
        "volume_l": volume_mm3 / 1e6, "volume_total_l": volume_total_mm3 / 1e6,
        "volume_ratio": volume_mm3 / 1e3 / cc,
        "flange_to_port_area": a_flange_area / ex_area,
        "ta_ex": ta_ex, "ta_bd": ta_bd, "ta_tr": ta_tr,
        "ta_ex_target": ta_ex_target, "ta_bd_target": ta_bd_target, "ta_tr_target": ta_tr_target,
        "ta_ex_ratio": ta_ex / ta_ex_target, "ta_bd_ratio": ta_bd / ta_bd_target,
        "ta_tr_ratio": ta_tr / ta_tr_target,
        "ta_tr_area_est": tr_area,
        "x_marks": {"diffuser_start": x_ds, "diffuser_refl": x_dref, "belly_start": x_be,
                    "belly_end": x_bend, "tuned": x_refl, "mid": x_mid, "refl": x_refl,
                    "baffle_end": x_end, "probe2": probe2, "flange": leg_piston},
        "band": band,
    }

    # ---------------- verifiche ----------------
    add("info", f"Motore v16 a onde: T gas {t_gas_c:.0f} \u00b0C, T efficace "
                f"{t_wave_c:.0f} \u00b0C, a_eff {a_eff:.0f} m/s (attrito {WAVE_FRICTION * 100:.0f}%), "
                f"L = {tuned_len:.1f} mm dal pistone.")
    add("info", f"Preset {mode}: regime nominale {preset['rpm_nom']:.0f} RPM "
                f"({preset['rpm_lo']:.0f}-{preset['rpm_hi']:.0f}); target inserito {target_rpm:.0f} RPM.")
    if not preset["rpm_lo"] <= target_rpm <= preset["rpm_hi"]:
        add("warn", f"Regime target {target_rpm:.0f} fuori dal campo {preset['rpm_lo']:.0f}-"
                    f"{preset['rpm_hi']:.0f} del preset {mode}: l'accordo segue il valore inserito, "
                    "non il preset. Per quel regime valuta un altro utilizzo o una taratura.")
    if egt_estimated:
        add("info", f"T gas stimata dal preset e dalle correzioni (carter, materiale, raffreddamento, "
                    f"pistone). Con una EGT misurata in flangia il calcolo migliora.")
    else:
        add("info", f"T gas impostata dalla misura EGT {egt_meas:.0f} \u00b0C.")
    if abs(flange_ratio - 1.0) > 0.15:
        add("warn", f"\u00d8 flangia {flange_d:.1f} mm vs ideale {flange_ideal:.1f} mm "
                    f"({flange_ratio:.2f}): la formula D=2\u221a(cc\u00b7RPM/K) indica una perdita "
                    "di carico o una riflessione fuori progetto. Verifica l'attacco reale.")
    else:
        add("ok", f"\u00d8 flangia {flange_d:.1f} mm vicino all'ideale {flange_ideal:.1f} mm "
                  f"(formula della specifica, K={FLANGE_K:.0f}).")
    if not 0.9 <= derived["flange_to_port_area"] <= 1.4:
        add("info", f"Area flangia/area luce = {derived['flange_to_port_area']:.2f}: fuori dal "
                    "campo usuale 0,9-1,4; non e' una diagnosi senza il profilo della luce.")
    if w_port / bore > 0.72:
        add("warn", f"Finestra rettangolare equivalente larga {w_port:.1f} mm "
                    f"({w_port / bore * 100:.0f}% alesaggio): oltre il 72% il pistone e gli anelli "
                    "sono sollecitati; non e' la larghezza reale di una luce sagomata.")

    level = "ok" if ta_ex / ta_ex_target >= 0.9 else ("info" if ta_ex / ta_ex_target >= 0.75 else "warn")
    add(level, f"Area-tempo scarico {ta_ex:.3e} s/cm = {ta_ex / ta_ex_target * 100:.0f}% del target "
               f"{ta_ex_target:.2e} ({mode}). " + (
                   "Sufficiente." if level == "ok" else
                   "Marginale: alza o allarga la luce, oppure abbassa il regime." if level == "info" else
                   "Insufficiente: il motore non riesce a riempire/svuotare in tempo; alza la luce o "
                   "riduci il regime."))
    level = "ok" if ta_bd / ta_bd_target >= 0.9 else ("info" if ta_bd / ta_bd_target >= 0.75 else "warn")
    add(level, f"Area-tempo blowdown {ta_bd:.3e} s/cm = {ta_bd / ta_bd_target * 100:.0f}% del target "
               f"{ta_bd_target:.2e}; blowdown {blowdown:.0f}\u00b0. " + (
                   "La pressione ha margine per scendere prima dei travasi." if level == "ok" else
                   "Marginale: controlla la pressione in cilindro all'apertura travasi." if level == "info" else
                   "Corto: i travasi potrebbero aprirsi contro pressione; alza lo scarico o "
                   "addolcisci il collettore."))
    level = "ok" if ta_tr / ta_tr_target >= 0.9 else ("info" if ta_tr / ta_tr_target >= 0.75 else "warn")
    add(level, f"Area-tempo travasi {ta_tr:.3e} s/cm = {ta_tr / ta_tr_target * 100:.0f}% del target "
               f"{ta_tr_target:.2e} (area travasi stimata {tr_area:.0f} mm\u00b2 = "
               f"{TRANSFER_AREA_FACTOR:.2f} x scarico). "
               "La stima va sostituita con l'area reale dei travasi.")
    if blowdown < 20.0 or blowdown > 45.0:
        add("warn", f"Blowdown {blowdown:.0f}\u00b0 fuori dal campo tipico 25-40\u00b0.")
    else:
        add("ok", f"Blowdown {blowdown:.0f}\u00b0 nel campo tipico 25-40\u00b0.")
    if piston_speed > 22.0:
        add("warn", f"Velocita' media pistone {piston_speed:.1f} m/s oltre i limiti tipici 20-22 m/s.")

    if header_auto:
        add("info", f"Collettore automatico: {hdr_ext:.1f} mm esterni dalla flangia = "
                    f"{(preset['hdr_mult'] + ch['hdr_d']):.2f} x \u00d8 flangia; "
                    f"{hdr_ext + leg_piston:.1f} mm dal pistone, {hdr_angle:.1f}\u00b0/lato.")
    else:
        add("info", f"Collettore impostato: {hdr_ext:.1f} mm esterni, "
                    f"{hdr_ext + leg_piston:.1f} mm dal pistone, {hdr_angle:.1f}\u00b0/lato.")
    if header_clamped:
        add("warn", "Collettore automatico accorciato per rispettare il diametro pancia.")
    stg = ", ".join(f"{a:.1f}" for a in stage_angles)
    diff_txt = (f"Diffusore {diff_angle:.1f}\u00b0/lato medio (da \u00d8{d_hend_final:.1f} a "
                f"\u00d8{belly_d:.1f} mm in {diff_len:.0f} mm), coni a {stg}\u00b0/lato.")
    if diff_angle > 10.0:
        add("warn", diff_txt + " Oltre 10\u00b0/lato: rischio di distacco; riduci pancia o allunga l'accordo.")
    elif diff_angle < 2.0:
        add("info", diff_txt + " Molto dolce: depressione ampia ma debole; valuta una pancia piu' corta.")
    else:
        add("ok", diff_txt)
    if geo["belly_adjusted"]:
        add("warn", f"Pancia accorciata da {geo['belly_len_target']:.0f} a {belly_len:.0f} mm "
                    "per lasciare spazio al diffusore.")
    if belly_reduced:
        add("warn", f"Pancia ridotta da \u00d8{belly_original:.1f} a \u00d8{belly_d:.1f} mm "
                    f"({belly_d / d_port:.2f} x EXD) per tenere il diffusore sotto "
                    f"{MAX_DIFF_ANGLE:.0f}\u00b0/lato.")
    add("info", f"Pancia \u00d8{belly_d:.1f} mm x {belly_len:.0f} mm = {derived['belly_ratio_exd']:.2f} x EXD "
                f"(Blair 2,25-3,25); volume {derived['volume_l']:.2f} L = {derived['volume_ratio']:.1f} x cilindrata.")
    if not 2.25 <= derived["belly_ratio_exd"] <= 3.25:
        add("info", f"Pancia/EXD {derived['belly_ratio_exd']:.2f} fuori dal campo Blair 2,25-3,25.")
    add("info", f"Controcono {baf_angle:.1f}\u00b0/lato x {baffle_len:.0f} mm; riflessione a "
                f"{tuned_len:.0f} mm dal pistone (baricentro |d ln A|). Total length from flange "
                f"{derived['total_len']:.0f} mm.")
    if baffle_len > 0.4 * tuned_len:
        add("info", f"Controcono lungo {baffle_len:.0f} mm ({baffle_len / tuned_len * 100:.0f}% di L): "
                    "riflessione piu' dolce e banda piu' stretta.")

    add("info", f"Spillo \u00d8{stinger_d:.1f} x {stinger_len:.0f} mm: {pipe_dp:.3f} bar medi "
                f"(target {dp_target:.3f}); portata {mdot * 1000:.1f} g/s, T spillo {t_stinger_c:.0f} \u00b0C, "
                f"silenziatore {sil_short}. Non deriva dal diametro flangia.")
    if st_clamped:
        add("warn", f"Lo spillo calcolato tocca il limite geometrico del solver (4-60 mm): "
                    f"controlla portata e contropressione. Diametro usato {stinger_d:.1f} mm.")
    bell = base.bell_stinger(cc)
    _, bell_label, bell_lo, bell_hi, len_lo, len_hi = bell
    inside = bell_lo <= stinger_d <= bell_hi and len_lo <= stinger_len <= len_hi
    add("ok" if inside else "info",
        f"Riferimento Bell {bell_label} cc: spillo interno \u00d8{bell_lo:.0f}-{bell_hi:.0f} mm, "
        f"lunghezza {len_lo:.0f}-{len_hi:.0f} mm. Il valore v16 e' \u00d8{stinger_d:.1f} x "
        f"{stinger_len:.0f} mm." + ("" if inside else " Fuori intervallo: verifica al banco."))
    if stinger_mach > 0.3:
        add("warn", f"Mach medio spillo {stinger_mach:.2f} > 0,3: comprimibilita' non trascurabile; "
                    "il modello Darcy e' indicativo.")
    if dp_ovr is not None and not st_auto:
        add("info", f"Contropressione impostata {dp_ovr:.3f} bar ignorata: lo spillo manuale "
                    f"\u00d8{stinger_d:.1f} mm produce {pipe_dp:.3f} bar.")
    if st_len_ovr is None:
        add("info", f"Lunghezza spillo automatica = \u00d8 x {st_len_mult:.1f} = {stinger_len:.0f} mm.")

    if egt_meas2 is not None:
        add("info", f"Raffreddamento calibrato con la 2\u00aa sonda a {egt_meas2:.0f} \u00b0C"
                    + (f" ({probe2 - leg_piston:.0f} mm dalla flangia)" if probe2 is not None else "")
                    + f": coefficiente k={k_cool:.5f} 1/mm. Una sonda tara un coefficiente globale.")
    else:
        add("info", "Raffreddamento del profilo stimato (esponenziale verso lo spillo); una seconda "
                    "sonda lo rende coerente con lo scarico reale.")
    if squish < 0.5:
        add("warn", f"Squish {squish:.2f} mm molto stretto: rischio contatto pistone-testa.")
    elif squish > 1.8:
        add("info", f"Squish {squish:.2f} mm piuttosto aperto (non influenza l'espansione).")
    if calib != 0.0:
        add("info", f"Taratura lunghezza attiva: {calib:+.1f}%.")

    add("info", f"Banda di sincronismo teorica {band['rpm_lo']:.0f}-{band['rpm_hi']:.0f} RPM "
                f"(accordo {band['rpm_peak']:.0f}); sotto {band['rpm_suction_lo']:.0f} RPM la "
                "depressione non copre il PMI. Non e' una curva di potenza.")
    add("warn", "Predimensionamento non validato su questo motore: mancano profilo reale delle luci, "
                "area-tempo misurata, EGT, onde di pressione e prove al banco. Il modello a onde e' "
                "un progetto fisico semplificato, non una certificazione di potenza o termica.")

    results = {
        "tuned_length_theory": tuned_len,
        "tuned_length_build": l_build,
        "belly_diameter": belly_d,
        "stinger_diameter": stinger_d,
        "diffuser_angle": diff_angle,
        "egt_flange": t_flange_c,
        "wave_speed": a_eff,
        "tuned_rpm": target_rpm,
        "pipe_dp_bar": pipe_dp,
        "time_area_exhaust": ta_ex,
        "time_area_blowdown": ta_bd,
        "time_area_target": ta_ex_target,
        "flange_ideal_diameter": flange_ideal,
    }
    return {
        "project_name": f"{cc:.0f}cc_{target_rpm:.0f}rpm_{mode.split(' ')[0]}_v16",
        "version": base.DATA_VERSION,
        "engine": "v16_onde",
        "angle_convention": "per_side",
        "parameters": normalize_params(params),
        "results": results,
        "sections": sections,
        "derived": derived,
        "timing": timing,
        "warnings": warns,
        "profile": profile,
    }


def format_report(data):
    d, t, p = data["derived"], data["timing"], data["parameters"]
    lines = [
        "=== ESPANSIONE 2T - MOTORE A ONDE v16 - PREDIMENSIONAMENTO NON VALIDATO ===",
        f"Motore: {p['cc']:g} cc | alesaggio {d['bore']:.1f} x corsa {p['stroke']:g} mm | "
        f"biella {p['rod_len']:g} mm",
        f"Utilizzo: {p['mode']} | Carattere: {p['character']} | Silenziatore: {p['silencer']}",
        "",
        "--- CASCATA FISICA ---",
        f"Regime target {t['rpm']:.0f} RPM; T gas {d['egt_auto']:.0f} C -> T efficace "
        f"{d['t_wave_c']:.0f} C; a_eff {d['a_mean']:.0f} m/s (attrito {d['wave_friction'] * 100:.0f}%).",
        f"L = theta_ex * a_eff / (12 * RPM) = {d['l_tuned']:.1f} mm dal pistone; "
        f"dalla flangia {d['l_build']:.1f} mm.",
        f"Confronto regola 510 m/s: {d['l_jennings']:.1f} mm ({d['jennings_pct']:+.1f}%).",
        f"Flangia ideale {d['header_ideal_d']:.1f} mm; reale {d['header_ideal_ratio'] * d['header_ideal_d']:.1f} mm "
        f"({d['header_ideal_ratio']:.2f}).",
        "",
        "--- LUCI, AREA-TEMPO E BLOWDOWN ---",
        f"Scarico {p['ex_dur']:g} / travasi {p['tr_dur']:g} gradi; blowdown {d['blowdown']:.1f} gradi.",
        f"Area finestra {p['ex_area']:g} mm2; EXD {d['d_port_eq']:.2f} mm; rettangolo "
        f"{d['port_height']:.1f} x {d['port_width']:.1f} mm.",
        f"Area-tempo scarico {d['ta_ex']:.3e} s/cm = {d['ta_ex_ratio'] * 100:.0f}% del target "
        f"{d['ta_ex_target']:.2e}.",
        f"Area-tempo blowdown {d['ta_bd']:.3e} s/cm = {d['ta_bd_ratio'] * 100:.0f}% del target "
        f"{d['ta_bd_target']:.2e}.",
        f"Area-tempo travasi {d['ta_tr']:.3e} s/cm = {d['ta_tr_ratio'] * 100:.0f}% del target "
        f"{d['ta_tr_target']:.2e} (area stimata {d['ta_tr_area_est']:.0f} mm2).",
        f"DR {d['dr']:.2f} ({'stimato' if d['dr_estimated'] else 'impostato'}); portata "
        f"{d['mdot_gs']:.1f} g/s.",
        "",
        "--- GEOMETRIA (DIAMETRI INTERNI; LUNGHEZZE ASSIALI; ANGOLI PER LATO) ---",
    ]
    for s in data["sections"]:
        lines.append(
            f"{base.SECTION_LABELS.get(s['name'], s['name']):<19}{s['d1']:7.2f} -> {s['d2']:7.2f} mm | "
            f"L {s['len']:7.2f} mm | {s['angle']:6.2f} gradi | {s['temp_in_c']:4.0f} -> "
            f"{s['temp_out_c']:4.0f} C")
    lines += [
        "",
        "--- RIFERIMENTI ---",
        f"Collettore {d['header_ext']:.1f} mm esterni ({d['header_angle']:.1f} gradi/lato); "
        f"diffusore {d['diff_angle']:.1f} gradi/lato; pancia {d['belly_d']:.1f} x {d['belly_len']:.0f} mm; "
        f"controcono {d['baffle_angle']:.1f} gradi x {d['baffle_len']:.0f} mm.",
        f"Spillo {d['stinger_d']:.1f} x {d['stinger_len']:.0f} mm; contropressione {d['pipe_dp']:.3f} bar; "
        f"Mach medio {d['stinger_mach']:.2f}.",
        f"Volume {d['volume_l']:.2f} L senza spillo ({d['volume_ratio']:.1f} x cc); "
        f"{d['volume_total_l']:.2f} L con spillo.",
        f"Totale flangia -> fine spillo {d['total_len']:.1f} mm.",
        "",
        f"--- TEMPI DI VOLO (gradi dopo apertura scarico, {t['rpm']:.0f} RPM) ---",
        f"Travasi {t['to']:.0f}-{t['tc']:.0f}; PMI {t['bdc']:.0f}; chiusura scarico {t['ec']:.0f}.",
        f"Ritorni dal diffusore {t['suction_start']:.1f}-{t['suction_end']:.1f}; baricentro "
        f"{t['suction_mid']:.1f}.",
        f"Ritorni dal controcono {t['plug_start']:.1f}-{t['plug_end']:.1f}; baricentro "
        f"{t['plug_mid']:.1f}.",
        "",
        f"Banda di sincronismo {d['band']['rpm_lo']:.0f}-{d['band']['rpm_hi']:.0f} RPM; "
        f"accordo {d['band']['rpm_peak']:.0f} RPM. Non e' una curva di potenza.",
    ]
    tags = {"ok": "[OK] ", "info": "[i] ", "warn": "[!] ", "err": "[ERR] "}
    lines += ["", "--- VERIFICHE E LIMITI ---"]
    lines.extend(tags.get(level, "") + text for level, text in data["warnings"])
    lines += ["", "Quote nominali del modello a onde: non accuratezza garantita al millimetro.",
              "Per validare servono geometria e profilo luci misurati, EGT, onde di pressione e banco."]
    return "\n".join(lines)

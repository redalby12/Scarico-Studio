"""
2T Suite v15 - integrazione con il motore di calcolo della v13:
  1. calcolo espansione (master_v13_chiarezza_quote.py, geometria e taratura manuali)
  2. sviluppo sagome coni ed esportazione
  3. fasature 1:1 (diagramma_fasature.py)
  4. quote pistone (cinematica e controllo fasi)

Nelle modalita' Pista il collettore automatico viene corretto a 70-100 mm esterni
dalla flangia con 2,5-3,5 gradi per lato; il diffusore parte dallo stesso angolo e
cresce in modo lineare fino alla pancia, senza salti di pendenza nel raccordo.
La Strada usa un collettore proporzionato al regime (circa 100-160 mm esterni) e
una pancia piu' generosa, per non ritrovarsi con un tubo da gara stretto e corto.
Lo spillo automatico non deriva piu' dal diametro flangia: viene dimensionato
sulla portata di gas e sull'EGT per una contropressione target (Strada 0.120,
Pista 0.115, Extreme 0.105 bar). La v13 da sola allunga il collettore fino a
6,5-8,5 volte il diametro equivalente, penalizzando l'estrazione ai regimi di picco.

Avvio:            python master_v15_integrato.py
Solo calcolo:     python master_v15_integrato.py --calc [progetto.json] [--json]

Richiede nella stessa cartella master_v13_chiarezza_quote.py, master_v14_integrato.py
(per le schede 3-4), master.py, exhaust_model.py e diagramma_fasature.py.
"""
import argparse
import json
import math
import sys
from functools import lru_cache

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = ttk = None

import master_v13_chiarezza_quote as engine
from master_v14_integrato import FasaturePanel, PistonQuotaPanel


def _auto(value):
    return value is None or str(value).strip() == "" or str(value).strip().lower() == "auto"


def _number(value, fallback):
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


_STREET_MODE = "Strada Sportiva"
_STREET_BELLY_RATIO = 2.55
_STREET_HEADER_FRACTION = 0.16
_STREET_HEADER_MIN, _STREET_HEADER_MAX = 100.0, 160.0
_STREET_HEADER_ANGLE = 2.1
_STINGER_DP = {"strada": 0.120, "pista": 0.115, "extreme": 0.105}


def _mode_kind(mode):
    if "Extreme" in mode:
        return "extreme"
    if "Pista" in mode:
        return "pista"
    if "Strada" in mode:
        return "strada"
    return None


def _header_correction(params):
    """Collettore automatico adattato alla modalita' e al regime."""
    mode = str(params.get("mode", engine.DEFAULTS.get("mode", "")))
    kind = _mode_kind(mode)
    if kind is None:
        return params, None
    length_auto = _auto(params.get("hdr_len"))
    angle_auto = _auto(params.get("hdr_angle"))
    if not (length_auto or angle_auto):
        return params, None

    defaults = engine.DEFAULTS
    stroke = _number(params.get("stroke"), _number(defaults.get("stroke"), 0.0))
    rod = _number(params.get("rod_len"), _number(defaults.get("rod_len"), 0.0))
    ex_dur = _number(params.get("ex_dur"), _number(defaults.get("ex_dur"), 0.0))
    int_duct = _number(params.get("int_duct"), _number(defaults.get("int_duct"), 0.0))
    ex_area = _number(params.get("ex_area"), _number(defaults.get("ex_area"), 0.0))
    target_rpm = _number(params.get("target_rpm"), _number(defaults.get("target_rpm"), 0.0))
    if (stroke <= 0.0 or rod <= stroke / 2.0 or ex_area <= 0.0
            or not 0.0 < ex_dur < 360.0 or target_rpm <= 0.0):
        return params, None

    x_eo = engine.piston_x(180.0 - ex_dur / 2.0, stroke, rod)
    leg_piston = (stroke - x_eo) + int_duct
    d_port = math.sqrt(4.0 * ex_area / math.pi)
    if kind == "strada":
        # Il collettore stradale segue l'accordo: non e' un tubo da gara corto,
        # ma nemmeno i 180 mm fissi che la v13 impone a un 12.500 giri.
        l_jennings = ex_dur * engine.JENNINGS_K / target_rpm
        external = min(max(_STREET_HEADER_FRACTION * l_jennings,
                           _STREET_HEADER_MIN), _STREET_HEADER_MAX)
        angle = _STREET_HEADER_ANGLE
    elif kind == "extreme":
        external, angle = 2.65 * d_port, 3.0
    else:
        external, angle = 2.90 * d_port, 2.8
    if kind != "strada":
        external = min(max(external, 70.0), 100.0)

    corrected = dict(params)
    applied = {"kind": kind}
    if length_auto:
        corrected["hdr_len"] = f"{leg_piston + external:.3f}"
        applied["external"] = external
        applied["from_piston"] = leg_piston + external
    if angle_auto:
        corrected["hdr_angle"] = f"{angle:.2f}"
        applied["angle"] = angle
        applied["stage_floor"] = None if kind == "extreme" else angle
    return corrected, applied


_ORIGINAL_STAGE_ANGLES = engine.diffuser_stage_angles
_STAGE_FLOOR = None


@lru_cache(maxsize=256)
def _smooth_stage_angles(th_avg, floor):
    """Quattro coni in progressione lineare dal raccordo alla pancia."""
    target = math.tan(math.radians(th_avg))

    def angles(last):
        return [floor + (last - floor) * index / 3.0 for index in range(4)]

    def error(last):
        return (sum(frac * math.tan(math.radians(angle))
                    for frac, angle in zip(engine.STAGE_FRAC, angles(last)))
                - target)

    high = min(engine.MAX_STAGE_ANGLE, floor + 30.0)
    if error(high) < 0.0:
        return None
    low = floor + 1e-9
    for _ in range(60):
        middle = 0.5 * (low + high)
        if error(middle) < 0.0:
            low = middle
        else:
            high = middle
    return tuple(angles(0.5 * (low + high)))


def _diffuser_stage_angles(th_avg):
    if _STAGE_FLOOR is None:
        return _ORIGINAL_STAGE_ANGLES(th_avg)
    smoothed = _smooth_stage_angles(round(th_avg, 4), _STAGE_FLOOR)
    return smoothed if smoothed is not None else _ORIGINAL_STAGE_ANGLES(th_avg)


engine.diffuser_stage_angles = _diffuser_stage_angles


_ORIGINAL_COMPUTE = engine.compute_exhaust


def _run_engine(params, applied, street_belly):
    global _STAGE_FLOOR
    previous_floor = _STAGE_FLOOR
    previous_street = engine.MODE_DATA.get(_STREET_MODE)
    _STAGE_FLOOR = applied.get("stage_floor") if applied else None
    if street_belly and previous_street is not None:
        engine.MODE_DATA[_STREET_MODE] = dict(previous_street, belly_ratio=_STREET_BELLY_RATIO)
    try:
        return _ORIGINAL_COMPUTE(params)
    finally:
        _STAGE_FLOOR = previous_floor
        if street_belly and previous_street is not None:
            engine.MODE_DATA[_STREET_MODE] = previous_street


def _stinger_target(params):
    if not (_auto(params.get("stinger_d")) and _auto(params.get("pipe_dp"))):
        return None
    return _STINGER_DP.get(_mode_kind(str(params.get("mode", ""))))


def _auto_stinger_diameter(data, params, target):
    """Diametro che passa mdot a quella contropressione: portata, EGT e silenziatore,
    non il diametro flangia."""
    derived = data.get("derived") or {}
    mdot = _number(derived.get("mdot_gs"), 0.0) * 1e-3
    egt = derived.get("egt_stinger")
    if mdot <= 0.0 or egt is None:
        return None
    t_k = _number(egt, 0.0) + 273.15
    if t_k <= 0.0:
        return None

    mode = str(params.get("mode", ""))
    md = engine.MODE_DATA.get(mode)
    if md is None:
        return None
    if _auto(params.get("stinger_len")):
        length_mult = md["st_len"]
        length_for = lambda diameter: diameter * length_mult
    else:
        fixed_length = _number(params.get("stinger_len"), 0.0)
        if fixed_length <= 0.0:
            return None
        length_for = lambda diameter: fixed_length

    silencer = str(params.get("silencer", engine.DEFAULTS.get("silencer", "")))
    sil_k = engine.SILENCER_K["Nessuno" if "Nessuno" in silencer
                               else ("Strada" if "Strada" in silencer else "Race")]
    flux = engine.orifice_flux_pulsed(target * 1e5, t_k)

    def deficit(diameter):
        area = engine.stinger_effective_area(diameter, length_for(diameter), mdot, t_k, sil_k)
        return flux * area - mdot

    lo, hi = 4.0, 60.0
    if deficit(lo) >= 0.0:
        diameter = lo
    elif deficit(hi) <= 0.0:
        diameter = hi
    else:
        diameter = engine._bisect(deficit, lo, hi, iters=50)

    # Il carattere (tiro/allungo) resta un ritocco di qualche punto percentuale.
    ratio = _number(derived.get("stinger_ratio_auto"), 0.0)
    base = _number(md.get("st_ratio"), 0.0)
    if ratio > 0.0 and base > 0.0:
        diameter *= ratio / base
    return diameter


def _compute_auto(params, applied, street_belly, solve_params, target):
    data = _run_engine(params, applied, street_belly)
    diameter = _auto_stinger_diameter(data, solve_params, target)
    if diameter is None:
        return data, None
    used = diameter
    for _ in range(3):
        used = diameter
        trial = dict(params)
        trial["stinger_d"] = f"{used:.3f}"
        data = _run_engine(trial, applied, street_belly)
        refined = _auto_stinger_diameter(data, solve_params, target)
        if refined is None or abs(refined - used) < 0.05:
            break
        diameter = refined
    return data, used


def compute_exhaust(params):
    corrected, applied = _header_correction(params)
    kind = applied.get("kind") if applied else _mode_kind(str(params.get("mode", "")))
    street_belly = kind == "strada" and _auto(params.get("belly_d"))
    target = _stinger_target(params)
    diameter = None
    if target is None:
        data = _run_engine(corrected, applied, street_belly)
    else:
        data, diameter = _compute_auto(corrected, applied, street_belly, params, target)

    if not applied and diameter is None and not street_belly:
        return data

    # Il progetto salvato deve restare in automatico: i valori iniettati servono
    # solo al calcolo, altrimenti al riavvio diventerebbero quote manuali.
    saved = dict(data.get("parameters", {}))
    if applied:
        if "external" in applied:
            saved["hdr_len"] = ""
        if "angle" in applied:
            saved["hdr_angle"] = ""
    if diameter is not None:
        saved["stinger_d"] = ""
    data["parameters"] = saved

    warnings = list(data.get("warnings", []))
    if applied:
        label = "strada" if kind == "strada" else "racing"
        if "external" in applied:
            warnings = [
                (level, text.replace("Collettore impostato:", f"Collettore {label} (auto v15):"))
                if "Collettore impostato:" in text else (level, text)
                for level, text in warnings
            ]
            warnings.append((
                "info",
                f"Auto v15: collettore {label} esterno {applied['external']:.0f} mm dalla flangia "
                f"({applied['from_piston']:.0f} mm dal pistone)."))
        if "angle" in applied:
            warnings = [
                (level, text) for level, text in warnings
                if "fuori dal campo usuale 0.8-2.3" not in text
            ]
            field = "strada, proporzionato al regime" if kind == "strada" else "campo racing 2.5-3.5\u00b0/lato"
            warnings.append((
                "ok",
                f"Auto v15: angolo collettore {applied['angle']:.1f}\u00b0/lato ({field})."))
    if street_belly:
        derived = data.get("derived") or {}
        warnings.append((
            "info",
            f"Auto v15: pancia Strada {_STREET_BELLY_RATIO:.2f} x EXD (la v13 usava 2.25): "
            f"\u00d8{derived.get('belly_d', 0.0):.1f} mm, volume {derived.get('volume_l', 0.0):.2f} L."))
    if diameter is not None:
        warnings = [
            (level, text) for level, text in warnings
            if not text.startswith("Spillo \u00d8")
        ]
        derived = data.get("derived") or {}
        cc = _number(params.get("cc"), 0.0)
        bell = engine.bell_stinger(cc)
        bell_label, bell_lo, bell_hi, len_lo, len_hi = bell[1], bell[2], bell[3], bell[4], bell[5]
        stinger_len = _number(derived.get("stinger_len"), 0.0)
        inside = bell_lo <= diameter <= bell_hi and len_lo <= stinger_len <= len_hi
        warnings.append((
            "ok" if inside else "info",
            f"Auto v15: spillo \u00d8{diameter:.1f} x {stinger_len:.0f} mm dimensionato sulla portata "
            f"({derived.get('mdot_gs', 0.0):.1f} g/s) per {target:.3f} bar medi; non deriva dal diametro "
            f"flangia. Riferimento Bell {bell_label} cc: \u00d8{bell_lo:.0f}-{bell_hi:.0f} mm, "
            f"lunghezza {len_lo:.0f}-{len_hi:.0f} mm."))
        derived["stinger_auto"] = True
        derived["pipe_dp_target"] = target
    data["warnings"] = warnings
    return data


engine.compute_exhaust = compute_exhaust


# L'etichetta della v13 non diceva che la quota e' misurata dal cielo del pistone:
# e' la causa per cui un valore esterno di 90-100 mm veniva rifiutato come troppo corto.
_LABELS = {
    "hdr_len": (
        "Lung. collettore dal pistone (mm)",
        "Dal cielo del pistone al termine del collettore. Vuoto = automatico v15: "
        "70-100 mm esterni dalla flangia in Pista/Extreme, circa 100-160 mm in Strada "
        "in funzione del regime. La quota esterna si ottiene sottraendo l'altezza della "
        "luce e il condotto nel cilindro (circa 60 mm in totale)."),
    "hdr_angle": (
        "Angolo collettore (\u00b0/lato)",
        "Conicita' per lato. Vuoto = 2.8\u00b0/lato in Pista, 3.0\u00b0 in Extreme e 2.1\u00b0 "
        "in Strada. Nel calcolo automatico il diffusore parte dallo stesso angolo e cresce "
        "senza salti di pendenza. 0 = cilindrico."),
    "pipe_dp": (
        "Contropressione media (bar)",
        "Vuoto = automatico v15: spillo dimensionato per 0.120 bar in Strada, 0.115 in Pista "
        "e 0.105 in Extreme. Inserendo un valore, lo spillo viene calcolato per quella "
        "contropressione con i limiti 25-55% dell'area flangia della v13."),
    "stinger_d": (
        "\u00d8 spillo (mm)",
        "Vuoto = calcolato dalla portata di gas, dall'EGT e dal silenziatore per la "
        "contropressione target: non e' piu' una proporzione fissa del diametro flangia. "
        "Inserendo un valore, lo spillo resta fisso."),
}
engine.PARAM_SPECS = [
    spec._replace(label=_LABELS[spec.key][0], tip=_LABELS[spec.key][1])
    if spec.key in _LABELS else spec
    for spec in engine.PARAM_SPECS
]
engine.SPEC_BY_KEY = {spec.key: spec for spec in engine.PARAM_SPECS}



class IntegratedApp(engine.CombinedApp):
    def __init__(self, root):
        super().__init__(root)
        root.title("2T Suite v15 - calcolo v13, fasature 1:1 e quote pistone")
        root.geometry("1560x980")
        root.minsize(1320, 820)
        self.tab3 = ttk.Frame(self.notebook)
        self.tab4 = ttk.Frame(self.notebook)
        self.notebook.add(self.tab3, text="3. Fasature 1:1")
        self.notebook.add(self.tab4, text="4. Quote pistone")
        self.fasature_panel = FasaturePanel(self.tab3, self.app1)
        self.piston_panel = PistonQuotaPanel(self.tab4, self.app1)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _on_tab_changed(self, _event=None):
        try:
            index = self.notebook.index(self.notebook.select())
        except tk.TclError:
            return
        if index == 2:
            self.fasature_panel.refresh()
        elif index == 3:
            self.piston_panel.refresh_engine_info()


def main():
    parser = argparse.ArgumentParser(
        description="Suite 2T con calcolo v13, sagome, fasature 1:1 e quote pistone")
    parser.add_argument("--calc", nargs="?", const="", metavar="PROGETTO.json",
                        help="Calcola senza GUI: esempio predefinito oppure parametri/progetto JSON")
    parser.add_argument("--json", action="store_true", help="Stampa il progetto JSON invece del report")
    args = parser.parse_args()
    if args.json and args.calc is None:
        parser.error("--json richiede --calc")
    if args.calc is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        try:
            params = dict(engine.DEFAULTS)
            if args.calc:
                with open(args.calc, encoding="utf-8-sig") as file:
                    payload = json.load(file)
                if not isinstance(payload, dict):
                    raise engine.InputError(
                        "Il file JSON deve contenere un oggetto di parametri o un progetto.")
                values = payload.get("parameters", payload)
                if not isinstance(values, dict):
                    raise engine.InputError("I parametri del progetto devono essere un oggetto JSON.")
                version = (payload.get("version", engine.DATA_VERSION)
                           if "parameters" in payload else engine.DATA_VERSION)
                if type(version) is not int or not 1 <= version <= engine.DATA_VERSION:
                    raise engine.InputError("Versione progetto non supportata.")
                params.update(engine.upgrade_params(values, version))
            data = engine.compute_exhaust(params)
        except (engine.InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            parser.exit(2, f"Errore: {error}\n")
        print(json.dumps(data, ensure_ascii=False, allow_nan=False) if args.json
              else engine.format_report(data))
        return
    if tk is None:
        parser.error("Tkinter non disponibile: usa --calc per il solo calcolo.")
    root = tk.Tk()
    app = IntegratedApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

"""motore_v19_perfect - calcolo scarico perfetto 2T (versione consolidata).

Motore fisico: exhaust_model.compute_exhaust (modello a onde acustiche con
integratore di marcia, raffreddamento gas-pareto-aria, orifizio pulsante per
lo spillo, sincronismo depressione/picco di ritorno). E' il nucleo piu'
completo e verificato delle versioni precedenti (v6-v18): al suo interno
gia' risolve in modo autoil verificato:
  - lunghezza accordata dal tempo di volo effettivo (non formula chiusa)
  - collettore sincronizzato con il ritorno della depressione al PMI
  - diffusore dal ritorno del controcono alla chiusura scarico
  - spillo iterato con il profilo termico reale lungo il tubo
  - taratura del raffreddamento con seconda sonda EGT (opzionale)
  - banda di utilizzo (solo sincronismo d'onda, non curva di potenza)

Questa versione aggiunge:
  - ponte con i progetti fasature (diagramma_fasature) per luci reali
  - export DXF della sezione d'onda per taglio/officina (se ezdxf installato)
  - export JSON/TXT/CSV del progetto
  - --validate: tabella di casi di riferimento per verifica scalare
  - GUI tkinter completa

Onesta': e' un modello 1D di prima approssimazione, non CFD. Le costanti
empiriche (WAVE_LAG, PULSE_AMP, preset di utilizzo, stima EGT) sono documentate
in exhaust_model e vanno tarate al banco. Nessun modello sostituisce la prova.

Uso:
  python motore_v19_perfect.py --calc --json            # esempio predefinito
  python motore_v19_perfect.py --calc params.json       # da file parametri/progetto
  python motore_v19_perfect.py --validate               # casi di riferimento
  python motore_v19_perfect.py                          # GUI
"""
import argparse
import json
import math
import os
import sys

import exhaust_model as em

VERSION = 19
ENGINE_NAME = "exhaust_model v%d (onde acustiche)" % em.DATA_VERSION

EXHAUST_TYPES = ("scarico", "booster", "ausiliario")


class InputError(ValueError):
    pass


# ---------------------------------------------------------------- fasature reali
def fasature_to_params(path, params):
    """Legge un progetto diagramma_fasature e ricava ed/tr_dur/ex_area equivalenti.

    Convenzione: si usa la durata massima delle luci di scarico (l'onda parte
    quando si scopre il punto piu' alto), la somma delle aree massime e la
    durata massima dei travasi. Il modello a onde tratta la luce come
    rettangolare equivalente: l'altezza deriva dalla cinematica del pistone.
    """
    import diagramma_fasature as fas

    proj = fas.compute_project(fas.load_project(path))
    cyl = proj["cilindro"]
    ex = [p for p in proj["luci"] if p["tipo"] in EXHAUST_TYPES]
    tr = [p for p in proj["luci"] if p["tipo"] == "travaso"]
    if not ex:
        raise InputError("Il progetto fasature non contiene una luce di scarico.")
    # area: proiezione sul piano della corda (quella che conta per il gas);
    # se assente si ripiega sull'area sviluppata sul cilindro
    def _area(p):
        return p.get("area_proiezione_mm2") or p.get("area_mm2") or 0.0

    primo = max(ex, key=lambda p: p["durata"])
    ed = primo["durata"]
    ex_area = sum(_area(p) for p in ex)
    # corda reale della luce piu' larga: la usa il modello per il controllo
    # del 70% alesaggio (su luce ovale l'area/altezza sottostima la corda)
    port_width = max((p.get("larghezza") or 0.0) for p in ex)
    tr_dur = max((p["durata"] for p in tr), default=None)
    # il cilindro del progetto fasature e' autoritario: cc coerente con
    # alesaggio x corsa, cosi' l'alesaggio derivato nel modello combacia
    cc_cyl = math.pi / 4.0 * cyl["alesaggio"] ** 2 * cyl["corsa"] / 1000.0
    out = dict(params)
    out["ex_dur"] = ed
    out["ex_area"] = ex_area
    if port_width > 0:
        out["port_width"] = port_width
    out["cc"] = cc_cyl
    out["stroke"] = cyl["corsa"]
    out["rod_len"] = cyl["biella"]
    if tr_dur is not None:
        out["tr_dur"] = tr_dur
    return out, {
        "ed": ed, "tr_dur": tr_dur, "ex_area": ex_area,
        "port_width": port_width or None,
        "h_port": cyl["corsa"] - primo["crown_top"],
        "avvisi": list(proj["avvisi"]),
        "n_luci_ex": len(ex), "n_luci_tr": len(tr),
        "cc": cc_cyl, "stroke": cyl["corsa"], "rod_len": cyl["biella"],
    }


# ---------------------------------------------------------------- calcolo
def compute(params, fasature_path=""):
    """Calcola l'espansione. Ritorna il progetto (dict) di exhaust_model."""
    params = dict(params)
    info_fas = None
    if fasature_path:
        params, info_fas = fasature_to_params(fasature_path, params)
    data = em.compute_exhaust(params)
    data["motore"] = {"versione": VERSION, "motore_calcolo": ENGINE_NAME,
                      "fasature": info_fas}
    return data


# ---------------------------------------------------------------- report
def format_report(data):
    txt = em.format_report(data)
    head = ("=== SCARICO 2T PERFETTO v%d - %s ===\n" % (VERSION, ENGINE_NAME))
    return head + txt


# ---------------------------------------------------------------- export
def export_json(data, path):
    payload = dict(data)
    payload["motore"] = data.get("motore")
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _atomic_write(path, text):
    dirn = os.path.dirname(os.path.abspath(path)) or "."
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=dirn, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def export_txt(data, path):
    txt = format_report(data)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(txt)
    return txt


def export_csv(data, path):
    import csv
    d = data["derived"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Sezione", "L_mm", "D_in_mm", "D_out_mm", "Angolo_lato_deg",
                    "T_in_C", "T_out_C", "Vel_suono_m_s"])
        for s in data["sections"]:
            w.writerow([s["name"], f"{s['len']:.2f}", f"{s['d1']:.2f}",
                        f"{s['d2']:.2f}", f"{s['angle']:.3f}",
                        f"{s['temp_in_c']:.1f}", f"{s['temp_out_c']:.1f}",
                        f"{s['sound_speed']:.1f}"])
        w.writerow([])
        w.writerow(["metrica", "valore"])
        for k in ("l_tuned", "l_build", "belly_d", "stinger_d", "pipe_dp",
                  "diff_angle", "baffle_angle", "volume_l", "volume_total_l",
                  "bore", "egt", "mdot_gs", "dr", "piston_speed"):
            if k in d:
                w.writerow([k, f"{d[k]:.4f}"])


def export_dxf(data, path):
    """Esporta il profilo interno dell'espansione (dalla flangia allo spillo)
    come disegno DXF quotato: contorno, asse, quote di sezione e tabella.
    Richiede ezdxf; senza, solleva InputError."""
    try:
        import ezdxf
    except ImportError:
        raise InputError("ezdxf non installato: DXF non disponibile "
                         "(pip install ezdxf).")
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    doc.layers.new("PROFILO")
    doc.layers.new("ASSE")
    doc.layers.new("QUOTE")
    doc.layers.new("TABELLA")

    # sezione di tubo: dal bordo flangia (inizio Header) alla fine stinger
    x = 0.0
    outline_top, outline_bot = [], []
    marks = []
    for s in data["sections"]:
        d1, d2, ln = s["d1"], s["d2"], s["len"]
        n = max(2, int(math.ceil(ln / 10.0)))
        for i in range(n + 1):
            f = i / n
            xx = x + ln * f
            dd = d1 + (d2 - d1) * f
            outline_top.append((xx, dd / 2.0))
            outline_bot.append((xx, -dd / 2.0))
        marks.append((x, s))
        x += ln
    pts = outline_top + outline_bot[::-1]
    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "PROFILO"})
    msp.add_line((0.0, 0.0), (x, 0.0), dxfattribs={"layer": "ASSE"})
    for xx, s in marks:
        if xx > 0:
            msp.add_line((xx, -s["d2"] / 2.0 - 4), (xx, s["d2"] / 2.0 + 4),
                         dxfattribs={"layer": "QUOTE"})
    # quote: larghezza = diametro in mezzeria di ogni sezione
    yq = -max(s["d2"] for s in data["sections"]) / 2.0 - 15.0
    xc = 0.0
    for s in data["sections"]:
        dmid = 0.5 * (s["d1"] + s["d2"])
        xm = xc + s["len"] / 2.0
        xc += s["len"]
        msp.add_line((xm, -dmid / 2.0), (xm, yq + 4), dxfattribs={"layer": "QUOTE"})
        msp.add_line((xm - 3, yq + 4), (xm + 3, yq + 4), dxfattribs={"layer": "QUOTE"})
        msp.add_text(f"Ø{dmid:.1f}", height=4.0,
                     dxfattribs={"layer": "TABELLA"}).set_placement((xm, yq))
    # tabella a destra
    tx = x + 25.0
    ty = 0.0
    hdr = ["Sezione", "L (mm)", "D_in", "D_out", "ang/lato", "T_in", "T_out"]
    rows = [hdr]
    xc = 0.0
    for s in data["sections"]:
        rows.append([s["name"], f"{s['len']:.1f}", f"{s['d1']:.1f}",
                     f"{s['d2']:.1f}", f"{s['angle']:.2f}",
                     f"{s['temp_in_c']:.0f}", f"{s['temp_out_c']:.0f}"])
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            msp.add_text(str(val), height=3.5, dxfattribs={"layer": "TABELLA"}
                         ).set_placement((tx + c * 28.0, ty - r * 6.0))
    d = data["derived"]
    note = (f"v{VERSION} - {data['project_name']} - L accordo {d['l_tuned']:.0f} mm "
            f"(pistone) / {d['l_build']:.0f} mm (flangia) - dp {d['pipe_dp']:.3f} bar")
    msp.add_text(note, height=5.0, dxfattribs={"layer": "TABELLA"}
                 ).set_placement((0.0, yq - 12.0))
    doc.saveas(path)


def _sviluppo_sezione(d1, d2, length, n=24):
    """Sviluppo piano di un tronco: (punti, larghezza_x, altezza_y).

    Cilindro (d1==d2): rettangolo L x circonferenza.
    Cono: settore circolare anulare con raggi R1/R2 (sviluppo del mantellino),
    apertura phi = pi*|d2-d1|/slant; la campata orizzontale e' l'arco
    (circonferenza), quella verticale lo svantaggio (slant - salto raggio)."""
    if abs(d2 - d1) < 1e-9:
        w = math.pi * d1
        return ([(0.0, 0.0), (length, 0.0), (length, w), (0.0, w)],
                length, w)
    dr = abs(d2 - d1) / 2.0
    slant = math.hypot(length, dr)
    r_small = slant * min(d1, d2) / abs(d2 - d1)
    r_large = slant * max(d1, d2) / abs(d2 - d1)
    phi = math.pi * abs(d2 - d1) / slant
    # settore con vertice in basso: punto(raggio, beta) = (rho*sin b, rho*cos b)
    # beta in [-phi/2, +phi/2]; normalizzato in [0,width]x[0,height]
    x_off = r_large * math.sin(phi / 2.0)
    y_off = r_small * math.cos(phi / 2.0)
    pts = []
    for i in range(n + 1):
        b = -phi / 2.0 + phi * i / n
        pts.append((r_large * math.sin(b) + x_off,
                    r_large * math.cos(b) - y_off))
    for i in range(n, -1, -1):
        b = -phi / 2.0 + phi * i / n
        pts.append((r_small * math.sin(b) + x_off,
                    r_small * math.cos(b) - y_off))
    width = 2.0 * r_large * math.sin(phi / 2.0)
    height = r_large * math.cos(phi / 2.0) - r_small * math.cos(phi / 2.0)
    return pts, width, height


def export_sviluppi(data, path):
    """Esporta gli sviluppi piano dei tronchi (lamiera per taglio) in DXF:
    cilindri come rettangoli L x circonferenza, coni come settori anulari.
    Ogni pezzo e' in fila con etichetta di sezione, quote e tabella."""
    try:
        import ezdxf
    except ImportError:
        raise InputError("ezdxf non installato: DXF non disponibile "
                         "(pip install ezdxf).")
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    doc.layers.new("SVILUPPO")
    doc.layers.new("QUOTE")
    doc.layers.new("TABELLA")

    x_cursor = 0.0
    gap = 20.0
    labels = []
    for s in data["sections"]:
        pts, w, h = _sviluppo_sezione(s["d1"], s["d2"], s["len"])
        poly = [(x_cursor + px, py) for px, py in pts]
        msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "SVILUPPO"})
        # quote orizzontale sotto il pezzo
        msp.add_line((x_cursor, -4), (x_cursor + w, -4),
                     dxfattribs={"layer": "QUOTE"})
        msp.add_line((x_cursor, -6), (x_cursor, -2),
                     dxfattribs={"layer": "QUOTE"})
        msp.add_line((x_cursor + w, -6), (x_cursor + w, -2),
                     dxfattribs={"layer": "QUOTE"})
        # etichetta
        msp.add_text(f"{s['name']}  L={s['len']:.0f}  "
                     f"Ø{s['d1']:.0f}->{s['d2']:.0f}", height=4.0,
                     dxfattribs={"layer": "TABELLA"}).set_placement(
            (x_cursor, h + 6.0))
        labels.append((s["name"], s["len"], s["d1"], s["d2"], w, h))
        x_cursor += w + gap
    # tabella in basso
    ty = -30.0
    for i, row in enumerate([("Sezione", "L", "D_in", "D_out",
                              "Sviluppo L", "Sviluppo H")] +
                            [(n, f"{l:.1f}", f"{a:.1f}", f"{b:.1f}",
                              f"{w:.1f}", f"{h:.1f}")
                             for n, l, a, b, w, h in labels]):
        txt = "   ".join(str(v) for v in row)
        msp.add_text(txt, height=3.5, dxfattribs={"layer": "TABELLA"}
                     ).set_placement((0.0, ty - i * 6.0))
    doc.saveas(path)


# ---------------------------------------------------------------- casi di riferimento
REFERENCE_CASES = {
    "TPR77_AM6": dict(cc=77, stroke=39.2, rod_len=85, comp_ratio=13.0,
                      ex_dur=194, tr_dur=128, ex_area=690, target_rpm=12500,
                      flange_d=28, int_duct=40, mode="Pista / Racing"),
    "AM6_95": dict(cc=95.6, stroke=45.0, rod_len=90, comp_ratio=13.0,
                   ex_dur=198, tr_dur=130, ex_area=908, target_rpm=13000,
                   flange_d=34, int_duct=40, mode="Pista / Racing"),
    "DR70": dict(cc=73.5, stroke=39.0, rod_len=85, comp_ratio=13.0,
                 ex_dur=186, tr_dur=127, ex_area=615, target_rpm=12500,
                 flange_d=28, int_duct=40, mode="Pista / Racing"),
    "Rotax122": dict(cc=124.8, stroke=54.5, rod_len=110, comp_ratio=13.5,
                     ex_dur=192, tr_dur=128, ex_area=1134, target_rpm=12500,
                     flange_d=36, int_duct=45, mode="Pista / Racing"),
    "125_fuyt": dict(cc=124.8, stroke=54.5, rod_len=110, comp_ratio=13.5,
                     ex_dur=192, tr_dur=122, ex_area=1100, target_rpm=12200,
                     flange_d=36, int_duct=45, mode="Pista / Racing"),
    "M50": dict(cc=50, stroke=40.0, rod_len=85, comp_ratio=13.0,
                ex_dur=190, tr_dur=125, ex_area=400, target_rpm=13000,
                flange_d=24, int_duct=35, mode="Pista / Racing"),
    "M250": dict(cc=250, stroke=60.0, rod_len=120, comp_ratio=13.0,
                 ex_dur=200, tr_dur=135, ex_area=1600, target_rpm=10000,
                 flange_d=45, int_duct=55, mode="Pista / Racing"),
}


def validate():
    """Esegue i casi di riferimento e stampa una tabella di coerenza scalare."""
    print(f"{'caso':<10} {'Lacc':>6} {'Lflang':>7} {'pancia':>7} {'spillo':>7} "
          f"{'dp':>6} {'diffA':>6} {'bafA':>6} {'VxVd':>5} {'warn':>4}")
    for name, params in REFERENCE_CASES.items():
        p = dict(em.DEFAULTS)
        p.update(params)
        try:
            data = em.compute_exhaust(p)
        except em.InputError as e:
            print(f"{name:<10} FALLITO: {e}")
            continue
        d = data["derived"]
        nw = sum(1 for lv, _ in data["warnings"] if lv == "warn")
        print(f"{name:<10} {d['l_tuned']:6.0f} {d['l_build']:7.0f} "
              f"{d['belly_d']:7.1f} {d['stinger_d']:7.1f} {d['pipe_dp']:6.3f} "
              f"{d['diff_angle']:6.1f} {d['baffle_angle']:6.1f} "
              f"{d['volume_ratio']:5.0f} {nw:4d}")
    print("\nNota: Lacc = pistone->riflessione controcono; Lflang = flangia->idem. "
          "Confronta con Bell/Jennings: L(mm)=Ed*42545/rpm al centro controcono, "
          "pancia ~2.5x Ø luce, spillo ~12x il suo Ø.")


# ---------------------------------------------------------------- GUI
def build_gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title(f"Scarico 2T Perfetto v{VERSION} - onde acustiche ({ENGINE_NAME})")
    root.geometry("1500x900")

    params_vars = {}
    data = {"result": None}

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)

    # ---- scheda motore: campi generati da PARAM_SPECS ----
    tab_m = ttk.Frame(nb)
    nb.add(tab_m, text="1. Motore")
    canvas = tk.Canvas(tab_m)
    vsb = ttk.Scrollbar(tab_m, orient="vertical", command=canvas.yview)
    frame = ttk.Frame(canvas)
    frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.create_window((0, 0), window=frame, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    row_i = 0
    for group, gname in em.GROUPS:
        ttk.Label(frame, text=gname, font=("", 10, "bold")).grid(
            row=row_i, column=0, columnspan=3, sticky="w", pady=(8, 2))
        row_i += 1
        for spec in em.PARAM_SPECS:
            if spec.group != group:
                continue
            ttk.Label(frame, text=spec.label, width=30, anchor="w").grid(
                row=row_i, column=0, sticky="w")
            if spec.kind == "combo":
                var = tk.StringVar(value=str(em.DEFAULTS[spec.key]))
                ttk.Combobox(frame, textvariable=var, values=list(spec.choices),
                             state="readonly", width=28).grid(
                    row=row_i, column=1, sticky="w")
            else:
                var = tk.StringVar(value=str(em.DEFAULTS[spec.key]))
                ttk.Entry(frame, textvariable=var, width=30).grid(
                    row=row_i, column=1, sticky="w")
            ttk.Label(frame, text=spec.tip, foreground="#666",
                      wraplength=420, justify="left").grid(
                row=row_i, column=2, sticky="w", padx=4)
            params_vars[spec.key] = var
            row_i += 1

    fas_var = tk.StringVar(value="")
    ttk.Button(frame, text="Carica progetto fasature JSON (sovrascrive Ed/Tr/Area)",
               command=lambda: _load_fas()).grid(row=row_i, column=0,
                                                columnspan=3, sticky="w", pady=6)
    row_i += 1
    ttk.Button(frame, text="CALCOLA", command=lambda: _compute()).grid(
        row=row_i, column=0, columnspan=3, pady=10)

    def _load_fas():
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not path:
            return
        fas_var.set(path)
        try:
            probe = {k: params_vars[k].get() for k in
                     ("stroke", "rod_len", "cc") if params_vars[k].get()}
            _, info = fasature_to_params(path, probe)
            for key, val in (("ex_dur", info["ed"]), ("ex_area", info["ex_area"]),
                             ("tr_dur", info["tr_dur"]), ("cc", info["cc"]),
                             ("stroke", info["stroke"]), ("rod_len", info["rod_len"]),
                             ("port_width", info.get("port_width"))):
                if val is not None and key in params_vars:
                    params_vars[key].set(f"{val:.1f}")
            messagebox.showinfo("Fasature",
                                f"Caricato: Ed={info['ed']:.0f}°, "
                                f"Tr={info['tr_dur'] or 0:.0f}°, "
                                f"Area={info['ex_area']:.0f} mm², "
                                f"{info['n_luci_ex']} luci scarico")
        except Exception as e:
            messagebox.showerror("Fasature", str(e))

    def _params():
        out = {}
        for key, var in params_vars.items():
            raw = var.get().strip()
            if raw == "":
                continue
            try:
                out[key] = float(raw.replace(",", "."))
            except ValueError:
                out[key] = raw
        return out

    def _compute():
        try:
            # il calcolo legge solo i campi: il JSON fasature ha solo
            # riempito le caselle al caricamento, non deve ri-sovrascrivere
            data["result"] = compute(_params())
        except (em.InputError, InputError, ValueError) as e:
            messagebox.showerror("Errore di calcolo", str(e))
            return
        _refresh()

    # ---- scheda sezioni ----
    tab_s = ttk.Frame(nb)
    nb.add(tab_s, text="2. Sezioni")
    tree = ttk.Treeview(tab_s, columns=("L", "din", "dout", "ang", "Tin", "Tout"),
                        show="headings")
    for c, t in (("L", "Lunghezza mm"), ("din", "D in"), ("dout", "D out"),
                 ("ang", "ang/lato"), ("Tin", "T in °C"), ("Tout", "T out °C")):
        tree.heading(c, text=t)
        tree.column(c, width=90, anchor="center")
    tree.pack(fill="both", expand=True)

    # ---- scheda avvisi/report ----
    tab_r = ttk.Frame(nb)
    nb.add(tab_r, text="3. Report")
    txt = tk.Text(tab_r, wrap="none", font=("Consolas", 9))
    txt.pack(fill="both", expand=True)
    bar = ttk.Frame(tab_r)
    bar.pack(fill="x")

    def _export_json():
        if not data["result"]:
            return
        p = filedialog.asksaveasfilename(defaultextension=".json")
        if p:
            export_json(data["result"], p)

    def _export_txt():
        if not data["result"]:
            return
        p = filedialog.asksaveasfilename(defaultextension=".txt")
        if p:
            export_txt(data["result"], p)

    def _export_csv():
        if not data["result"]:
            return
        p = filedialog.asksaveasfilename(defaultextension=".csv")
        if p:
            export_csv(data["result"], p)

    def _export_dxf():
        if not data["result"]:
            return
        p = filedialog.asksaveasfilename(defaultextension=".dxf")
        if p:
            try:
                export_dxf(data["result"], p)
            except InputError as e:
                messagebox.showerror("DXF", str(e))

    def _export_sviluppi():
        if not data["result"]:
            return
        p = filedialog.asksaveasfilename(defaultextension=".dxf")
        if p:
            try:
                export_sviluppi(data["result"], p)
            except InputError as e:
                messagebox.showerror("DXF", str(e))

    for lab, fn in (("JSON", _export_json), ("TXT", _export_txt),
                    ("CSV", _export_csv), ("DXF", _export_dxf),
                    ("SVILUPPI", _export_sviluppi)):
        ttk.Button(bar, text=lab, command=fn).pack(side="left", padx=2, pady=2)

    # ---- scheda profilo ----
    tab_p = ttk.Frame(nb)
    nb.add(tab_p, text="4. Profilo")
    canvas_p = tk.Canvas(tab_p, bg="white")
    canvas_p.pack(fill="both", expand=True)

    def _refresh():
        res = data["result"]
        if not res:
            return
        tree.delete(*tree.get_children())
        for s in res["sections"]:
            tree.insert("", "end", values=(f"{s['len']:.1f}", f"{s['d1']:.1f}",
                                          f"{s['d2']:.1f}", f"{s['angle']:.2f}",
                                          f"{s['temp_in_c']:.0f}",
                                          f"{s['temp_out_c']:.0f}"))
        txt.delete("1.0", "end")
        txt.insert("1.0", format_report(res))
        _draw()

    def _draw():
        res = data["result"]
        canvas_p.delete("all")
        if not res:
            return
        W = canvas_p.winfo_width() or 800
        H = canvas_p.winfo_height() or 300
        secs = res["sections"]
        L = sum(s["len"] for s in secs)
        D = max(s["d2"] for s in secs)
        s = min(W * 0.92 / L, H * 0.8 / D)
        x0, cy = W * 0.04, H / 2
        pts = []
        x = 0.0
        top, bot = [], []
        for sec in secs:
            n = max(2, int(sec["len"] / 8))
            for i in range(n + 1):
                f = i / n
                xx = x0 + (x + sec["len"] * f) * s
                dd = (sec["d1"] + (sec["d2"] - sec["d1"]) * f) / 2 * s
                top.append((xx, cy - dd))
                bot.append((xx, cy + dd))
            x += sec["len"]
        poly = top + bot[::-1]
        canvas_p.create_polygon([v for p in poly for v in p],
                                fill="#E8EEF6", outline="#1F2933")
        canvas_p.create_line(x0, cy, x0 + L * s, cy, dash=(4, 3), fill="#6B7280")
        canvas_p.create_text(x0, 10, anchor="w",
                             text=f"scala 1:1  L={L:.0f} mm  Ømax={D:.1f} mm  "
                                  f"(quote: L dal flangia)")

    nb.bind("<<NotebookTabChanged>>", lambda e: _draw())
    root.mainloop()


# ---------------------------------------------------------------- CLI
def _build_parser():
    ap = argparse.ArgumentParser(
        description="Scarico 2T perfetto v%d: modello a onde acustiche "
                    "(exhaust_model) + fasature reali + export DXF." % VERSION)
    ap.add_argument("--calc", nargs="?", const="", metavar="PROGETTO.json",
                    help="calcola senza GUI: params JSON oppure progetto v9")
    ap.add_argument("--json", action="store_true", help="stampa JSON su stdout")
    ap.add_argument("--fasature", default="",
                    help="progetto fasature JSON (diagramma_fasature): "
                         "sovrascrive Ed, Tr e area luce")
    ap.add_argument("--validate", action="store_true",
                    help="tabella di coerenza sui casi di riferimento")
    ap.add_argument("--out", default="", help="prefisso export (.json/.txt/.csv/.dxf)")
    return ap


def _load_params(path):
    with open(path, encoding="utf-8-sig") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        raise InputError("Il file JSON deve contenere un oggetto.")
    # formato progetto exhaust_model: ha 'parameters'
    if "parameters" in payload and isinstance(payload["parameters"], dict):
        version = payload.get("version", em.DATA_VERSION)
        if type(version) is not int or version > em.DATA_VERSION:
            raise InputError("Versione progetto non supportata.")
        return em.upgrade_params(payload["parameters"], version)
    return payload


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = _build_parser().parse_args(argv)
    if args.validate:
        validate()
        return 0
    if args.calc is None:
        return build_gui()
    try:
        if args.calc:
            params = _load_params(args.calc)
        else:
            params = dict(em.DEFAULTS)
            params.update(dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194,
                               tr_dur=128, ex_area=690, target_rpm=12500,
                               flange_d=28, int_duct=40,
                               mode="Pista / Racing"))
        data = compute(params, args.fasature)
    except (em.InputError, InputError, OSError, UnicodeDecodeError,
            json.JSONDecodeError) as e:
        print(f"Errore: {e}", file=sys.stderr)
        return 2
    if args.out:
        export_json(data, args.out + ".json")
        export_txt(data, args.out + ".txt")
        export_csv(data, args.out + ".csv")
        try:
            export_dxf(data, args.out + ".dxf")
        except InputError:
            pass
        try:
            export_sviluppi(data, args.out + "_sviluppi.dxf")
        except InputError:
            pass
    if args.json:
        print(json.dumps(data, ensure_ascii=False, allow_nan=False))
    else:
        print(format_report(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

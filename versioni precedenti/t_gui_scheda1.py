"""Verifica nativa della scheda 1 con motore a cascata e mappa fasature."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tkinter as tk
from tkinter import ttk
from PIL import ImageGrab

import interfaccia_scheda1 as ui

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gui_scheda1_cascata")


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def grab(root, name):
    root.lift()
    root.attributes("-topmost", True)
    root.focus_force()
    root.update()
    time.sleep(0.4)
    root.update()
    x, y = root.winfo_rootx(), root.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height())).save(
        os.path.join(OUT, name))
    root.attributes("-topmost", False)


def main():
    os.makedirs(OUT, exist_ok=True)
    for name in ("master_v13_chiarezza_quote", "motore_v16_onde", "master_v16_onde", "exhaust_model"):
        check(name not in sys.modules, f"importato motore scarico: {name}")

    root = tk.Tk()
    root.title("2T Suite - Scheda 1: Calcolo espansione (motore a cascata)")
    root.geometry("1560x980")
    ui.setup_styles(root)
    nb = ttk.Notebook(root)
    nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
    tab = ttk.Frame(nb)
    nb.add(tab, text="1. Calcolo espansione")
    app = ui.SchedaEspansioneUI(tab)
    root.update()

    # senza mappa il calcolo deve rifiutare (passo 2 obbligatorio)
    app.on_calculate_pressed()
    check(app.calculated_data is None, "ha calcolato senza mappa")
    check("Passo 2 obbligatorio" in app.txt_checks.get("1.0", "end"), "manca avviso mappa obbligatoria")

    # mappa seminata dai campi, poi calcolo
    app.mappa = ui.build_map_from_params(app._params())
    app.on_calculate_pressed()
    check(app.calculated_data is not None, "calcolo con mappa fallito")
    r = app.calculated_data["results"]
    check(app.kpi["tuned"].cget("text").endswith("mm"), "KPI tuned vuoto")
    check(len(app.tree.get_children()) == 5, "tabella sezioni non popolata")
    check(len(app.cv_profile.find_all()) > 5, "profilo non disegnato")
    check(len(app.cv_timing.find_all()) > 5, "diagramma fase non disegnato")
    check("Time-area" in app.txt_summary.get("1.0", "end"), "report vuoto")
    check(str(app.btn_export["state"]) == "normal", "export non abilitato")
    check(r["n_transfers"] == 2, "numero travasi dalla mappa errato")
    grab(root, "01_scheda1_calcolata.png")
    inner_nb = app.cv_timing.master.master
    inner_nb.select(1)
    grab(root, "03_diagramma_fase.png")
    inner_nb.select(0)

    # editor fasature esistente: si apre e fornisce la mappa al motore
    app.open_map_editor()
    root.update()
    check(app.editor is not None, "editor fasature non aperto")
    editor_map = app.editor._project_data()
    check("luci" in editor_map and "cilindro" in editor_map, "editor non fornisce il progetto")
    app.on_calculate_pressed()
    check(app.calculated_data is not None, "calcolo con mappa da editor fallito")
    grab(root, "02_scheda1_con_editor.png")
    app.editor.root.destroy()
    app.editor = None

    # ricarica progetto roundtrip
    import json
    path = os.path.join(OUT, "progetto_scheda1.json")
    payload = dict(app.calculated_data)
    payload["mappa"] = app.mappa
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    app.mappa = None
    app.calculated_data = None
    with open(path, encoding="utf-8") as handle:
        loaded = json.load(handle)
    for key, var in app.vars.items():
        if key in loaded["parameters"]:
            var.set(str(loaded["parameters"][key]))
    app.mappa = loaded["mappa"]
    app.on_calculate_pressed()
    check(app.calculated_data is not None, "ricarica progetto fallita")

    for name in ("master_v13_chiarezza_quote", "motore_v16_onde", "master_v16_onde", "exhaust_model"):
        check(name not in sys.modules, f"importato motore scarico dopo l'uso: {name}")
    root.destroy()
    print("GUI scheda 1 cascata: mappa obbligatoria, editor, calcolo, export, ricarica: OK")
    print("Artifacts:", OUT)


if __name__ == "__main__":
    main()

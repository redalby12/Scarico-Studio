"""
2T Suite v16 - motore di calcolo a onde acustiche.

Stessa struttura grafica e funzionale della v15:
  1. calcolo espansione (motore_v16_onde.py: cascata fisica a onde)
  2. sviluppo sagome coni ed esportazione
  3. fasature 1:1 (master_v14_integrato.py)
  4. quote pistone (master_v14_integrato.py)

La v13 e la v15 restano intatte: questa suite sostituisce solo le funzioni di
calcolo e le specifiche dei campi nella GUI, lasciando intatti schede, sagome,
fasature, quote pistone, salvataggi ed export.

Avvio:            python master_v16_onde.py
Solo calcolo:     python master_v16_onde.py --calc [progetto.json] [--json]

Richiede nella stessa cartella motore_v16_onde.py, master_v13_chiarezza_quote.py,
master_v14_integrato.py, master.py, exhaust_model.py e diagramma_fasature.py.
"""
import argparse
import json
import sys

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = ttk = None

import master_v13_chiarezza_quote as engine
import motore_v16_onde as v16
from master_v14_integrato import FasaturePanel, PistonQuotaPanel

# La GUI della v13 legge queste funzioni e queste specifiche a livello di modulo:
# vengono sostituite prima di costruire le schede.
engine.compute_exhaust = v16.compute_exhaust
engine.format_report = v16.format_report
engine.PARAM_SPECS = v16.PARAM_SPECS
engine.SPEC_BY_KEY = v16.SPEC_BY_KEY
engine.DEFAULTS = v16.DEFAULTS


class IntegratedApp(engine.CombinedApp):
    def __init__(self, root):
        super().__init__(root)
        root.title("2T Suite v16 - motore a onde, fasature 1:1 e quote pistone")
        root.geometry("1560x980")
        root.minsize(1320, 820)
        self.tab3 = ttk.Frame(self.notebook)
        self.tab4 = ttk.Frame(self.notebook)
        self.notebook.add(self.tab3, text="3. Fasature 1:1")
        self.notebook.add(self.tab4, text="4. Quote pistone")
        self.fasature_panel = FasaturePanel(self.tab3, self.app1)
        self.piston_panel = PistonQuotaPanel(self.tab4, self.app1)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._loading = False
        self._last_mode = self.app1.vars["mode"].get()
        self.app1.vars["mode"].trace_add("write", self._on_mode_changed)

        # La didascalia della v13 stampa la frazione senza x100: -4,8% diventa
        # "-0,0%". Qui si corregge solo nella suite v16, senza toccare la v13.
        refresh_outputs = self.app1._refresh_outputs

        def refresh_with_bell():
            refresh_outputs()
            data = self.app1.calculated_data
            if not data:
                return
            x = data["derived"]
            if x.get("l_bell_refl"):
                self.app1.kpi_caption["tuned"].config(
                    text=(f"Pistone -> baricentro di riflessione controcono; Bell "
                          f"{x['l_bell_refl']:.0f} mm "
                          f"({(x['l_tuned'] / x['l_bell_refl'] - 1.0) * 100.0:+.1f}%), "
                          f"regola 510 m/s {x['l_jennings']:.0f} mm"))

        self.app1._refresh_outputs = refresh_with_bell

        # Durante caricamento e ripristino i campi vengono scritti in blocco:
        # il regime nominale non deve sovrascrivere il target del progetto.
        apply_params = self.app1._apply_params

        def guarded_apply(params, fill_defaults=False, version=engine.DATA_VERSION):
            self._loading = True
            try:
                apply_params(params, fill_defaults, version)
            finally:
                self._loading = False
                self._last_mode = self.app1.vars["mode"].get()

        self.app1._apply_params = guarded_apply

    def _on_tab_changed(self, _event=None):
        try:
            index = self.notebook.index(self.notebook.select())
        except tk.TclError:
            return
        if index == 2:
            self.fasature_panel.refresh()
        elif index == 3:
            self.piston_panel.refresh_engine_info()

    def _on_mode_changed(self, *_args):
        if self._loading:
            return
        mode = self.app1.vars["mode"].get()
        previous = self._last_mode
        self._last_mode = mode
        nominal = v16.nominal_rpm(mode)
        old_nominal = v16.nominal_rpm(previous) if previous else None
        if nominal is None:
            return
        raw = self.app1.vars["target_rpm"].get().strip().replace(",", ".")
        try:
            value = float(raw)
        except ValueError:
            value = None
        if value is None or (old_nominal is not None and abs(value - old_nominal) < 0.5):
            self.app1.vars["target_rpm"].set(f"{nominal:.0f}")


def main():
    parser = argparse.ArgumentParser(
        description="Suite 2T v16 a onde: calcolo, sagome, fasature 1:1 e quote pistone")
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
            params = dict(v16.DEFAULTS)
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
            data = v16.compute_exhaust(params)
        except (engine.InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            parser.exit(2, f"Errore: {error}\n")
        print(json.dumps(data, ensure_ascii=False, allow_nan=False) if args.json
              else v16.format_report(data))
        return
    if tk is None:
        parser.error("Tkinter non disponibile: usa --calc per il solo calcolo.")
    root = tk.Tk()
    app = IntegratedApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

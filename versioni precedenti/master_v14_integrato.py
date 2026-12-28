"""
2T Suite - applicazione unica:
  1. calcolo espansione (motore exhaust_model v9)
  2. sviluppo sagome coni ed esportazione
  3. fasature 1:1 (diagramma_fasature.py)
  4. quote pistone (cinematica e controllo fasi)

Avvio:            python master_v14_integrato.py
Solo calcolo:     python master_v14_integrato.py --calc [progetto.json] [--json]

Richiede nella stessa cartella exhaust_model.py, master.py e diagramma_fasature.py.
"""
import argparse
import json
import math
import sys

try:
    import tkinter as tk
    from tkinter import ttk, messagebox
except ImportError:
    tk = ttk = messagebox = None

import master
from exhaust_model import (
    DATA_VERSION, DEFAULTS, InputError, compute_exhaust, format_report,
    piston_x, upgrade_params,
)


# ---------------------------------------------------------------- quote e fasi
def _crown_height_for_duration(duration, stroke, rod):
    return piston_x((360.0 - duration) / 2.0, stroke, rod)


def solve_angles_for_quota(quota, stroke, rod):
    """Angoli in gradi dopo il PMS in cui il cielo del pistone e' alla quota data."""
    values = (quota, stroke, rod)
    if not all(math.isfinite(value) for value in values):
        raise InputError("Le quote devono essere numeri finiti.")
    if stroke <= 0.0:
        raise InputError("La corsa deve essere positiva.")
    if rod <= stroke / 2.0:
        raise InputError("La biella deve essere maggiore di mezza corsa.")
    if quota < -1e-9 or quota > stroke + 1e-9:
        raise InputError(f"La quota deve stare tra 0 e {stroke:.2f} mm.")
    quota = min(max(quota, 0.0), stroke)
    if quota <= 1e-12:
        return [0.0]
    if quota >= stroke - 1e-12:
        return [180.0]
    lo, hi = 0.0, 180.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if piston_x(mid, stroke, rod) < quota:
            lo = mid
        else:
            hi = mid
    angle = (lo + hi) / 2.0
    return [angle, 360.0 - angle]


def timing_for_depth(depth, stroke, rod):
    """(apertura, chiusura, durata) in gradi per un bordo a 'depth' mm sotto il cielo."""
    if depth <= 1e-12:
        return 0.0, 360.0, 360.0
    if depth >= stroke - 1e-12:
        return 180.0, 180.0, 0.0
    opening = solve_angles_for_quota(depth, stroke, rod)[0]
    return opening, 360.0 - opening, 360.0 - 2.0 * opening


def engine_project_from(data):
    """Progetto fasature coerente con le quote del calcolo espansione (o None)."""
    if not isinstance(data, dict) or "parameters" not in data or "derived" not in data:
        return None
    params, derived = data["parameters"], data["derived"]
    try:
        stroke = float(params["stroke"])
        rod = float(params["rod_len"])
        bore = float(derived["bore"])
        ex_dur = float(params["ex_dur"])
        tr_dur = float(params["tr_dur"])
        ex_area = float(params["ex_area"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (stroke, rod, bore, ex_dur, tr_dur, ex_area)):
        return None
    if stroke <= 0.0 or rod <= stroke / 2.0 or bore <= 0.0 or ex_area <= 0.0:
        return None
    if not 0.0 < ex_dur < 360.0 or not 0.0 < tr_dur < 360.0:
        return None

    ex_top = _crown_height_for_duration(ex_dur, stroke, rod)
    ex_height = stroke - ex_top
    tr_top = _crown_height_for_duration(tr_dur, stroke, rod)
    tr_height = stroke - tr_top
    if ex_height <= 1e-6 or tr_height <= 1e-6:
        return None

    # L'editor misura l'area sullo sviluppo (arco x altezza), il calcolo espansione
    # tratta l'area come corda x altezza: converto la larghezza in corda.
    radius = bore / 2.0
    ex_arc = ex_area / ex_height
    if ex_arc >= math.pi * radius:
        ex_width = 0.999 * bore
    else:
        ex_width = max(0.5, 2.0 * radius * math.sin(ex_arc / (2.0 * radius)))
    tr_width = max(0.5, min(0.225 * bore, 0.98 * bore))
    tr_r_sup = max(0.0, min(2.0, 0.20 * tr_width, 0.25 * tr_height))
    tr_r_inf = max(0.0, min(1.5, 0.20 * tr_width, 0.20 * tr_height))

    def port(name, kind, angle, duration, width, height, r_sup, r_inf):
        return dict(
            nome=name, tipo=kind, angolo=angle, durata=duration,
            larghezza=width, larghezza_inf=width, spostamento_inf=0.0,
            altezza=height, finestre=1, traversino=0.0,
            raggio_sup=r_sup, raggio_inf=r_inf, tetto="piatto", sagitta=0.0,
        )

    luci = [
        port("Scarico", "scarico", 0.0, ex_dur, ex_width, ex_height, 0.0, 0.0),
        port("Travaso DX", "travaso", 110.0, tr_dur, tr_width, tr_height, tr_r_sup, tr_r_inf),
        port("Travaso SX", "travaso", -110.0, tr_dur, tr_width, tr_height, tr_r_sup, tr_r_inf),
    ]
    return dict(
        cilindro=dict(alesaggio=bore, corsa=stroke, biella=rod, piano_cielo=0.8),
        luci=luci,
    )


# ---------------------------------------------------------------- scheda 3
class FasaturePanel:
    def __init__(self, parent, app1):
        self.app1 = app1
        self.editor = None
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)
        self.info_labels = {}
        self._build()
        self.refresh()

    def _build(self):
        ttk.Label(self.frame, text="Fasature 1:1 - sagoma obiettivo da avvolgere sul cilindro",
                  style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            self.frame,
            text="L'editor usa le stesse quote di alesaggio, corsa e biella del calcolo espansione. "
                 "Disegna la forma delle luci, controlla le fasi e stampa PDF 1:1, DXF o salva il progetto JSON.",
            style="Info.TLabel", wraplength=1100, justify="left",
        ).pack(anchor="w", pady=(2, 8))

        quote = ttk.LabelFrame(self.frame, text=" Quote del motore attuale ",
                               style="Section.TLabelframe")
        quote.pack(fill=tk.X, pady=(0, 8))
        grid = ttk.Frame(quote)
        grid.pack(fill=tk.X, padx=4, pady=4)
        rows = [
            ("alesaggio", "Alesaggio"),
            ("corsa", "Corsa"),
            ("biella", "Biella"),
            ("fasi", "Fasi progetto"),
            ("bordo", "Bordo alto scarico"),
            ("scoperta", "Altezza max scoperta al PMI"),
            ("larghezza", "Larghezza equivalente scarico"),
            ("area", "Area scarico"),
        ]
        for index, (key, label) in enumerate(rows):
            row, pair = divmod(index, 2)
            column = pair * 2
            ttk.Label(grid, text=label + ":").grid(row=row, column=column, sticky="w", padx=(4, 6), pady=3)
            value = ttk.Label(grid, text="-", font=("Segoe UI", 10, "bold"), foreground=master.ACCENT)
            value.grid(row=row, column=column + 1, sticky="w", padx=(0, 36), pady=3)
            self.info_labels[key] = value

        actions = ttk.Frame(self.frame)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(actions, text="Apri editor fasature 1:1", style="Primary.TButton",
                   command=self.open_editor).pack(side=tk.LEFT)
        self.btn_reload = ttk.Button(actions, text="Ricarica dalle quote del motore",
                                     command=self.reload_from_engine)
        self.btn_reload.pack(side=tk.LEFT, padx=8)
        self.status_var = tk.StringVar(value="")
        ttk.Label(self.frame, textvariable=self.status_var, style="Info.TLabel",
                  wraplength=1100, justify="left").pack(anchor="w")

        helpbox = ttk.LabelFrame(self.frame, text=" Come si usa ", style="Section.TLabelframe")
        helpbox.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        ttk.Label(
            helpbox,
            text=(
                "1. Apri l'editor: il progetto parte dalle quote del motore (scarico e travasi).\n"
                "2. Modella le luci nella scheda 'Sagoma 1:1' e controlla la legge di apertura.\n"
                "3. Esporta PDF 1:1 per la dima da avvolgere, DXF per il CAD o JSON per conservare il progetto.\n"
                "Se cambi il motore nella scheda 1, usa 'Ricarica dalle quote del motore' per riallineare le fasi.\n\n"
                "La 'larghezza equivalente' e' area divisa per altezza; la 'corda' e' la larghezza lineare "
                "sul cilindro e risulta minore a parita' di area.\n"
                "I travasi partono da una forma indicativa (22.5% dell'alesaggio a +/-110 gradi): "
                "nell'editor vanno inserite le misure reali del cilindro."
            ),
            justify="left", wraplength=1050,
        ).pack(anchor="w", padx=6, pady=6)

    def refresh(self):
        data = getattr(self.app1, "calculated_data", None)
        if not data:
            for label in self.info_labels.values():
                label.config(text="-")
            self.status_var.set("Nessun calcolo valido: l'editor si apre con il progetto di esempio.")
            self.btn_reload.state(["disabled"])
            return
        params, derived = data["parameters"], data["derived"]
        bore = float(derived["bore"])
        radius = bore / 2.0
        arc_width = float(derived["port_width"])
        chord = (0.999 * bore if arc_width >= math.pi * radius
                 else 2.0 * radius * math.sin(arc_width / (2.0 * radius)))
        values = {
            "alesaggio": f"{derived['bore']:.1f} mm",
            "corsa": f"{float(params['stroke']):.2f} mm",
            "biella": f"{float(params['rod_len']):.1f} mm",
            "fasi": f"Scarico {float(params['ex_dur']):.0f} gradi - Travasi {float(params['tr_dur']):.0f} gradi",
            "bordo": f"{derived['x_eo']:.2f} mm dal cielo",
            "scoperta": f"{derived['port_height']:.2f} mm",
            "larghezza": (f"{arc_width:.2f} mm eq. (area/altezza) - corda {chord:.2f} mm "
                          f"({chord / bore * 100:.0f}% del diametro)"),
            "area": f"{float(params['ex_area']):.0f} mm2",
        }
        for key, text in values.items():
            self.info_labels[key].config(text=text)
        self.btn_reload.state(["!disabled"])
        note = "Quote allineate al progetto di espansione."
        if chord >= 0.999 * bore:
            note += (" La luce e' molto larga: nell'editor la corda viene limitata al diametro, "
                     "quindi l'area sara' minore.")
        self.status_var.set(note)

    def _engine_project(self):
        data = getattr(self.app1, "calculated_data", None)
        try:
            return engine_project_from(data)
        except Exception:
            return None

    def open_editor(self):
        if tk is None:
            return
        if self.editor is not None:
            try:
                if self.editor.root.winfo_exists():
                    self.editor.root.deiconify()
                    self.editor.root.lift()
                    self.editor.root.focus_force()
                    return
            except tk.TclError:
                pass
            self.editor = None
        try:
            import diagramma_fasature as fasature
        except Exception as error:
            messagebox.showerror("Editor fasature", f"Non riesco a caricare diagramma_fasature.py:\n{error}")
            return
        top = tk.Toplevel(self.frame)
        top.transient(self.frame.winfo_toplevel())
        project = self._engine_project()
        try:
            self.editor = fasature.FasatureApp(top, project=project)
        except Exception as error:
            top.destroy()
            self.editor = None
            messagebox.showerror("Editor fasature", f"Impossibile aprire l'editor:\n{error}")
            return
        if project is None:
            self.status_var.set("Editor aperto con il progetto di esempio: manca un calcolo valido del motore.")

    def reload_from_engine(self):
        data = getattr(self.app1, "calculated_data", None)
        if not data:
            messagebox.showinfo("Quote motore", "Prima calcola l'espansione nella scheda 1.")
            return
        project = self._engine_project()
        if project is None:
            messagebox.showerror("Quote motore", "Le quote del motore non sono utilizzabili per le fasature.")
            return
        if self.editor is None:
            self.open_editor()
            return
        try:
            if not self.editor.root.winfo_exists():
                self.editor = None
                self.open_editor()
                return
        except tk.TclError:
            self.editor = None
            self.open_editor()
            return
        try:
            if not self.editor._confirm_discard():
                return
            if not self.editor._set_project(project):
                raise InputError("Il progetto generato non e' valido.")
            self.editor._dirty = False
            self.editor._set_status("Quote del motore caricate: scarico e travasi riallineati.", "ok")
            self.editor.root.deiconify()
            self.editor.root.lift()
            self.editor.root.focus_force()
        except Exception as error:
            messagebox.showerror("Quote motore", f"Non riesco a ricaricare le quote:\n{error}")


# ---------------------------------------------------------------- scheda 4
class PistonQuotaPanel:
    def __init__(self, parent, app1):
        self.app1 = app1
        self._bore = 0.0
        self._engine_ex_dur = 0.0
        self._engine_tr_dur = 0.0
        self._tr_depth = 0.0
        self._updating = False
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)

        self.stroke_var = tk.StringVar(value="39.20")
        self.rod_var = tk.StringVar(value="85.0")
        self.angle_var = tk.StringVar(value="0.0")
        self.quota_var = tk.StringVar(value="0.0")
        self.port_var = tk.StringVar(value="19.47")
        self.current_var = tk.StringVar(value="")
        self.result_var = tk.StringVar(value="")
        self.timing_var = tk.StringVar(value="")
        self.engine_var = tk.StringVar(value="")

        self._build()
        self.sync_from_engine()

    def _build(self):
        ttk.Label(self.frame, text="Quote pistone - controllo di alesaggio, corsa e fasi",
                  style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            self.frame,
            text="Cinematica esatta biella-manovella. La quota e' misurata dal cielo del pistone al PMS; "
                 "le fasi sono gli angoli in cui il cielo scopre il bordo alto della luce.",
            style="Info.TLabel", wraplength=1100, justify="left",
        ).pack(anchor="w", pady=(2, 8))

        body = ttk.Frame(self.frame)
        body.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(body, width=350)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        left.pack_propagate(False)

        geom = ttk.LabelFrame(left, text=" Geometria motore ", style="Section.TLabelframe")
        geom.pack(fill=tk.X, pady=(0, 6))
        grid = ttk.Frame(geom)
        grid.pack(fill=tk.X, padx=4, pady=4)
        ttk.Label(grid, text="Corsa (mm):").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(grid, textvariable=self.stroke_var, width=10, justify="right").grid(
            row=0, column=1, sticky="e", padx=4, pady=3)
        ttk.Label(grid, text="Biella (mm):").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(grid, textvariable=self.rod_var, width=10, justify="right").grid(
            row=1, column=1, sticky="e", padx=4, pady=3)
        ttk.Button(grid, text="Quote dal motore", command=self.sync_from_engine).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(6, 2))

        angle_box = ttk.LabelFrame(left, text=" Angolo di manovella ", style="Section.TLabelframe")
        angle_box.pack(fill=tk.X, pady=6)
        angle_grid = ttk.Frame(angle_box)
        angle_grid.pack(fill=tk.X, padx=4, pady=4)
        ttk.Label(angle_grid, text="Angolo dal PMS (gradi):").grid(row=0, column=0, sticky="w")
        angle_entry = ttk.Entry(angle_grid, textvariable=self.angle_var, width=10, justify="right")
        angle_entry.grid(row=0, column=1, sticky="e", padx=4)
        angle_entry.bind("<Return>", self._on_angle_entry)
        angle_entry.bind("<FocusOut>", lambda _e: self._refresh())
        self.scale = ttk.Scale(angle_grid, from_=0.0, to=360.0, orient="horizontal",
                               command=self._on_scale)
        self.scale.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 2))
        self.scale.set(0.0)
        ttk.Label(angle_grid, textvariable=self.current_var, foreground=master.ACCENT,
                  font=("Segoe UI", 10, "bold")).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        quota_box = ttk.LabelFrame(left, text=" Cerca l'angolo da una quota ", style="Section.TLabelframe")
        quota_box.pack(fill=tk.X, pady=6)
        quota_grid = ttk.Frame(quota_box)
        quota_grid.pack(fill=tk.X, padx=4, pady=4)
        ttk.Label(quota_grid, text="Quota dal PMS (mm):").grid(row=0, column=0, sticky="w")
        quota_entry = ttk.Entry(quota_grid, textvariable=self.quota_var, width=10, justify="right")
        quota_entry.grid(row=0, column=1, sticky="e", padx=4)
        quota_entry.bind("<Return>", self._on_inverse)
        ttk.Button(quota_grid, text="Trova angoli", command=self._on_inverse).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(6, 2))
        ttk.Label(quota_grid, textvariable=self.result_var, style="Info.TLabel",
                  wraplength=320, justify="left").grid(row=2, column=0, columnspan=2, sticky="w")

        port_box = ttk.LabelFrame(left, text=" Luce di scarico ", style="Section.TLabelframe")
        port_box.pack(fill=tk.X, pady=6)
        port_grid = ttk.Frame(port_box)
        port_grid.pack(fill=tk.X, padx=4, pady=4)
        ttk.Label(port_grid, text="Bordo alto dal cielo (mm):").grid(row=0, column=0, sticky="w")
        port_entry = ttk.Entry(port_grid, textvariable=self.port_var, width=10, justify="right")
        port_entry.grid(row=0, column=1, sticky="e", padx=4)
        port_entry.bind("<Return>", lambda _e: self._refresh())
        port_entry.bind("<FocusOut>", lambda _e: self._refresh())
        ttk.Label(port_grid, textvariable=self.timing_var, justify="left", wraplength=320).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        engine_box = ttk.LabelFrame(left, text=" Progetto di espansione ", style="Section.TLabelframe")
        engine_box.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        ttk.Label(engine_box, textvariable=self.engine_var, justify="left", wraplength=320).pack(
            anchor="w", padx=6, pady=6)

        right = ttk.Frame(body)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(right, bg="#FFFFFF", highlightthickness=1,
                                highlightbackground="#CFD8DC")
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._refresh())

    def _engine_numbers(self):
        data = getattr(self.app1, "calculated_data", None)
        if not data:
            return None
        params, derived = data["parameters"], data["derived"]
        try:
            return (float(params["stroke"]), float(params["rod_len"]),
                    float(params["ex_dur"]), float(params["tr_dur"]),
                    float(derived["bore"]), float(derived["x_eo"]))
        except (KeyError, TypeError, ValueError):
            return None

    def refresh_engine_info(self):
        numbers = self._engine_numbers()
        if numbers is None:
            self.engine_var.set("Nessun calcolo valido nella scheda 1.")
            self._engine_ex_dur = self._engine_tr_dur = 0.0
            self._tr_depth = 0.0
            self._refresh()
            return
        stroke, rod, ex_dur, tr_dur, bore, port_depth = numbers
        self._bore = bore
        self._engine_ex_dur = ex_dur
        self._engine_tr_dur = tr_dur
        self._tr_depth = _crown_height_for_duration(tr_dur, stroke, rod)
        opening, closing, duration = timing_for_depth(port_depth, stroke, rod)
        tr_open, tr_close, tr_duration = timing_for_depth(self._tr_depth, stroke, rod)
        self.engine_var.set(
            f"Scarico: bordo {port_depth:.2f} mm, fase progetto {ex_dur:.0f} gradi\n"
            f"  apre {opening:.1f} gradi dopo il PMS, chiude {closing:.1f} gradi\n"
            f"Travasi: bordo {self._tr_depth:.2f} mm, fase progetto {tr_dur:.0f} gradi\n"
            f"  apre {tr_open:.1f} gradi dopo il PMS, chiude {tr_close:.1f} gradi\n"
            f"Altezza massima scoperta al PMI: {stroke - port_depth:.2f} mm"
        )
        self._refresh()

    def sync_from_engine(self):
        numbers = self._engine_numbers()
        if numbers is None:
            try:
                stroke = float(DEFAULTS["stroke"])
                rod = float(DEFAULTS["rod_len"])
                ex_dur = float(DEFAULTS["ex_dur"])
                tr_dur = float(DEFAULTS["tr_dur"])
            except (KeyError, TypeError, ValueError):
                return
            self._bore = 0.0
            self._engine_ex_dur = ex_dur
            self._engine_tr_dur = tr_dur
            self._tr_depth = _crown_height_for_duration(tr_dur, stroke, rod)
            self.stroke_var.set(f"{stroke:g}")
            self.rod_var.set(f"{rod:g}")
            self.port_var.set(f"{_crown_height_for_duration(ex_dur, stroke, rod):.2f}")
            self.engine_var.set("Nessun calcolo valido nella scheda 1: uso i valori di esempio.")
            self._refresh()
            return
        stroke, rod, ex_dur, tr_dur, bore, port_depth = numbers
        self._bore = bore
        self.stroke_var.set(f"{stroke:g}")
        self.rod_var.set(f"{rod:g}")
        self.port_var.set(f"{port_depth:.2f}")
        self.refresh_engine_info()

    def _read_values(self):
        def number(variable, label):
            text = variable.get().strip().replace(",", ".")
            if not text:
                raise ValueError(f"{label}: valore mancante.")
            try:
                value = float(text)
            except ValueError:
                raise ValueError(f"{label}: numero non valido.") from None
            if not math.isfinite(value):
                raise ValueError(f"{label}: numero finito richiesto.")
            return value

        stroke = number(self.stroke_var, "Corsa")
        rod = number(self.rod_var, "Biella")
        angle = number(self.angle_var, "Angolo") % 360.0
        depth = number(self.port_var, "Bordo scarico")
        if stroke <= 0.0:
            raise ValueError("La corsa deve essere positiva.")
        if rod <= stroke / 2.0:
            raise ValueError("La biella deve essere maggiore di mezza corsa.")
        if not 0.0 <= depth <= stroke:
            raise ValueError(f"La quota del bordo deve stare tra 0 e {stroke:.2f} mm.")
        return stroke, rod, angle, depth

    def _on_scale(self, value):
        if self._updating:
            return
        self._updating = True
        self.angle_var.set(f"{float(value):.1f}")
        self._updating = False
        self._refresh()

    def _on_angle_entry(self, _event=None):
        try:
            angle = float(self.angle_var.get().strip().replace(",", ".")) % 360.0
        except ValueError:
            self.result_var.set("Angolo non valido.")
            return
        self._updating = True
        self.scale.set(angle)
        self._updating = False
        self.angle_var.set(f"{angle:.1f}")
        self._refresh()

    def _on_inverse(self, _event=None):
        try:
            quota = float(self.quota_var.get().strip().replace(",", "."))
            stroke, rod, _angle, _depth = self._read_values()
            angles = solve_angles_for_quota(quota, stroke, rod)
        except (ValueError, InputError) as error:
            self.result_var.set(str(error))
            return
        self.result_var.set("Angoli trovati: " + ", ".join(f"{angle:.1f} gradi" for angle in angles))
        self._updating = True
        self.scale.set(angles[0])
        self._updating = False
        self.angle_var.set(f"{angles[0]:.1f}")
        self._refresh()

    def _timing_text(self, name, depth, stroke, rod, engine_duration):
        if depth <= 1e-12:
            return f"{name}: bordo al cielo, sempre aperta."
        if depth >= stroke - 1e-12:
            return f"{name}: bordo al PMI, non viene scoperta."
        opening, closing, duration = timing_for_depth(depth, stroke, rod)
        delta = duration - engine_duration
        return (f"{name} (bordo {depth:.2f} mm): apre {opening:.1f} gradi dopo il PMS, "
                f"chiude {closing:.1f} gradi, durata {duration:.1f} gradi\n"
                f"  progetto {engine_duration:.0f} gradi, differenza {delta:+.1f} gradi")

    def _refresh(self):
        if not hasattr(self, "canvas"):
            return
        try:
            stroke, rod, angle, depth = self._read_values()
        except ValueError as error:
            self.current_var.set("Quote non valide")
            self.timing_var.set(str(error))
            self.canvas.delete("all")
            return
        quota = piston_x(angle, stroke, rod)
        self.current_var.set(f"Quota dal PMS: {quota:.2f} mm")
        parts = [self._timing_text("Scarico", depth, stroke, rod, self._engine_ex_dur)]
        if self._tr_depth > 0.0:
            parts.append(self._timing_text("Travasi", self._tr_depth, stroke, rod, self._engine_tr_dur))
        parts.append(f"Altezza massima scoperta al PMI (scarico): {stroke - depth:.2f} mm")
        self.timing_var.set("\n".join(parts))
        self._draw(stroke, rod, angle, depth, quota)

    def _draw(self, stroke, rod, angle, depth, quota):
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 480)
        height = max(canvas.winfo_height(), 420)
        radius = stroke / 2.0
        piston_height = max(18.0, 0.85 * stroke)
        compression_height = 0.35 * piston_height
        bore = self._bore if self._bore > 0.0 else 0.9 * stroke

        sinus = math.sin(math.radians(angle))
        z = radius * math.cos(math.radians(angle)) + math.sqrt(
            max(rod * rod - (radius * sinus) ** 2, 0.0))
        top_mm = -(rod + radius + compression_height)
        bdc_crown = -(rod - radius + compression_height)
        bottom_mm = max(radius, bdc_crown + piston_height)
        span_mm = bottom_mm - top_mm
        scale = min((width - 100.0) / max(bore, 2.0 * radius, 10.0),
                    (height - 90.0) / max(span_mm, 1.0))
        scale = max(scale, 0.5)
        cx = width * 0.55
        cy = 45.0 - top_mm * scale

        def X(x_mm):
            return cx + x_mm * scale

        def Y(y_mm):
            return cy + y_mm * scale

        crown_y = Y(-(z + compression_height))
        pin_y = Y(-z)
        crank_x = X(radius * sinus)
        crank_y = Y(-radius * math.cos(math.radians(angle)))
        top_y = Y(top_mm)
        bdc_y = Y(top_mm + stroke)
        wall = bore / 2.0 * scale
        port_top = Y(top_mm + depth)
        port_bottom = bdc_y
        port_width = max(6.0, 0.16 * bore * scale)

        canvas.create_line(X(-bore / 2.0), top_y, X(-bore / 2.0), bdc_y,
                           fill="#455A64", width=2)
        canvas.create_line(X(bore / 2.0), top_y, X(bore / 2.0), bdc_y,
                           fill="#455A64", width=2)
        canvas.create_line(X(-bore / 2.0) - 8, top_y, X(bore / 2.0) + 8, top_y,
                           fill="#37474F", width=3)
        canvas.create_line(X(-bore / 2.0) - 10, top_y, X(-bore / 2.0) - 10, bdc_y + 14,
                           fill="#B0BEC5", dash=(4, 3))
        canvas.create_line(X(bore / 2.0) + 10, top_y, X(bore / 2.0) + 10, bdc_y + 14,
                           fill="#B0BEC5", dash=(4, 3))

        canvas.create_oval(X(-radius), Y(-radius), X(radius), Y(radius),
                           outline="#B0BEC5", dash=(4, 3), width=1.5)
        canvas.create_line(X(0), Y(-radius - 6), X(0), Y(radius + 6),
                           fill="#CFD8DC", dash=(2, 3))

        if angle > 0.5:
            canvas.create_arc(X(-radius), Y(-radius), X(radius), Y(radius),
                              start=90.0 - angle, extent=angle, style="arc",
                              outline="#90A4AE", width=1.5)
            canvas.create_text(X(0), Y(-radius) - 12, text=f"{angle:.1f} gradi",
                               fill="#546E7A", font=("Segoe UI", 8))

        # luce di scarico sulla parete destra
        canvas.create_rectangle(X(bore / 2.0) - port_width, port_top, X(bore / 2.0), port_bottom,
                                fill="#ECEFF1", outline="#90A4AE")
        if crown_y > port_top:
            open_bottom = min(crown_y, port_bottom)
            canvas.create_rectangle(X(bore / 2.0) - port_width + 1, port_top + 1,
                                    X(bore / 2.0) - 1, open_bottom, fill="#A5D6A7", outline="")
        canvas.create_line(X(-bore / 2.0) - 14, port_top, X(bore / 2.0) + 18, port_top,
                           fill="#EF6C00", dash=(5, 3), width=1.5)
        canvas.create_text(X(bore / 2.0) + 22, port_top - 7,
                           text=f"bordo scarico {depth:.2f}", anchor="w",
                           fill="#EF6C00", font=("Segoe UI", 8))
        state = "APERTO" if crown_y > port_top else "CHIUSO"
        color = "#2E7D32" if state == "APERTO" else "#C62828"
        canvas.create_text(X(bore / 2.0) + 22, (port_top + port_bottom) / 2.0,
                           text=state, anchor="w", fill=color, font=("Segoe UI", 9, "bold"))

        canvas.create_line(crank_x, crank_y, X(0), pin_y, fill="#1E88E5", width=5)
        canvas.create_oval(crank_x - 4, crank_y - 4, crank_x + 4, crank_y + 4,
                           fill="#0D47A1", outline="")
        canvas.create_oval(X(0) - 3, pin_y - 3, X(0) + 3, pin_y + 3,
                           fill="#0D47A1", outline="")
        canvas.create_rectangle(X(-bore / 2.0) + 1, crown_y,
                                X(bore / 2.0) - 1, crown_y + piston_height * scale,
                                fill="#CFD8DC", outline="#37474F", width=2)
        canvas.create_line(X(-bore / 2.0) + 1, crown_y, X(bore / 2.0) - 1, crown_y,
                           fill="#1565C0", width=3)
        canvas.create_text(cx, crown_y + piston_height * scale / 2.0, text="PISTONE",
                           fill="#37474F", font=("Segoe UI", 8, "bold"))

        canvas.create_line(X(-bore / 2.0) - 26, top_y, X(bore / 2.0) + 26, top_y,
                           fill="#78909C", dash=(2, 4))
        canvas.create_line(X(-bore / 2.0) - 26, bdc_y, X(bore / 2.0) + 26, bdc_y,
                           fill="#78909C", dash=(2, 4))
        canvas.create_text(X(-bore / 2.0) - 30, top_y, text="PMS", anchor="e",
                           fill="#546E7A", font=("Segoe UI", 8, "bold"))
        canvas.create_text(X(-bore / 2.0) - 30, bdc_y, text="PMI", anchor="e",
                           fill="#546E7A", font=("Segoe UI", 8, "bold"))

        dim_x = X(-bore / 2.0) - 46
        canvas.create_line(dim_x, top_y, dim_x, crown_y, fill="#607D8B")
        canvas.create_line(dim_x - 4, top_y, dim_x + 4, top_y, fill="#607D8B")
        canvas.create_line(dim_x - 4, crown_y, dim_x + 4, crown_y, fill="#607D8B")
        canvas.create_text(dim_x - 8, (top_y + crown_y) / 2.0, text=f"{quota:.2f}",
                           angle=90, fill="#455A64", font=("Segoe UI", 8, "bold"))

        canvas.create_text(12, 12, anchor="nw", text=(
            f"Corsa {stroke:.2f} mm  -  biella {rod:.1f} mm  -  alesaggio "
            f"{bore:.1f} mm\nangolo {angle:.1f} gradi dal PMS  -  quota {quota:.2f} mm"
        ), fill="#37474F", font=("Segoe UI", 9, "bold"))
        canvas.create_text(width - 12, height - 10, anchor="se",
                           text="Sezione schematica in proporzione - il pistone e' semplificato",
                           fill="#90A4AE", font=("Segoe UI", 7))


# ---------------------------------------------------------------- applicazione
class IntegratedApp(master.CombinedApp):
    def __init__(self, root):
        super().__init__(root)
        root.title("2T Suite - espansione, fasature 1:1 e quote pistone")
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
        description="Suite 2T: espansione, sagome, fasature 1:1 e quote pistone")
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
            params = dict(DEFAULTS)
            if args.calc:
                with open(args.calc, encoding="utf-8-sig") as file:
                    payload = json.load(file)
                if not isinstance(payload, dict):
                    raise InputError("Il file JSON deve contenere un oggetto di parametri o un progetto.")
                values = payload.get("parameters", payload)
                if not isinstance(values, dict):
                    raise InputError("I parametri del progetto devono essere un oggetto JSON.")
                version = payload.get("version", 1) if "parameters" in payload else DATA_VERSION
                if type(version) is not int or not 1 <= version <= DATA_VERSION:
                    raise InputError("Versione progetto non supportata.")
                params = upgrade_params(values, version)
            data = compute_exhaust(params)
        except (InputError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            parser.exit(2, f"Errore: {error}\n")
        print(json.dumps(data, ensure_ascii=False, allow_nan=False) if args.json else format_report(data))
        return
    if tk is None:
        parser.error("Tkinter non disponibile: usa --calc per il solo calcolo.")
    root = tk.Tk()
    app = IntegratedApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

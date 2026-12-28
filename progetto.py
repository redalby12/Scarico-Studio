"""Margini indicativi, guida, diario di taratura, file unico del progetto e confronto."""
import datetime
import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import diagramma_fasature as fas
import exhaust_model as em
import motore_v19_perfect as v19

ROWS = ("Lunghezza accordata", "Dalla flangia", "Ø pancia", "Ø spillo", "Collettore", "Diffusore", "Pancia",
        "Controcono")
PANELS = {"curve": ("lap", "thick", "weld", "stagger", "blend", "muffler"),
          "onde": ("p_eo", "rpm", "real", "use_crank", "ratio", "carb"), "ta": ("rpm", "use")}
GUIDE = (
    "CALCOLO\nA sinistra inserisci i dati del motore (o attiva la modalità rapida). Il tubo si aggiorna da solo. "
    "Ritocchi: + allunga, − accorcia; il riferimento fissato appare tratteggiato in arancio.\n\n"
    "Onde 1D: a sinistra la pressione alla luce (fascia grigia = travasi, riga rossa = chiusura scarico); serve "
    "depressione nel grigio e pressione ancora positiva alla riga rossa. Al centro la mappa: in orizzontale il "
    "tubo, in verticale il tempo, rosso pressione e blu depressione. A destra la carica trattenuta ai vari giri.",
    "CURVE E SAGOME\nPer ogni segmento: lunghezza del pezzo, curva totale e direzione (0 alto, 90 destra, 180 "
    "basso, 270 sinistra). «Modifica pezzo per pezzo» piega un giunto alla volta. Ingombri: coordinate dalla "
    "flangia, i pezzi che urtano diventano rossi. Stampa al 100% e allinea le tacche rosse.",
    "TIME-AREA\nFacoltativo: serve il diagramma delle fasature (Importa fasature). Mostra quanto le luci "
    "«respirano» ai giri scelti. I riferimenti sono indicativi, utili per confrontare.",
    "SILENZIATORE E OFFICINA\nI diametri vuoti sono proposti dallo spillo. Esporta le sagome forate, la "
    "disposizione sul foglio di lamiera e la scheda di stampa. La rumorosità non è calcolata.",
    "TARATURA\nA scarico saldato: scrivi a che giri rende davvero, a quali lo vuoi e di quanto hai già "
    "modificato il collettore (− = accorciato). Aggiungi al diario e segui la proposta a piccoli passi: un "
    "taglio non si torna indietro, meglio un giunto scorrevole.")


def misure(d):
    q, x = {s["name"]: s["len"] for s in d["sections"]}, d["derived"]
    return [x["l_tuned"], x["l_build"], x["belly_d"], x["stinger_d"], q["Header"],
            sum(q[n] for n in em.STAGE_NAMES), q["Belly"], q["Baffle"]]


def margini(d):
    """Sola lettura: ricalcola copie dei dati, il progetto non cambia."""
    base = dict(d["parameters"])
    t, ex, out = d["derived"]["egt"], base["ex_dur"], []
    for name, change in (("Calcolato", {}), ("Gas −50 °C", {"egt_meas": t - 50}), ("Gas +50 °C", {"egt_meas": t + 50}),
                         ("Scarico −2°", {"ex_dur": ex - 2}), ("Scarico +2°", {"ex_dur": ex + 2})):
        try:
            out.append((name, misure(em.compute_exhaust(dict(base, **change)))))
        except em.InputError:
            out.append((name, None))
    return out


def proposta(diario, accordata, voluti):
    last = diario[-1]
    full = (accordata + last["mm"]) * (last["giri"] / voluti - 1)   # giri ∝ 1/lunghezza
    step, how, warn = 0.6 * full, "teoria, al 60% per prudenza", ""
    for old in reversed(diario[:-1]):
        if abs(old["mm"] - last["mm"]) >= 3:
            slope = (last["giri"] - old["giri"]) / (last["mm"] - old["mm"])
            if slope < -3:
                step, how = (voluti - last["giri"]) / slope, f"le tue prove ({-slope * 10:.0f} giri ogni 10 mm)"
            else:
                warn = ("Nelle prove i giri non sono cambiati come previsto: controlla carburazione, accensione "
                        "e luci prima di tagliare ancora.")
            break
    if abs(voluti - last["giri"]) <= 100:
        step, how = 0.0, "sei già entro 100 giri"
    if abs(step) > 20:
        how += "; passo limitato a 20 mm, poi riprova"
    step = max(-20.0, min(20.0, step))
    return dict(step=step, total=last["mm"] + step, how=how, warn=warn)


def window(app, title, columns, rows, note=""):
    top = tk.Toplevel(app.root)
    top.title(title)
    tree = ttk.Treeview(top, columns=columns, show="headings", height=len(rows))
    for i, col in enumerate(columns):
        tree.heading(col, text=col)
        tree.column(col, width=160 if i == 0 else 105, anchor="center")
    for row in rows:
        tree.insert("", "end", values=row)
    tree.pack(fill="both", expand=True, padx=8, pady=8)
    ttk.Label(top, text=note, wraplength=600, justify="left").pack(padx=8, pady=(0, 8), anchor="w")


def show_margins(app):
    if not app.data or app.stale:
        return messagebox.showerror("Margini", "Correggi prima i dati.")
    cases = margini(app.data)
    base = cases[0][1]
    rows = [[label] + [("—" if v is None else f"{v[i]:.1f}" + (f" ({v[i] - base[i]:+.0f})" if n else ""))
                       for n, (_, v) in enumerate(cases)] for i, label in enumerate(ROWS)]
    window(app, "Margini di incertezza (solo indicativi)", ["mm"] + [c[0] for c in cases], rows,
           "Tubo calcolato senza ritocchi. Questi valori non cambiano il progetto: mostrano quanto pesano la "
           "temperatura dei gas e 2° di fasatura.")


class Diario(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app, self.entries = app, []
        form = ttk.Frame(self)
        form.pack(anchor="w")
        self.vars = {}
        for row, (key, text) in enumerate((("giri", "Giri di picco misurati"), ("voluti", "Giri che vuoi (vuoto = target)"),
                                           ("mm", "Collettore modificato finora, mm (− = accorciato)"),
                                           ("note", "Note della prova"))):
            ttk.Label(form, text=text).grid(row=row, column=0, sticky="w", pady=2)
            var = self.vars[key] = tk.StringVar(value="0" if key == "mm" else "")
            ttk.Entry(form, textvariable=var, width=40 if key == "note" else 10).grid(row=row, column=1, sticky="w",
                                                                                     padx=8)
        ttk.Button(form, text="Aggiungi al diario", command=self.add).grid(row=4, column=0, sticky="w", pady=6)
        ttk.Button(form, text="Elimina riga scelta", command=self.delete).grid(row=4, column=1, sticky="w", padx=8)
        cols = ("Data", "Giri", "Collettore mm", "Note")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=10)
        for col, width in zip(cols, (100, 80, 110, 420)):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, anchor="center")
        self.tree.pack(fill="x", pady=8)
        self.out = ttk.Label(self, wraplength=900, justify="left", font=("TkDefaultFont", 11, "bold"))
        self.out.pack(anchor="w")

    def number(self, key, default=None):
        text = self.vars[key].get().strip().replace(",", ".")
        return float(text) if text else default

    def add(self):
        try:
            giri, mm = self.number("giri"), self.number("mm", 0.0)
            if not giri or not 2000 <= giri <= 30000:
                raise ValueError
        except (ValueError, TypeError):
            return messagebox.showerror("Diario", "Inserisci giri (2000-30000) e millimetri come numeri.")
        self.entries.append(dict(data=datetime.date.today().isoformat(), giri=giri, mm=mm,
                                 note=self.vars["note"].get()))
        self.load(self.entries)

    def delete(self):
        for item in sorted(self.tree.selection(), key=int, reverse=True):
            del self.entries[int(item)]
        self.load(self.entries)

    def load(self, entries):
        self.entries = list(entries)
        self.tree.delete(*self.tree.get_children())
        for i, e in enumerate(self.entries):
            self.tree.insert("", "end", iid=str(i), values=(e["data"], f"{e['giri']:.0f}", f"{e['mm']:+.0f}", e["note"]))
        self.out.config(text="")
        if not self.entries or not self.app.data:
            return
        try:
            wanted = self.number("voluti", self.app.data["parameters"]["target_rpm"])
            p = proposta(self.entries, self.app.data["derived"]["l_tuned"], wanted)
        except (ValueError, ZeroDivisionError):
            return
        action = "Non toccare" if abs(p["step"]) < 1 else \
            f"{'Accorcia' if p['step'] < 0 else 'Allunga'} il collettore di {abs(p['step']):.0f} mm"
        self.out.config(text=f"{action} (totale rispetto al tubo saldato: {p['total']:+.0f} mm). "
                             f"Obiettivo {wanted:.0f} giri; calcolo da {p['how']}. {p['warn']}")


def state(app):
    panels = {"curve": app.curve, "onde": app.onde, "ta": app.ta}
    return {"formato": "scarico-studio-1", "moduli": {k: v.get() for k, v in app.vars.items()},
            "rapida": app.quick.get(), "area_rapida": app.quick_area.get(),
            "ritocchi": {k: v.get() for k, v in app.trim.items()},
            "pannelli": {p: {n: getattr(panels[p], n).get() for n in names} for p, names in PANELS.items()},
            "testata": [v.get() for v in app.ta.head], "curve": app.curve.settings(),
            "officina": {k: v.get() for k, v in app.shop.vars.items()},
            "fasature": {"cilindro": app.book["cilindro"], "luci": fas._raw_luci(app.book)} if app.book else None,
            "diario": app.diario.entries, "parametri": app.data["parameters"]}


def restore(app, s):
    panels = {"curve": app.curve, "onde": app.onde, "ta": app.ta}
    app.quick.set(s["rapida"])
    app.toggle_quick()
    for k, v in s["moduli"].items():
        if k in app.vars:
            app.vars[k].set(v)
    app.quick_area.set(s["area_rapida"])
    for k, v in s["ritocchi"].items():
        app.trim[k].set(v)
    app.book = fas.compute_project(s["fasature"]) if s["fasature"] else None
    for p, values in s["pannelli"].items():
        for n, v in values.items():
            getattr(panels[p], n).set(v)
    for var, v in zip(app.ta.head, s["testata"]):
        var.set(v)
    for k, v in s["officina"].items():
        app.shop.vars[k].set(v)
    app.curve.load(s["curve"])
    app.ref = None
    app.compute()
    app.diario.load(s["diario"])


def read(path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def ask_open(title):
    return filedialog.askopenfilename(title=title, filetypes=[("Progetto", "*.json")])


def save(app):
    if not app.data or app.stale:
        return messagebox.showerror("Salva", "Correggi prima i dati.")
    path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Progetto", "*.json")])
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(state(app), fh, ensure_ascii=False, indent=1)


def open_project(app):
    path = ask_open("Apri progetto")
    if not path:
        return
    try:
        raw = read(path)
        if raw.get("formato") == "scarico-studio-1":
            return restore(app, raw)
        app.quick.set(False)   # vecchi file esportati
        app.toggle_quick()
        app.load(v19._load_params(path))
        app.curve.load(raw.get("curve", {}))
        for k, var in app.trim.items():
            var.set(raw.get("ritocchi", {}).get(k, "0"))
    except (OSError, ValueError, KeyError, fas.InputError) as e:
        messagebox.showerror("Progetto non aperto", str(e))


def compare(app):
    if not app.data or app.stale:
        return messagebox.showerror("Confronta", "Correggi prima i dati.")
    path = ask_open("Scegli la versione da confrontare")
    if not path:
        return
    try:
        raw = read(path)
        other = em.compute_exhaust(raw.get("parametri") or raw["parameters"])
        trims = raw.get("ritocchi", {})
        other = app.apply_trim(other, {k: float(str(trims.get(k, 0)).replace(",", ".") or 0) for k in app.trim})
    except (OSError, ValueError, KeyError, TypeError) as e:
        return messagebox.showerror("Confronto non riuscito", str(e))
    a, b = misure(app.data), misure(other)
    rows = [[label, f"{x:.1f}", f"{y:.1f}", f"{x - y:+.1f}"] for label, x, y in zip(ROWS, a, b)]
    mine, theirs = app.data["parameters"], other["parameters"]
    diff = [f"{em.SPEC_BY_KEY[k].label}: {theirs.get(k)} → {mine[k]}" for k in mine if mine[k] != theirs.get(k)]
    app.ref = other
    app.refresh()
    window(app, "Confronto fra due versioni", ["mm", "Attuale", "Altra", "Differenza"], rows,
           "Dati diversi (altra → attuale):\n" + ("\n".join(diff) or "nessuno") +
           "\n\nL'altra versione è disegnata tratteggiata in arancio nella scheda 1.")


def attach(app):
    bar, tabs = app.root.winfo_children()[0], app.curve.master
    app.diario = Diario(tabs, app)
    tabs.add(app.diario, text="5. Taratura e diario")
    bar.winfo_children()[0].config(command=lambda: open_project(app))
    for text, cmd in (("Salva progetto", lambda: save(app)), ("Confronta", lambda: compare(app)),
                      ("Margini", lambda: show_margins(app)),
                      ("Guida", lambda: messagebox.showinfo("Guida", GUIDE[tabs.index(tabs.select())]))):
        ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=2)

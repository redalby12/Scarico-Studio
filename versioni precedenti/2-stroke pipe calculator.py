import json
import math
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


class ExhaustCalculatorApp:

    def __init__(self, root):
        self.root = root
        self.root.title("1. 2T Exhaust Thermodynamic Calculator & Engine Tuner")
        self.root.geometry("680x800")
        self.root.minsize(620, 720)

        self.style = ttk.Style()
        self.style.theme_use("clam")

        self.calculated_data = None
        self._build_ui()

    def _build_ui(self):
        # Panel Parametri Base
        frame_base = ttk.LabelFrame(
            self.root, text="Parametri Base Motore & Utilizzo"
        )
        frame_base.pack(fill=tk.X, padx=10, pady=5)

        self.var_cc = tk.StringVar(value="124.8")
        self.var_stroke = tk.StringVar(value="54.5")
        self.var_ex_dur = tk.StringVar(value="192")
        self.var_tr_dur = tk.StringVar(value="122")
        self.var_target_rpm = tk.StringVar(value="12200")
        self.var_ex_area = tk.StringVar(value="600")
        self.var_flange_d = tk.StringVar(value="36.0")
        self.var_mode = tk.StringVar(value="Pista / Racing")

        row1 = ttk.Frame(frame_base)
        row1.pack(fill=tk.X, pady=3)
        self._make_entry(row1, "Cilindrata (cc):", self.var_cc)
        self._make_entry(row1, "Corsa Albero (mm):", self.var_stroke)

        row2 = ttk.Frame(frame_base)
        row2.pack(fill=tk.X, pady=3)
        self._make_entry(row2, "Fasatura Scarico (°):", self.var_ex_dur)
        self._make_entry(row2, "Fasatura Travasi (°):", self.var_tr_dur)

        row3 = ttk.Frame(frame_base)
        row3.pack(fill=tk.X, pady=3)
        self._make_entry(
            row3, "Regime Picco Target (RPM):", self.var_target_rpm
        )
        self._make_entry(row3, "Area Luce Scarico (mm²):", self.var_ex_area)

        row4 = ttk.Frame(frame_base)
        row4.pack(fill=tk.X, pady=3)
        self._make_entry(
            row4, "Diametro Flangia Scarico (mm):", self.var_flange_d
        )

        ttk.Label(row4, text="Tipologia Utilizzo:", width=22).pack(
            side=tk.LEFT, padx=5
        )
        mode_cb = ttk.Combobox(
            row4,
            textvariable=self.var_mode,
            values=["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"],
            state="readonly",
            width=20,
        )
        mode_cb.pack(side=tk.LEFT, padx=5)

        # Panel Parametri Avanzati
        frame_adv = ttk.LabelFrame(
            self.root, text="Parametri Avanzati & Termodinamica"
        )
        frame_adv.pack(fill=tk.X, padx=10, pady=5)

        self.var_squish = tk.StringVar(value="1.0")
        self.var_material = tk.StringVar(value="Alluminio")
        self.var_cooling = tk.StringVar(value="Liquido (LC)")
        self.var_piston = tk.StringVar(value="Monofascia")
        self.var_crank_comp = tk.StringVar(value="Media / Sport (~1.35:1)")
        self.var_int_duct = tk.StringVar(value="40.0")

        r_adv1 = ttk.Frame(frame_adv)
        r_adv1.pack(fill=tk.X, pady=3)
        self._make_entry(r_adv1, "Altezza Squish (mm):", self.var_squish)

        ttk.Label(r_adv1, text="Materiale Cilindro:", width=22).pack(
            side=tk.LEFT, padx=5
        )
        ttk.Combobox(
            r_adv1,
            textvariable=self.var_material,
            values=["Alluminio", "Ghisa"],
            state="readonly",
            width=15,
        ).pack(side=tk.LEFT, padx=5)

        r_adv2 = ttk.Frame(frame_adv)
        r_adv2.pack(fill=tk.X, pady=3)
        ttk.Label(r_adv2, text="Raffreddamento:", width=22).pack(
            side=tk.LEFT, padx=5
        )
        ttk.Combobox(
            r_adv2,
            textvariable=self.var_cooling,
            values=["Liquido (LC)", "Aria (AC)"],
            state="readonly",
            width=15,
        ).pack(side=tk.LEFT, padx=5)

        ttk.Label(r_adv2, text="Pistone:", width=22).pack(side=tk.LEFT, padx=5)
        ttk.Combobox(
            r_adv2,
            textvariable=self.var_piston,
            values=["Monofascia", "Bifascia"],
            state="readonly",
            width=15,
        ).pack(side=tk.LEFT, padx=5)

        r_adv3 = ttk.Frame(frame_adv)
        r_adv3.pack(fill=tk.X, pady=3)
        ttk.Label(r_adv3, text="Precompressione Carter:", width=22).pack(
            side=tk.LEFT, padx=5
        )
        ttk.Combobox(
            r_adv3,
            textvariable=self.var_crank_comp,
            values=[
                "Bassa / Originale (~1.25:1)",
                "Media / Sport (~1.35:1)",
                "Alta / Spalle Piene (~1.50:1)",
            ],
            state="readonly",
            width=25,
        ).pack(side=tk.LEFT, padx=5)

        r_adv4 = ttk.Frame(frame_adv)
        r_adv4.pack(fill=tk.X, pady=3)
        self._make_entry(
            r_adv4, "Lung. Condotto Interno (mm):", self.var_int_duct
        )

        # Pulsante Calcola
        btn_calc = tk.Button(
            self.root,
            text="CALCOLA MISURE ESPANSIONE",
            font=("Arial", 11, "bold"),
            bg="#2196F3",
            fg="white",
            command=self.calculate_exhaust,
        )
        btn_calc.pack(pady=8, fill=tk.X, padx=20)

        # Output Summary
        frame_out = ttk.LabelFrame(self.root, text="Risultati Calcolo Motore")
        frame_out.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.txt_summary = tk.Text(
            frame_out, font=("Consolas", 10), bg="#1e1e1e", fg="#00ffcc"
        )
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Pulsante Esporta JSON
        self.btn_export = tk.Button(
            self.root,
            text="ESPORTA PROGETTO (.JSON) PER STUDIO SAGOMA 2D",
            font=("Arial", 11, "bold"),
            bg="#4CAF50",
            fg="white",
            state=tk.DISABLED,
            command=self.export_json,
        )
        self.btn_export.pack(pady=10, fill=tk.X, padx=20)

    def _make_entry(self, parent, label_text, variable):
        ttk.Label(parent, text=label_text, width=22).pack(side=tk.LEFT, padx=5)
        ttk.Entry(parent, textvariable=variable, width=12).pack(
            side=tk.LEFT, padx=5
        )

    def calculate_exhaust(self):
        try:
            cc = float(self.var_cc.get())
            stroke = float(self.var_stroke.get())
            ex_dur = float(self.var_ex_dur.get())
            tr_dur = float(self.var_tr_dur.get())
            target_rpm = float(self.var_target_rpm.get())
            ex_area = float(self.var_ex_area.get())
            flange_d = float(self.var_flange_d.get())
            int_duct = float(self.var_int_duct.get())
            mode = self.var_mode.get()
            mat = self.var_material.get()
            cooling = self.var_cooling.get()
            piston = self.var_piston.get()
            crank = self.var_crank_comp.get()

            blowdown = (ex_dur - tr_dur) / 2.0
            egt_base = 470.0 + (blowdown * 2.8)
            if mat == "Ghisa":
                egt_base += 15.0
            if cooling == "Aria (AC)":
                egt_base += 10.0

            wave_speed = math.sqrt(1.4 * 287.0 * (egt_base + 273.15)) * 0.96

            if mode == "Strada Sportiva":
                eff_rpm = target_rpm
                k_belly = 5200.0
                stinger_ratio = 0.62
                l_stinger = 220.0
            elif mode == "Pista / Racing":
                eff_rpm = target_rpm + 200
                k_belly = 5600.0
                stinger_ratio = 0.64
                l_stinger = 190.0
            else:
                eff_rpm = target_rpm + 600
                k_belly = 6000.0
                stinger_ratio = 0.60
                l_stinger = 160.0

            if "Alta" in crank:
                k_belly *= 1.03

            flange_area = math.pi * ((flange_d / 2.0) ** 2)
            area_factor = (
                math.pow(ex_area / (cc * 4.5), 0.15) if cc > 0 else 1.0
            )
            area_factor = max(0.85, min(1.20, area_factor))
            k_belly *= area_factor

            tuned_len_theory = (ex_dur * wave_speed * 1000.0) / (
                12.0 * eff_rpm
            )
            tuned_len_build = tuned_len_theory - int_duct

            tuned_len_cm = tuned_len_theory / 10.0
            belly_area = (cc * k_belly) / tuned_len_cm
            belly_d = math.sqrt((belly_area * 4.0) / math.pi)

            if belly_d < flange_d * 1.8:
                belly_d = flange_d * 2.2
                belly_area = math.pi * ((belly_d / 2.0) ** 2)

            stinger_d = flange_d * stinger_ratio

            # Ripartizione 7 Sezioni con 3 Diffusori (A, B, C) per raccordo fluido senza scalini
            len_header = tuned_len_build * 0.20
            len_head_trans = tuned_len_build * 0.08
            len_diff_a = tuned_len_build * 0.12
            len_diff_b = tuned_len_build * 0.13
            len_diff_c = tuned_len_build * 0.13
            len_belly = tuned_len_build * 0.14
            len_baffle = tuned_len_build * 0.20

            d_head_trans = flange_d + (belly_d - flange_d) * 0.12
            d_diff_a = flange_d + (belly_d - flange_d) * 0.32
            d_diff_b = flange_d + (belly_d - flange_d) * 0.65
            d_diff_c = belly_d  # Raccordo perfetto alla pancia

            sections = [
                {
                    "name": "Header",
                    "d1": flange_d,
                    "d2": flange_d,
                    "len": len_header,
                    "target_len": 25.0,
                    "bend": 0.0,
                },
                {
                    "name": "Header Trans",
                    "d1": flange_d,
                    "d2": d_head_trans,
                    "len": len_head_trans,
                    "target_len": 15.0,
                    "bend": 0.0,
                },
                {
                    "name": "Diffuser A",
                    "d1": d_head_trans,
                    "d2": d_diff_a,
                    "len": len_diff_a,
                    "target_len": 34.0,
                    "bend": 0.0,
                },
                {
                    "name": "Diffuser B",
                    "d1": d_diff_a,
                    "d2": d_diff_b,
                    "len": len_diff_b,
                    "target_len": 35.0,
                    "bend": 0.0,
                },
                {
                    "name": "Diffuser C",
                    "d1": d_diff_b,
                    "d2": d_diff_c,
                    "len": len_diff_c,
                    "target_len": 50.0,
                    "bend": 0.0,
                },
                {
                    "name": "Belly",
                    "d1": belly_d,
                    "d2": belly_d,
                    "len": len_belly,
                    "target_len": 80.0,
                    "bend": 0.0,
                },
                {
                    "name": "Baffle",
                    "d1": belly_d,
                    "d2": stinger_d,
                    "len": len_baffle,
                    "target_len": 60.0,
                    "bend": 0.0,
                },
                {
                    "name": "Stinger",
                    "d1": stinger_d,
                    "d2": stinger_d,
                    "len": l_stinger,
                    "target_len": 100.0,
                    "bend": 0.0,
                },
            ]

            self.calculated_data = {
                "project_name": f"{cc:.0f}cc_{mode.replace(' ', '_')}",
                "parameters": {
                    "cc": cc,
                    "stroke": stroke,
                    "ex_dur": ex_dur,
                    "tr_dur": tr_dur,
                    "target_rpm": target_rpm,
                    "mode": mode,
                },
                "results": {
                    "tuned_length_theory": tuned_len_theory,
                    "tuned_length_build": tuned_len_build,
                    "belly_diameter": belly_d,
                    "stinger_diameter": stinger_d,
                },
                "sections": sections,
            }

            summary_txt = f"""=== PROGETTO SCARICO CUSTOM ADVANCED ===
Modalità:              {mode}
Cilindro / Cooling:    {mat} - {cooling}
Pistone / Squish:      {piston} | {self.var_squish.get()} mm
Precompressione Carter:{crank}
Temp. EGT Calcolata:   {egt_base:.1f}°C (basata su Blowdown di {blowdown:.1f}°)
Velocità Suono Calc.:  {wave_speed:.1f} m/s

GEOMETRIA SCARICO (7 SEZIONI):
• Tuned Length Costruttiva: {tuned_len_build:.1f} mm
• Diametro Pancia (Belly):  {belly_d:.1f} mm
• Diametro Spillo:          {stinger_d:.2f} mm

✓ Dati completi e raccordati. Esporta il file .JSON e aprilo nello Studio 2D.
"""
            self.txt_summary.delete("1.0", tk.END)
            self.txt_summary.insert(tk.END, summary_txt)
            self.btn_export.config(state=tk.NORMAL)

        except Exception as e:
            messagebox.showerror(
                "Errore di Calcolo", f"Controlla i parametri inseriti: {str(e)}"
            )

    def export_json(self):
        if not self.calculated_data:
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON Project File", "*.json")],
            initialfile=f"{self.calculated_data['project_name']}.json",
        )
        if filepath:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(self.calculated_data, f, indent=4)
            messagebox.showinfo(
                "Esportazione Completata",
                f"File di progetto salvato:\n{filepath}",
            )


if __name__ == "__main__":
    root = tk.Tk()
    app = ExhaustCalculatorApp(root)
    root.mainloop()
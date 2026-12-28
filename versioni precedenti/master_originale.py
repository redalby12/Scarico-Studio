import json
import math
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    import ezdxf
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdf_canvas
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


class ExhaustCalculatorApp:
    def __init__(self, parent, app2_ref=None):
        self.parent = parent
        self.app2_ref = app2_ref

        self.calculated_data = None
        self._build_ui()

    def _build_ui(self):
        style = ttk.Style()
        style.configure("Header.TLabelframe.Label", font=("Segoe UI", 10, "bold"), foreground="#1976D2")

        # --- FRAME PARAMETRI BASE ---
        frame_base = ttk.LabelFrame(self.parent, text=" Parametri Base Motore & Utilizzo ", style="Header.TLabelframe")
        frame_base.pack(fill=tk.X, padx=12, pady=6)

        self.var_cc = tk.StringVar(value="77.0")
        self.var_stroke = tk.StringVar(value="39.2")
        self.var_ex_dur = tk.StringVar(value="194")
        self.var_tr_dur = tk.StringVar(value="128")
        self.var_target_rpm = tk.StringVar(value="12500")
        self.var_ex_area = tk.StringVar(value="510")
        self.var_flange_d = tk.StringVar(value="28.0")
        self.var_mode = tk.StringVar(value="Pista / Racing")
        self.var_character = tk.StringVar(value="Bilanciato / Standard")

        grid_base = ttk.Frame(frame_base)
        grid_base.pack(fill=tk.X, padx=8, pady=6)

        self._grid_entry(grid_base, "Cilindrata (cc):", self.var_cc, 0, 0)
        self._grid_entry(grid_base, "Corsa Albero (mm):", self.var_stroke, 0, 2)
        self._grid_entry(grid_base, "Fasatura Scarico (°):", self.var_ex_dur, 1, 0)
        self._grid_entry(grid_base, "Fasatura Travasi (°):", self.var_tr_dur, 1, 2)
        self._grid_entry(grid_base, "Regime Picco Target (RPM):", self.var_target_rpm, 2, 0)
        self._grid_entry(grid_base, "Area Luce Scarico (mm²):", self.var_ex_area, 2, 2)
        self._grid_entry(grid_base, "Diametro Flangia (mm):", self.var_flange_d, 3, 0)

        ttk.Label(grid_base, text="Tipologia Utilizzo:", font=("Segoe UI", 9)).grid(row=3, column=2, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_base,
            textvariable=self.var_mode,
            values=["Strada Sportiva", "Pista / Racing", "Pista Extreme / Drag"],
            state="readonly",
            width=22,
        ).grid(row=3, column=3, sticky="w", padx=5, pady=4)

        # --- FRAME PARAMETRI AVANZATI & TERMODINAMICA ---
        frame_adv = ttk.LabelFrame(self.parent, text=" Parametri Avanzati & Termodinamica Reale ", style="Header.TLabelframe")
        frame_adv.pack(fill=tk.X, padx=12, pady=6)

        self.var_squish = tk.StringVar(value="0.8")
        self.var_material = tk.StringVar(value="Alluminio")
        self.var_cooling = tk.StringVar(value="Liquido (LC)")
        self.var_piston = tk.StringVar(value="Monofascia")
        self.var_crank_comp = tk.StringVar(value="Media / Sport (~1.35:1)")
        self.var_int_duct = tk.StringVar(value="40.0")
        self.var_target_diff_angle = tk.StringVar(value="8.5")

        grid_adv = ttk.Frame(frame_adv)
        grid_adv.pack(fill=tk.X, padx=8, pady=6)

        self._grid_entry(grid_adv, "Altezza Squish (mm):", self.var_squish, 0, 0)

        ttk.Label(grid_adv, text="Materiale Cilindro:", font=("Segoe UI", 9)).grid(row=0, column=2, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_adv,
            textvariable=self.var_material,
            values=["Alluminio", "Ghisa"],
            state="readonly",
            width=18,
        ).grid(row=0, column=3, sticky="w", padx=5, pady=4)

        ttk.Label(grid_adv, text="Raffreddamento:", font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_adv,
            textvariable=self.var_cooling,
            values=["Liquido (LC)", "Aria (AC)"],
            state="readonly",
            width=18,
        ).grid(row=1, column=1, sticky="w", padx=5, pady=4)

        ttk.Label(grid_adv, text="Tipo Pistone:", font=("Segoe UI", 9)).grid(row=1, column=2, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_adv,
            textvariable=self.var_piston,
            values=["Monofascia", "Bifascia"],
            state="readonly",
            width=18,
        ).grid(row=1, column=3, sticky="w", padx=5, pady=4)

        ttk.Label(grid_adv, text="Precompress. Carter:", font=("Segoe UI", 9)).grid(row=2, column=0, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_adv,
            textvariable=self.var_crank_comp,
            values=[
                "Bassa / Originale (~1.25:1)",
                "Media / Sport (~1.35:1)",
                "Alta / Spalle Piene (~1.50:1)",
            ],
            state="readonly",
            width=22,
        ).grid(row=2, column=1, sticky="w", padx=5, pady=4)

        self._grid_entry(grid_adv, "Lung. Condotto Int. (mm):", self.var_int_duct, 2, 2)
        self._grid_entry(grid_adv, "Angolo Target Diffus. (°):", self.var_target_diff_angle, 3, 0)

        ttk.Label(grid_adv, text="Carattere Erogazione:", font=("Segoe UI", 9)).grid(row=3, column=2, sticky="w", padx=5, pady=4)
        ttk.Combobox(
            grid_adv,
            textvariable=self.var_character,
            values=[
                "Tiro Ai Medi (Volume Maggiorato)",
                "Bilanciato / Standard",
                "Allungo Estremo (Volume Ridotto)",
            ],
            state="readonly",
            width=22,
        ).grid(row=3, column=3, sticky="w", padx=5, pady=4)

        # --- BOTTONE DI CALCOLO ---
        btn_calc = tk.Button(
            self.parent,
            text="CALCOLA MISURE ESPANSIONE",
            font=("Segoe UI", 11, "bold"),
            bg="#2196F3",
            fg="white",
            activebackground="#1565C0",
            activeforeground="white",
            bd=0,
            padx=15,
            pady=8,
            cursor="hand2",
            command=self.calculate_exhaust,
        )
        btn_calc.pack(pady=8, fill=tk.X, padx=20)

        # --- RISULTATI ---
        frame_out = ttk.LabelFrame(self.parent, text=" Risultati Calcolo Motore ", style="Header.TLabelframe")
        frame_out.pack(fill=tk.BOTH, expand=True, padx=12, pady=6)

        self.txt_summary = tk.Text(
            frame_out, font=("Consolas", 10), bg="#1E1E1E", fg="#00FFCC", insertbackground="white", bd=0, padx=10, pady=10
        )
        self.txt_summary.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.btn_export = tk.Button(
            self.parent,
            text="ESPORTA PROGETTO (.JSON) PER STUDIO SAGOMA 2D",
            font=("Segoe UI", 10, "bold"),
            bg="#4CAF50",
            fg="white",
            activebackground="#2E7D32",
            activeforeground="white",
            bd=0,
            pady=8,
            cursor="hand2",
            state=tk.DISABLED,
            command=self.export_json,
        )
        self.btn_export.pack(pady=8, fill=tk.X, padx=20)

    def _grid_entry(self, parent, label_text, variable, row, col):
        ttk.Label(parent, text=label_text, font=("Segoe UI", 9)).grid(row=row, column=col, sticky="w", padx=5, pady=4)
        ttk.Entry(parent, textvariable=variable, width=14).grid(row=row, column=col + 1, sticky="w", padx=5, pady=4)

    def set_parameters_from_data(self, data):
        params = data.get("parameters", {})
        if not params:
            return

        mapping = {
            "cc": self.var_cc,
            "stroke": self.var_stroke,
            "ex_dur": self.var_ex_dur,
            "tr_dur": self.var_tr_dur,
            "target_rpm": self.var_target_rpm,
            "ex_area": self.var_ex_area,
            "flange_d": self.var_flange_d,
            "int_duct": self.var_int_duct,
            "mode": self.var_mode,
            "character": self.var_character,
            "squish": self.var_squish,
            "material": self.var_material,
            "cooling": self.var_cooling,
            "piston": self.var_piston,
            "crank_comp": self.var_crank_comp,
            "target_diff_angle": self.var_target_diff_angle,
        }

        for key, var in mapping.items():
            if key in params:
                var.set(str(params[key]))

        self.calculate_exhaust(sync_to_app2=False)

    def calculate_exhaust(self, sync_to_app2=True):
        try:
            cc = float(self.var_cc.get().replace(",", "."))
            stroke = float(self.var_stroke.get().replace(",", "."))
            ex_dur = float(self.var_ex_dur.get().replace(",", "."))
            tr_dur = float(self.var_tr_dur.get().replace(",", "."))
            target_rpm = float(self.var_target_rpm.get().replace(",", "."))
            ex_area = float(self.var_ex_area.get().replace(",", "."))
            flange_d = float(self.var_flange_d.get().replace(",", "."))
            int_duct = float(self.var_int_duct.get().replace(",", "."))
            target_diff_angle = float(self.var_target_diff_angle.get().replace(",", "."))
            mode = self.var_mode.get()
            character = self.var_character.get()
            mat = self.var_material.get()
            cooling = self.var_cooling.get()
            piston = self.var_piston.get()
            crank = self.var_crank_comp.get()

            # --- TERMODINAMICA E VELOCITÀ DELL'ONDA ---
            blowdown = (ex_dur - tr_dur) / 2.0
            
            egt_flange = 580.0 + (blowdown * 3.2)
            if mat == "Ghisa":
                egt_flange += 20.0
            if cooling == "Aria (AC)":
                egt_flange += 25.0
            if piston == "Monofascia":
                egt_flange += 10.0

            if "Bassa" in crank:
                egt_flange -= 12.0
            elif "Alta" in crank:
                egt_flange += 18.0

            gamma = 1.323
            R_gas = 287.0
            wave_speed_flange = math.sqrt(gamma * R_gas * (egt_flange + 273.15)) * 0.95

            if mode == "Strada Sportiva":
                eff_rpm = target_rpm
                l_stinger_mult = 13.5
                k_belly = 6900.0
            elif mode == "Pista / Racing":
                eff_rpm = target_rpm + 250
                l_stinger_mult = 12.5
                k_belly = 7500.0
            else:
                eff_rpm = target_rpm + 650
                l_stinger_mult = 11.5
                k_belly = 8100.0

            if "Bassa" in crank:
                k_belly *= 0.985
            elif "Alta" in crank:
                k_belly *= 1.035

            if "Tiro Ai Medi" in character:
                k_belly *= 1.05
            elif "Allungo Estremo" in character:
                k_belly *= 0.95

            area_time_index = (ex_area * ex_dur * eff_rpm) / (cc * 1e5)
            at_correction = math.pow(max(0.8, min(1.2, area_time_index / 10.5)), 0.25)
            k_belly *= at_correction

            # --- ACCORDO ACUSTICO (TUNED LENGTH) ---
            tuned_len_theory = (ex_dur * wave_speed_flange * 1000.0) / (12.0 * eff_rpm)
            tuned_len_build = tuned_len_theory - int_duct

            # --- DIAMETRO PANCIA (BELLY) ---
            tuned_len_cm = tuned_len_theory / 10.0
            belly_area = (cc * k_belly) / tuned_len_cm
            belly_d = math.sqrt((belly_area * 4.0) / math.pi)

            min_belly = flange_d * 2.85
            if belly_d < min_belly:
                belly_d = min_belly

            # --- PROPORZIONAMENTO GEOMETRICO CORRETTO DELLE SEZIONI ---
            # 1. Header (Collettore): ~23% della lunghezza costruttiva
            header_pct = 0.23 if mode == "Pista / Racing" else (0.25 if mode == "Strada Sportiva" else 0.22)
            len_header = tuned_len_build * header_pct
            header_taper_angle = 2.2  
            d_header_end = flange_d + 2.0 * len_header * math.tan(math.radians(header_taper_angle / 2.0))

            # 2. Diffusore: ~40% della lunghezza costruttiva
            total_diff_len = tuned_len_build * 0.40
            len_head_trans = total_diff_len * 0.15
            len_diff_a = total_diff_len * 0.25
            len_diff_b = total_diff_len * 0.30
            len_diff_c = total_diff_len * 0.30

            # Profilo di espansione progressivo (Horn Curve)
            delta_d = belly_d - d_header_end
            curve_exp = 1.35
            d_head_trans = d_header_end + delta_d * (0.15 ** curve_exp)
            d_diff_a = d_header_end + delta_d * (0.40 ** curve_exp)
            d_diff_b = d_header_end + delta_d * (0.70 ** curve_exp)
            d_diff_c = belly_d

            # 3. Diametro e Lunghezza Spillo (Stinger)
            stinger_base_ratio = 0.65 if mode == "Pista / Racing" else 0.62
            stinger_area_corr = math.sqrt(ex_area / (cc * 5.0)) if cc > 0 else 1.0
            stinger_d = flange_d * stinger_base_ratio * max(0.90, min(1.10, stinger_area_corr))
            l_stinger = stinger_d * l_stinger_mult

            # 4. Controcono (Baffle)
            if "Tiro" in character:
                baffle_angle = 18.0
            elif "Allungo" in character:
                baffle_angle = 22.0
            else:
                baffle_angle = 20.0

            len_baffle = (belly_d - stinger_d) / (2.0 * math.tan(math.radians(baffle_angle / 2.0)))

            # 5. Ancoraggio della Pancia (L_tuned = IntDuct + Header + Diffuser + Belly + Baffle/2)
            len_belly = tuned_len_build - len_header - total_diff_len - (len_baffle / 2.0)

            # Controllo di sicurezza su lunghezze risicate
            if len_belly < 30.0:
                len_belly = 40.0
                total_diff_len = tuned_len_build - len_header - len_belly - (len_baffle / 2.0)
                len_head_trans = total_diff_len * 0.15
                len_diff_a = total_diff_len * 0.25
                len_diff_b = total_diff_len * 0.30
                len_diff_c = total_diff_len * 0.30
                d_head_trans = d_header_end + delta_d * (0.15 ** curve_exp)
                d_diff_a = d_header_end + delta_d * (0.40 ** curve_exp)
                d_diff_b = d_header_end + delta_d * (0.70 ** curve_exp)
                d_diff_c = belly_d

            def compute_section_angle(d1, d2, length):
                if length <= 0:
                    return 0.0
                return 2.0 * math.degrees(math.atan(abs(d2 - d1) / (2.0 * length)))

            angle_header = header_taper_angle
            angle_head_trans = compute_section_angle(d_header_end, d_head_trans, len_head_trans)
            angle_diff_a = compute_section_angle(d_header_end if len_head_trans <= 0 else d_head_trans, d_diff_a, len_diff_a)
            angle_diff_b = compute_section_angle(d_diff_a, d_diff_b, len_diff_b)
            angle_diff_c = compute_section_angle(d_diff_b, d_diff_c, len_diff_c)
            angle_baffle = compute_section_angle(belly_d, stinger_d, len_baffle)

            diffuser_included_angle = compute_section_angle(d_header_end, belly_d, total_diff_len)

            sections = [
                {
                    "name": "Header",
                    "d1": flange_d,
                    "d2": d_header_end,
                    "len": len_header,
                    "target_len": 30.0,
                    "bend": 0.0,
                    "angle": angle_header,
                },
                {
                    "name": "Header Trans",
                    "d1": d_header_end,
                    "d2": d_head_trans,
                    "len": len_head_trans,
                    "target_len": 15.0,
                    "bend": 0.0,
                    "angle": angle_head_trans,
                },
                {
                    "name": "Diffuser A",
                    "d1": d_head_trans,
                    "d2": d_diff_a,
                    "len": len_diff_a,
                    "target_len": 34.0,
                    "bend": 0.0,
                    "angle": angle_diff_a,
                },
                {
                    "name": "Diffuser B",
                    "d1": d_diff_a,
                    "d2": d_diff_b,
                    "len": len_diff_b,
                    "target_len": 35.0,
                    "bend": 0.0,
                    "angle": angle_diff_b,
                },
                {
                    "name": "Diffuser C",
                    "d1": d_diff_b,
                    "d2": d_diff_c,
                    "len": len_diff_c,
                    "target_len": 50.0,
                    "bend": 0.0,
                    "angle": angle_diff_c,
                },
                {
                    "name": "Belly",
                    "d1": belly_d,
                    "d2": belly_d,
                    "len": len_belly,
                    "target_len": 80.0,
                    "bend": 0.0,
                    "angle": 0.0,
                },
                {
                    "name": "Baffle",
                    "d1": belly_d,
                    "d2": stinger_d,
                    "len": len_baffle,
                    "target_len": 60.0,
                    "bend": 0.0,
                    "angle": angle_baffle,
                },
                {
                    "name": "Stinger",
                    "d1": stinger_d,
                    "d2": stinger_d,
                    "len": l_stinger,
                    "target_len": 100.0,
                    "bend": 0.0,
                    "angle": 0.0,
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
                    "ex_area": ex_area,
                    "flange_d": flange_d,
                    "int_duct": int_duct,
                    "mode": mode,
                    "character": character,
                    "squish": self.var_squish.get(),
                    "material": mat,
                    "cooling": cooling,
                    "piston": piston,
                    "crank_comp": crank,
                    "target_diff_angle": self.var_target_diff_angle.get(),
                },
                "results": {
                    "tuned_length_theory": tuned_len_theory,
                    "tuned_length_build": tuned_len_build,
                    "belly_diameter": belly_d,
                    "stinger_diameter": stinger_d,
                    "diffuser_angle": diffuser_included_angle,
                },
                "sections": sections,
            }

            angle_warning = ""
            if diffuser_included_angle < 5.0:
                angle_warning = "\n[AVVISO]: Angolo diffusore molto chiuso (< 5°)."
            elif diffuser_included_angle <= 12.0:
                angle_warning = "\n[PERFETTO]: Angolo e curva diffusore ideali per il flusso di scarico!"
            else:
                angle_warning = f"\n[ATTENZIONE]: Angolo diffusore medio di {diffuser_included_angle:.1f}° elevato! Rischio turbolenze."

            summary_txt = f"""=== MOTORE CALCOLO TERMODINAMICO AVANZATO 2T ===
Modalità: {mode} | Carattere: {character}
Cilindro / Raffr.: {mat} - {cooling} | Area Scarico: {ex_area:.1f} mm²
Pistone / Squish: {piston} ({self.var_squish.get()} mm) | Carter: {crank}
Blowdown: {blowdown:.1f}° | Indice Area-Time: {area_time_index:.2f}
------------------------------------------------------
Temp. EGT Flangia:     {egt_flange:.1f} °C
Velocità Suono Base:   {wave_speed_flange:.1f} m/s (Gamma: {gamma})
Regime Picco Effettivo:  {eff_rpm:.0f} RPM
Angolo Medio Diffus.:   {diffuser_included_angle:.2f}° {angle_warning}

GEOMETRIA DETTAGLIATA SEZIONI (DIAMETRO INIZIALE -> FINALE | LUNGHEZZA | ANGOLO):
• Header (Conico):     {flange_d:6.2f} mm -> {d_header_end:6.2f} mm | Lungh: {len_header:6.2f} mm | Angolo: {angle_header:6.2f}°
• Header Trans:        {d_header_end:6.2f} mm -> {d_head_trans:6.2f} mm | Lungh: {len_head_trans:6.2f} mm | Angolo: {angle_head_trans:6.2f}°
• Diffuser A:          {d_head_trans:6.2f} mm -> {d_diff_a:6.2f} mm | Lungh: {len_diff_a:6.2f} mm | Angolo: {angle_diff_a:6.2f}°
• Diffuser B:          {d_diff_a:6.2f} mm -> {d_diff_b:6.2f} mm | Lungh: {len_diff_b:6.2f} mm | Angolo: {angle_diff_b:6.2f}°
• Diffuser C:          {d_diff_b:6.2f} mm -> {d_diff_c:6.2f} mm | Lungh: {len_diff_c:6.2f} mm | Angolo: {angle_diff_c:6.2f}°
• Belly (Pancia):      {belly_d:6.2f} mm -> {belly_d:6.2f} mm | Lungh: {len_belly:6.2f} mm | Angolo:   0.00°
• Baffle (Cono Usc.):  {belly_d:6.2f} mm -> {stinger_d:6.2f} mm | Lungh: {len_baffle:6.2f} mm | Angolo: {angle_baffle:6.2f}°
• Stinger (Spillo):    {stinger_d:6.2f} mm -> {stinger_d:6.2f} mm | Lungh: {l_stinger:6.2f} mm | Angolo:   0.00°

RIEPILOGO ACCORDO ACUSTICO:
• Tuned Length Teorica:  {tuned_len_theory:6.2f} mm
• Tuned Length Costruttiva:{tuned_len_build:6.2f} mm
"""
            self.txt_summary.delete("1.0", tk.END)
            self.txt_summary.insert(tk.END, summary_txt)
            self.btn_export.config(state=tk.NORMAL)

            if sync_to_app2 and self.app2_ref:
                self.app2_ref.load_project_from_data(self.calculated_data, sync_app1=False)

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


class ExhaustPatternStudioApp:
    def __init__(self, parent, app1_ref=None):
        self.parent = parent
        self.app1_ref = app1_ref
        self.project_data = None
        self.sections_raw = []
        self.active_sections = []
        self.flat_patterns = []
        self.user_inputs = {}

        self._build_ui()

    def set_app1_ref(self, app1_ref):
        self.app1_ref = app1_ref

    def _build_ui(self):
        top_bar = ttk.Frame(self.parent)
        top_bar.pack(fill=tk.X, padx=10, pady=8)

        btn_load = tk.Button(
            top_bar,
            text="CARICA PROGETTO (.JSON)",
            font=("Segoe UI", 10, "bold"),
            bg="#1E88E5",
            fg="white",
            activebackground="#1565C0",
            activeforeground="white",
            bd=0,
            padx=12,
            pady=5,
            cursor="hand2",
            command=self.load_json_project,
        )
        btn_load.pack(side=tk.LEFT, padx=5)

        self.lbl_project_info = ttk.Label(
            top_bar,
            text="Nessun file caricato. Calcola o Carica un progetto per iniziare.",
            font=("Segoe UI", 9, "italic"),
            foreground="#555",
        )
        self.lbl_project_info.pack(side=tk.LEFT, padx=15)

        self.notebook = ttk.Notebook(self.parent)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab_bend = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_bend, text="Segment Cutting & Bends")

        self.tab_patterns = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_patterns, text="Cone Cut Patterns (DXF / Print 1:1)")

        self._build_tab_bend()
        self._build_tab_patterns()

    def load_project_from_data(self, data, sync_app1=True):
        self.project_data = data
        self.sections_raw = self.project_data.get("sections", [])
        proj_name = self.project_data.get("project_name", "Progetto 2T")
        self.lbl_project_info.config(
            text=f"Progetto Attivo: {proj_name}",
            foreground="#2E7D32",
        )
        self.user_inputs.clear()

        if sync_app1 and self.app1_ref:
            self.app1_ref.set_parameters_from_data(data)

        self.rebuild_sections_list()
        self.draw_2d_preview()

    def load_json_project(self):
        filepath = filedialog.askopenfilename(filetypes=[("JSON Project Files", "*.json")])
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.load_project_from_data(data, sync_app1=True)
            self.lbl_project_info.config(text=f"Progetto Caricato: {data.get('project_name', '')} | {filepath}")
        except Exception as e:
            messagebox.showerror("Errore Caricamento", f"Impossibile leggere il file: {str(e)}")

    def _build_tab_bend(self):
        self.left_frame = ttk.Frame(self.tab_bend, width=350)
        self.left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        self.canvas_controls = tk.Canvas(self.left_frame, width=330, borderwidth=0, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self.left_frame, orient="vertical", command=self.canvas_controls.yview)
        self.panel_controls = ttk.Frame(self.canvas_controls)

        self.panel_controls.bind(
            "<Configure>",
            lambda e: self.canvas_controls.configure(scrollregion=self.canvas_controls.bbox("all")),
        )

        self.canvas_controls.create_window((0, 0), window=self.panel_controls, anchor="nw")
        self.canvas_controls.configure(yscrollcommand=self.scrollbar.set)
        self.canvas_controls.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.panel_canvas = ttk.Frame(self.tab_bend)
        self.panel_canvas.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=5, pady=5)

        lbl_title = ttk.Label(self.panel_canvas, text="2D Segment Cut & Bend Preview", font=("Segoe UI", 11, "bold"))
        lbl_title.pack(anchor="w", pady=5)

        self.canvas_2d = tk.Canvas(self.panel_canvas, bg="#ffffff")
        self.canvas_2d.pack(expand=True, fill=tk.BOTH)
        self.canvas_2d.bind("<Configure>", lambda e: self.draw_2d_preview())

    def save_current_user_inputs(self):
        if hasattr(self, "control_vars"):
            for item in self.control_vars:
                sec_name = item["sec"]["name"]
                self.user_inputs[sec_name] = {
                    "tlen": item["var_tlen"].get(),
                    "bend": item["var_bend"].get(),
                }

    def rebuild_sections_list(self):
        if not self.sections_raw:
            return

        self.save_current_user_inputs()

        if not hasattr(self, "var_bevel_start"):
            self.var_bevel_start = tk.BooleanVar(value=False)
            self.var_bevel_end = tk.BooleanVar(value=False)
            self.var_bevel_start_w = tk.StringVar(value="20")
            self.var_bevel_end_w = tk.StringVar(value="20")

        add_start = self.var_bevel_start.get()
        add_end = self.var_bevel_end.get()

        try:
            w_start = float(self.var_bevel_start_w.get().replace(",", "."))
        except ValueError:
            w_start = 20.0

        try:
            w_end = float(self.var_bevel_end_w.get().replace(",", "."))
        except ValueError:
            w_end = 20.0

        self.active_sections = []
        belly_raw = next((s for s in self.sections_raw if s["name"] == "Belly"), None)
        orig_belly_len = belly_raw["len"] if belly_raw else 100.0

        for sec in self.sections_raw:
            name = sec["name"]
            if name == "Belly":
                sub_len = 0.0
                if add_start:
                    sub_len += w_start
                if add_end:
                    sub_len += w_end
                actual_belly_len = max(10.0, orig_belly_len - sub_len)

                if add_start:
                    diff_c = next((s for s in self.sections_raw if s["name"] == "Diffuser C"), sec)
                    self.active_sections.append({
                        "name": "Belly Start Bevel", "d1": diff_c["d2"], "d2": sec["d1"],
                        "len": w_start, "target_len": 20.0, "bend": 0.0, "angle": 0.0,
                    })

                belly_copy = dict(sec)
                belly_copy["len"] = actual_belly_len
                self.active_sections.append(belly_copy)

                if add_end:
                    baffle_sec = next((s for s in self.sections_raw if s["name"] == "Baffle"), sec)
                    self.active_sections.append({
                        "name": "Belly End Bevel", "d1": sec["d2"], "d2": baffle_sec["d1"],
                        "len": w_end, "target_len": 20.0, "bend": 0.0, "angle": 0.0,
                    })
            else:
                self.active_sections.append(dict(sec))

        self._build_sidebar_controls()

    def _build_sidebar_controls(self):
        for child in self.panel_controls.winfo_children():
            child.destroy()

        frame_bevels = ttk.LabelFrame(self.panel_controls, text="Belly Transition Bevels")
        frame_bevels.pack(fill=tk.X, padx=5, pady=5)

        cb1 = ttk.Checkbutton(
            frame_bevels, text="Add Start Bevel (Diffuser C → Belly)",
            variable=self.var_bevel_start, command=self.on_bevel_change,
        )
        cb1.pack(anchor="w", padx=5, pady=2)

        r_bw1 = ttk.Frame(frame_bevels)
        r_bw1.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw1, text="Bevel Width (mm):", font=("Segoe UI", 8)).pack(side=tk.LEFT)
        e_bw1 = ttk.Entry(r_bw1, textvariable=self.var_bevel_start_w, width=6)
        e_bw1.pack(side=tk.LEFT, padx=5)
        e_bw1.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        cb2 = ttk.Checkbutton(
            frame_bevels, text="Add End Bevel (Belly → Baffle)",
            variable=self.var_bevel_end, command=self.on_bevel_change,
        )
        cb2.pack(anchor="w", padx=5, pady=2)

        r_bw2 = ttk.Frame(frame_bevels)
        r_bw2.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw2, text="Bevel Width (mm):", font=("Segoe UI", 8)).pack(side=tk.LEFT)
        e_bw2 = ttk.Entry(r_bw2, textvariable=self.var_bevel_end_w, width=6)
        e_bw2.pack(side=tk.LEFT, padx=5)
        e_bw2.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        self.control_vars = []

        for sec in self.active_sections:
            sec_name = sec["name"]
            sec_frame = ttk.LabelFrame(self.panel_controls, text=sec_name)
            sec_frame.pack(fill=tk.X, padx=5, pady=4)

            r1 = ttk.Frame(sec_frame)
            r1.pack(fill=tk.X, padx=2, pady=2)

            saved = self.user_inputs.get(sec_name, {})
            val_tlen = saved.get("tlen", f"{sec.get('target_len', sec['len']/2):.1f}")
            val_bend = saved.get("bend", f"{sec.get('bend', 0.0):.1f}")

            ttk.Label(r1, text="Target Len (mm):", font=("Segoe UI", 8)).grid(row=0, column=0, sticky="w")
            var_tlen = tk.StringVar(value=val_tlen)
            e_tlen = ttk.Entry(r1, textvariable=var_tlen, width=6)
            e_tlen.grid(row=1, column=0, padx=2)

            ttk.Label(r1, text="Bend (°):", font=("Segoe UI", 8)).grid(row=0, column=1, sticky="w")
            var_bend = tk.StringVar(value=val_bend)
            e_bend = ttk.Entry(r1, textvariable=var_bend, width=5)
            e_bend.grid(row=1, column=1, padx=2)

            lbl_info = ttk.Label(sec_frame, text="", font=("Segoe UI", 7), foreground="#555")
            lbl_info.pack(anchor="w", padx=2, pady=2)

            item_ctrl = {"sec": sec, "var_tlen": var_tlen, "var_bend": var_bend, "lbl_info": lbl_info}
            self.control_vars.append(item_ctrl)

            var_tlen.trace_add("write", lambda *args: self.draw_2d_preview())
            var_bend.trace_add("write", lambda *args: self.draw_2d_preview())

    def on_bevel_change(self):
        self.rebuild_sections_list()
        self.draw_2d_preview()

    def _compute_exhaust_geometry(self):
        pieces_meta = []
        total_pre_belly_bend = 0.0
        for item in self.control_vars:
            sec_name = item["sec"]["name"]
            if sec_name == "Belly":
                break
            try:
                total_pre_belly_bend += float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                pass

        for item in self.control_vars:
            sec = item["sec"]
            try:
                t_len = max(2.0, float(item["var_tlen"].get().replace(",", ".")))
            except ValueError:
                t_len = 30.0

            try:
                bend_deg = float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                bend_deg = 0.0

            total_len = sec["len"]
            pcs = max(1, round(total_len / t_len))
            seg_len = total_len / pcs
            d1, d2 = sec["d1"], sec["d2"]
            piece_bend = bend_deg / pcs if pcs > 0 else 0.0

            item["lbl_info"].config(text=f"Total: {total_len:.1f}mm | Pcs: {pcs} | Bend/pc: {piece_bend:.1f}°")

            for p in range(pcs):
                d_start = d1 + (d2 - d1) * (p / pcs)
                d_end = d1 + (d2 - d1) * ((p + 1) / pcs)
                pieces_meta.append({
                    "sec_name": sec["name"], "seg_len": seg_len,
                    "r1": d_start / 2.0, "r2": d_end / 2.0,
                    "bend_deg": piece_bend, "pcs": pcs,
                })

        if not pieces_meta:
            return []

        curr_angle = -math.radians(total_pre_belly_bend)
        piece_tangents = []

        for pm in pieces_meta:
            b_rad = math.radians(pm["bend_deg"])
            piece_tangents.append(curr_angle + b_rad / 2.0)
            curr_angle += b_rad

        curr_x, curr_y = 0.0, 0.0
        curr_angle = -math.radians(total_pre_belly_bend)
        joint_centers = [(curr_x, curr_y)]

        for pm in pieces_meta:
            b_rad = math.radians(pm["bend_deg"])
            seg_len = pm["seg_len"]
            mid_angle = curr_angle + b_rad / 2.0
            next_x = curr_x + math.cos(mid_angle) * seg_len
            next_y = curr_y + math.sin(mid_angle) * seg_len
            curr_angle += b_rad
            curr_x, curr_y = next_x, next_y
            joint_centers.append((curr_x, curr_y))

        num_joints = len(joint_centers)
        joint_normals = []

        for j in range(num_joints):
            if j == 0:
                t_out = piece_tangents[0]
                nx, ny = -math.sin(t_out), math.cos(t_out)
            elif j == num_joints - 1:
                t_in = piece_tangents[-1]
                nx, ny = -math.sin(t_in), math.cos(t_in)
            else:
                t_prev = piece_tangents[j - 1]
                t_next = piece_tangents[j]
                v1_x, v1_y = math.cos(t_prev), math.sin(t_prev)
                v2_x, v2_y = math.cos(t_next), math.sin(t_next)
                bx = v1_x + v2_x
                by = v1_y + v2_y
                b_len = math.hypot(bx, by)
                if b_len > 1e-6:
                    bx /= b_len; by /= b_len
                else:
                    bx, by = v1_x, v1_y
                nx, ny = -by, bx
            joint_normals.append((nx, ny))

        all_segments = []
        for i, pm in enumerate(pieces_meta):
            cx_start, cy_start = joint_centers[i]
            cx_end, cy_end = joint_centers[i + 1]
            r1, r2 = pm["r1"], pm["r2"]
            n1_x, n1_y = joint_normals[i]
            n2_x, n2_y = joint_normals[i + 1]
            p1_top = (cx_start + n1_x * r1, cy_start + n1_y * r1)
            p1_bot = (cx_start - n1_x * r1, cy_start - n1_y * r1)
            p2_top = (cx_end + n2_x * r2, cy_end + n2_y * r2)
            p2_bot = (cx_end - n2_x * r2, cy_end - n2_y * r2)

            miter_angle_rad = math.radians(pm["bend_deg"]) / 2.0

            all_segments.append({
                "sec_name": pm["sec_name"], "p1_top": p1_top, "p1_bot": p1_bot,
                "p2_top": p2_top, "p2_bot": p2_bot, "center_start": (cx_start, cy_start),
                "center_end": (cx_end, cy_end), "r1": r1, "r2": r2, "seg_len": pm["seg_len"],
                "miter_rad": miter_angle_rad, "pcs": pm["pcs"],
            })

        return all_segments

    def draw_2d_preview(self):
        if not hasattr(self, "control_vars") or not self.control_vars:
            return

        self.canvas_2d.delete("all")
        w = self.canvas_2d.winfo_width() or 950
        h = self.canvas_2d.winfo_height() or 650

        segments = self._compute_exhaust_geometry()
        if not segments:
            return

        def raw_map(pt): return (-pt[0], -pt[1])

        raw_pts = []
        for seg in segments:
            for pt in [seg["p1_top"], seg["p1_bot"], seg["p2_top"], seg["p2_bot"], seg["center_start"], seg["center_end"]]:
                raw_pts.append(raw_map(pt))

        min_x = min(p[0] for p in raw_pts)
        max_x = max(p[0] for p in raw_pts)
        min_y = min(p[1] for p in raw_pts)
        max_y = max(p[1] for p in raw_pts)

        range_x = max(10.0, max_x - min_x)
        range_y = max(10.0, max_y - min_y)

        padding = 80
        scale_x = (w - 2 * padding) / range_x
        scale_y = (h - 2 * padding) / range_y
        scale = min(scale_x, scale_y)

        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt):
            rx, ry = raw_map(pt)
            return (rx * scale + offset_x, ry * scale + offset_y)

        for seg in segments:
            p1t, p2t, p2b, p1b = map_pt(seg["p1_top"]), map_pt(seg["p2_top"]), map_pt(seg["p2_bot"]), map_pt(seg["p1_bot"])
            poly_coords = [p1t[0], p1t[1], p2t[0], p2t[1], p2b[0], p2b[1], p1b[0], p1b[1]]
            self.canvas_2d.create_polygon(poly_coords, fill="#E8F0FE", outline="#1A73E8", width=1.5)
            self.canvas_2d.create_line(p2t[0], p2t[1], p2b[0], p2b[1], fill="#1565C0", width=1.2)

        for seg in segments:
            cs, ce = map_pt(seg["center_start"]), map_pt(seg["center_end"])
            self.canvas_2d.create_line(cs[0], cs[1], ce[0], ce[1], fill="#D81B60", width=1.5, dash=(4, 4))

        first_seg, last_seg = segments[0], segments[-1]
        collettore_pt = map_pt(first_seg["center_start"])

        belly_segs = [s for s in segments if "Belly" in s["sec_name"]]
        pancia_pt = map_pt(belly_segs[len(belly_segs) // 2]["center_start"]) if belly_segs else map_pt(last_seg["center_end"])

        self.canvas_2d.create_line(collettore_pt[0], collettore_pt[1], pancia_pt[0], collettore_pt[1], fill="#7B1FA2", width=1, dash=(2, 2))
        self.canvas_2d.create_line(pancia_pt[0], collettore_pt[1], pancia_pt[0], pancia_pt[1], fill="#7B1FA2", width=1, dash=(2, 2))

        dist_x = abs(pancia_pt[0] - collettore_pt[0]) / scale
        dist_y = abs(pancia_pt[1] - collettore_pt[1]) / scale

        self.canvas_2d.create_text((collettore_pt[0] + pancia_pt[0]) / 2, collettore_pt[1] - 12, text=f"X: {dist_x:.1f} mm", fill="#7B1FA2", font=("Segoe UI", 9, "bold"))
        self.canvas_2d.create_text(pancia_pt[0] + 45, (collettore_pt[1] + pancia_pt[1]) / 2, text=f"Y: {dist_y:.1f} mm", fill="#7B1FA2", font=("Segoe UI", 9, "bold"))

        total_bend_deg = 0.0
        for item in self.control_vars:
            try:
                total_bend_deg += float(item["var_bend"].get().replace(",", "."))
            except ValueError:
                pass

        arc_center = collettore_pt
        extent_angle = min(360.0, max(0.0, total_bend_deg))

        self.canvas_2d.create_arc(arc_center[0] - 40, arc_center[1] - 40, arc_center[0] + 40, arc_center[1] + 40, start=0, extent=extent_angle, outline="#FB8C00", width=1.5, style=tk.ARC, dash=(3, 3))
        self.canvas_2d.create_text(arc_center[0] + 20, arc_center[1] - 50, text=f"{total_bend_deg:.1f}°", fill="#FB8C00", font=("Segoe UI", 9, "bold"))

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(20, 20, text=f"Sviluppo Totale Asse: {total_mm:.1f} mm", anchor="nw", fill="#D81B60", font=("Segoe UI", 10, "bold"))

        self._generate_flat_patterns_from_segments(segments)

    def _build_tab_patterns(self):
        self.panel_pat_list = ttk.Frame(self.tab_patterns, width=300)
        self.panel_pat_list.pack(side=tk.LEFT, fill=tk.Y, padx=10, pady=10)

        self.panel_pat_view = ttk.Frame(self.tab_patterns)
        self.panel_pat_view.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=10, pady=10)

        ttk.Label(self.panel_pat_list, text="Select Cone Segment", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=5)

        self.lst_pieces = tk.Listbox(self.panel_pat_list, font=("Consolas", 10), bg="#F8F9FA", fg="#212529", selectbackground="#90CAF9", bd=1)
        self.lst_pieces.pack(fill=tk.BOTH, expand=True, pady=5)
        self.lst_pieces.bind("<<ListboxSelect>>", self._on_pattern_selected)

        btn_print_sel = tk.Button(
            self.panel_pat_list, text="Print Selected Pattern (1:1)", bg="#3F51B5", fg="white", activebackground="#303F9F",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_pdf_1to1
        )
        btn_print_sel.pack(fill=tk.X, pady=3)

        btn_dxf_sel = tk.Button(
            self.panel_pat_list, text="Export Selected (.DXF)", bg="#00ACC1", fg="white", activebackground="#00838F",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_selected_dxf
        )
        btn_dxf_sel.pack(fill=tk.X, pady=3)

        btn_dxf_all = tk.Button(
            self.panel_pat_list, text="Export All Patterns (.DXF)", bg="#2E7D32", fg="white", activebackground="#1B5E20",
            activeforeground="white", bd=0, font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2", command=self.export_dxf
        )
        btn_dxf_all.pack(fill=tk.X, pady=3)

        self.canvas_pattern = tk.Canvas(self.panel_pat_view, bg="#ffffff")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind("<Configure>", lambda e: self._redraw_selected_pattern())

    def _generate_flat_patterns_from_segments(self, segments):
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)

        counts = {}
        for seg in segments:
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            idx = counts[name]

            r1, r2, seg_len, miter = seg["r1"], seg["r2"], seg["seg_len"], seg["miter_rad"]
            p1_center = ((seg["p1_top"][0] + seg["p1_bot"][0])/2, (seg["p1_top"][1] + seg["p1_bot"][1])/2)
            p2_center = ((seg["p2_top"][0] + seg["p2_bot"][0])/2, (seg["p2_top"][1] + seg["p2_bot"][1])/2)
            slant_h = math.sqrt((p2_center[0] - p1_center[0])**2 + (p2_center[1] - p1_center[1])**2)
            if slant_h < 0.1:
                slant_h = math.sqrt((r2 - r1) ** 2 + seg_len**2)

            is_cylinder = abs(r2 - r1) < 0.01

            if is_cylinder:
                R_outer, unrolled_angle, R_in, R_out = r1, 0.0, 0.0, seg_len
            else:
                diff_r = abs(r2 - r1)
                slant_apex = (slant_h * max(r1, r2)) / diff_r
                
                if r1 < r2:
                    R_in = slant_apex - slant_h
                    R_out = slant_apex
                else:
                    R_in = slant_apex
                    R_out = slant_apex + slant_h

                apex_angle = math.atan2(diff_r, seg_len)
                unrolled_angle = 360.0 * math.sin(apex_angle)

            name_piece = f"{name} - Piece {idx}"

            pat_item = {
                "name": name_piece, "r1": r1, "r2": r2, "R_inner": R_in, "R_outer": R_out,
                "angle_deg": unrolled_angle if not is_cylinder else 0.0,
                "miter_rad": miter, "seg_len": slant_h if not is_cylinder else seg_len,
                "is_cylinder": is_cylinder,
            }
            self.flat_patterns.append(pat_item)
            self.lst_pieces.insert(tk.END, name_piece)

        if self.flat_patterns and self.lst_pieces.size() > 0:
            self.lst_pieces.selection_set(0)
            self._redraw_selected_pattern()

    def _on_pattern_selected(self, event):
        self._redraw_selected_pattern()

    def _redraw_selected_pattern(self):
        sel = self.lst_pieces.curselection()
        if not sel or not self.flat_patterns: return
        pat = self.flat_patterns[sel[0]]

        self.canvas_pattern.delete("all")
        w = self.canvas_pattern.winfo_width() or 700
        h = self.canvas_pattern.winfo_height() or 550

        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            width_rect = 2 * math.pi * R
            if miter == 0.0:
                raw_poly = [(0, 0), (width_rect, 0), (width_rect, L), (0, L)]
            else:
                num_pts = 120
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = theta * R + math.pi * R
                    y_top = L / 2.0 + R * math.tan(miter) * math.cos(theta)
                    y_bot = -L / 2.0 - R * math.tan(miter) * math.cos(theta)
                    pts_top.append((x, y_top))
                    pts_bottom.append((x, y_bot))
                raw_poly = pts_top + list(reversed(pts_bottom))
        else:
            phi_total = math.radians(pat["angle_deg"])
            miter = pat["miter_rad"]
            num_pts = 120
            pts_outer, pts_inner = [], []
            R_in, R_out = pat["R_inner"], pat["R_outer"]

            diff_r = abs(pat["r2"] - pat["r1"])
            sin_apex = max(1e-4, math.sin(math.atan2(diff_r, pat["seg_len"])))

            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex

                r_out_i = R_out + (pat["r2"] * math.tan(miter) * math.cos(theta_3d))
                pts_outer.append((r_out_i * math.sin(theta_dev), -r_out_i * math.cos(theta_dev)))

                r_in_i = R_in - (pat["r1"] * math.tan(miter) * math.cos(theta_3d))
                pts_inner.append((r_in_i * math.sin(theta_dev), -r_in_i * math.cos(theta_dev)))

            raw_poly = pts_outer + list(reversed(pts_inner))

        min_x, max_x = min(p[0] for p in raw_poly), max(p[0] for p in raw_poly)
        min_y, max_y = min(p[1] for p in raw_poly), max(p[1] for p in raw_poly)
        range_x, range_y = max(10.0, max_x - min_x), max(10.0, max_y - min_y)
        padding = 90
        scale_x, scale_y = (w - 2 * padding) / range_x, (h - 2 * padding) / range_y
        scale = min(scale_x, scale_y)
        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt): return (pt[0] * scale + offset_x, pt[1] * scale + offset_y)
        scaled_poly_flat = []
        for pt in raw_poly: scaled_poly_flat.extend(map_pt(pt))

        if pat.get("is_cylinder", False):
            self.canvas_pattern.create_polygon(scaled_poly_flat, outline="#1A73E8", fill="#E8F0FE", width=2)
            info_txt = f"Sviluppo Lamiera (Cilindro):\n- Circonferenza: {2 * math.pi * pat['r1']:.2f} mm\n- Lunghezza Asse: {pat['seg_len']:.2f} mm\n- Angolo Miter: {math.degrees(pat['miter_rad']):.2f}°"
        else:
            self.canvas_pattern.create_polygon(scaled_poly_flat, fill="#FEFBE9", outline="#6D4C41", width=2)
            info_txt = f"Sviluppo Lamiera (Tronco di Cono):\n- Angolo Sviluppo: {pat['angle_deg']:.2f}°\n- Raggio Interno (R1): {pat['R_inner']:.2f} mm\n- Raggio Esterno (R2): {pat['R_outer']:.2f} mm\n- Angolo Miter: {math.degrees(pat['miter_rad']):.2f}°"

        self.canvas_pattern.create_text(30, 20, text=f"Flat Sheet Metal Unrolled Pattern: {pat['name']}", anchor="nw", font=("Segoe UI", 11, "bold"), fill="#1565C0")
        self.canvas_pattern.create_text(30, 45, text=info_txt, anchor="nw", font=("Segoe UI", 9, "bold"), fill="#37474F")

    def _create_dxf_doc(self):
        doc = ezdxf.new("R2010")
        doc.header['$MEASUREMENT'] = 1
        doc.header['$INSUNITS'] = 4
        return doc

    def export_selected_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        sel = self.lst_pieces.curselection()
        if not sel: return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".dxf",
            initialfile=f"{pat['name'].replace(' ', '_')}.dxf",
            filetypes=[("DXF Files", "*.dxf")],
        )
        if not filepath: return

        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        self._add_pattern_to_dxf_space(msp, pat, 0)
        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"File salvato con successo:\n{filepath}")

    def export_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        filepath = filedialog.asksaveasfilename(defaultextension=".dxf", filetypes=[("DXF Files", "*.dxf")])
        if not filepath: return

        doc = self._create_dxf_doc()
        msp = doc.modelspace()
        offset_x = 0

        for pat in self.flat_patterns:
            self._add_pattern_to_dxf_space(msp, pat, offset_x)
            offset_x += (2 * math.pi * pat["r1"] if pat.get("is_cylinder", False) else pat["R_outer"]) * 1.2 + 50.0

        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"Tutti i pattern esportati in:\n{filepath}")

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x):
        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            if miter == 0.0:
                w_rect = 2 * math.pi * R
                pts = [(offset_x, 0), (offset_x + w_rect, 0), (offset_x + w_rect, L), (offset_x, L)]
            else:
                num_pts = 100
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = offset_x + theta * R + math.pi * R
                    y_top = L / 2.0 + R * math.tan(miter) * math.cos(theta)
                    y_bot = -L / 2.0 - R * math.tan(miter) * math.cos(theta)
                    pts_top.append((x, y_top))
                    pts_bottom.append((x, y_bot))
                pts = pts_top + list(reversed(pts_bottom))
            msp.add_lwpolyline(pts, close=True)
            return

        phi_total = math.radians(pat["angle_deg"])
        miter = pat["miter_rad"]
        num_pts = 100
        pts_outer, pts_inner = [], []
        diff_r = abs(pat["r2"] - pat["r1"])
        sin_apex = max(1e-4, math.sin(math.atan2(diff_r, pat["seg_len"])))

        for i in range(num_pts + 1):
            t = i / num_pts
            theta_dev = -phi_total / 2.0 + t * phi_total
            theta_3d = theta_dev / sin_apex
            r_out_i = pat["R_outer"] + (pat["r2"] * math.tan(miter) * math.cos(theta_3d))
            pts_outer.append((offset_x + r_out_i * math.sin(theta_dev), r_out_i * math.cos(theta_dev)))

        for i in range(num_pts, -1, -1):
            t = i / num_pts
            theta_dev = -phi_total / 2.0 + t * phi_total
            theta_3d = theta_dev / sin_apex
            r_in_i = pat["R_inner"] - (pat["r1"] * math.tan(miter) * math.cos(theta_3d))
            pts_inner.append((offset_x + r_in_i * math.sin(theta_dev), r_in_i * math.cos(theta_dev)))

        msp.add_lwpolyline(pts_outer + pts_inner, close=True)

    def export_pdf_1to1(self):
        if not HAS_REPORTLAB:
            messagebox.showerror("Errore Libreria", "Installare reportlab con: pip install reportlab")
            return
        sel = self.lst_pieces.curselection()
        if not sel: return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{pat['name'].replace(' ', '_')}_1to1.pdf",
            filetypes=[("PDF Files", "*.pdf")],
        )
        if not filepath: return

        mm_to_pt = 2.83464577
        c = pdf_canvas.Canvas(filepath, pagesize=A4)
        page_width, page_height = A4

        c.setFont("Helvetica-Bold", 11)
        c.drawString(40, page_height - 35, f"2-Stroke Exhaust Pattern 1:1 Scale: {pat['name']}")
        c.setFont("Helvetica", 9)
        if pat.get("is_cylinder", False):
            c.drawString(40, page_height - 50, f"Circonferenza: {2 * math.pi * pat['r1']:.2f} mm | Lunghezza: {pat['seg_len']:.2f} mm")
        else:
            c.drawString(40, page_height - 50, f"Raggio Interno: {pat['R_inner']:.2f} mm | Raggio Esterno: {pat['R_outer']:.2f} mm | Angolo: {pat['angle_deg']:.2f}°")

        cx, cy = page_width / 2.0, page_height / 2.0 + 20

        if pat.get("is_cylinder", False):
            R, L, miter = pat["r1"], pat["seg_len"], pat["miter_rad"]
            if miter == 0.0:
                w_rect, h_rect = 2 * math.pi * R * mm_to_pt, L * mm_to_pt
                c.rect(cx - w_rect / 2.0, cy - h_rect / 2.0, w_rect, h_rect, stroke=1, fill=0)
            else:
                num_pts = 100
                path = c.beginPath()
                first = True
                pts_top, pts_bottom = [], []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = cx + theta * R * mm_to_pt
                    pts_top.append((x, cy + (L / 2.0 + R * math.tan(miter) * math.cos(theta)) * mm_to_pt))
                    pts_bottom.append((x, cy + (-L / 2.0 - R * math.tan(miter) * math.cos(theta)) * mm_to_pt))
                for pt in pts_top:
                    path.moveTo(pt[0], pt[1]) if first else path.lineTo(pt[0], pt[1])
                    first = False
                for pt in reversed(pts_bottom): path.lineTo(pt[0], pt[1])
                path.close()
                c.drawPath(path, stroke=1, fill=0)
        else:
            phi_total = math.radians(pat["angle_deg"])
            miter = pat["miter_rad"]
            num_pts = 100
            path = c.beginPath()
            sin_apex = max(1e-4, math.sin(math.atan2(abs(pat["r2"] - pat["r1"]), pat["seg_len"])))

            first = True
            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_out_i = (pat["R_outer"] + pat["r2"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                x, y = cx + r_out_i * math.sin(theta_dev), cy - r_out_i * math.cos(theta_dev)
                path.moveTo(x, y) if first else path.lineTo(x, y)
                first = False

            for i in range(num_pts, -1, -1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_in_i = (pat["R_inner"] - pat["r1"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                path.lineTo(cx + r_in_i * math.sin(theta_dev), cy - r_in_i * math.cos(theta_3d))

            path.close()
            c.drawPath(path, stroke=1, fill=0)

        c.showPage()
        c.save()
        messagebox.showinfo("Export PDF 1:1", f"PDF in scala 1:1 generato con successo:\n{filepath}")


class CombinedApp:
    def __init__(self, root):
        root.title("2T Exhaust Designer & 2D Pattern Studio Pro")
        root.geometry("1400x900")
        root.minsize(1200, 750)

        style = ttk.Style()
        style.theme_use("clam")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab1 = ttk.Frame(self.notebook)
        self.tab2 = ttk.Frame(self.notebook)

        self.notebook.add(self.tab1, text="1. Calcolatore Termodinamico Motore")
        self.notebook.add(self.tab2, text="2. Sviluppo Sagome & Esportazione 2D")

        self.app2 = ExhaustPatternStudioApp(self.tab2)
        self.app1 = ExhaustCalculatorApp(self.tab1, self.app2)
        self.app2.set_app1_ref(self.app1)


if __name__ == "__main__":
    root = tk.Tk()
    app = CombinedApp(root)
    root.mainloop()
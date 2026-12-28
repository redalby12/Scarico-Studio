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


class ExhaustPatternStudioApp:

    def __init__(self, root):
        self.root = root
        self.root.title("2. 2T Exhaust Pattern Studio & 2D Bend Visualizer")
        self.root.geometry("1380x880")
        self.root.minsize(1100, 700)

        self.style = ttk.Style()
        self.style.theme_use("clam")

        self.project_data = None
        self.sections_raw = []
        self.active_sections = []
        self.flat_patterns = []

        self.user_inputs = {}

        self._build_ui()

    def _build_ui(self):
        top_bar = ttk.Frame(self.root)
        top_bar.pack(fill=tk.X, padx=10, pady=5)

        btn_load = tk.Button(
            top_bar,
            text="CARICA PROGETTO (.JSON)",
            font=("Arial", 10, "bold"),
            bg="#2196F3",
            fg="white",
            command=self.load_json_project,
        )
        btn_load.pack(side=tk.LEFT, padx=5)

        self.lbl_project_info = ttk.Label(
            top_bar,
            text="Nessun file caricato. Clicca su 'CARICA PROGETTO' per iniziare.",
            font=("Arial", 9, "italic"),
            foreground="#555",
        )
        self.lbl_project_info.pack(side=tk.LEFT, padx=15)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab_bend = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_bend, text="Segment Cutting & Bends")

        self.tab_patterns = ttk.Frame(self.notebook)
        self.notebook.add(
            self.tab_patterns, text="Cone Cut Patterns (DXF / Print 1:1)"
        )

        self._build_tab_bend()
        self._build_tab_patterns()

    def load_json_project(self):
        filepath = filedialog.askopenfilename(
            filetypes=[("JSON Project Files", "*.json")]
        )
        if not filepath:
            return

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                self.project_data = json.load(f)

            self.sections_raw = self.project_data.get("sections", [])
            proj_name = self.project_data.get("project_name", "Progetto 2T")
            self.lbl_project_info.config(
                text=f"Progetto Caricato: {proj_name} | {filepath}",
                foreground="#008000",
            )

            self.user_inputs.clear()
            self.rebuild_sections_list()
            self.draw_2d_preview()
        except Exception as e:
            messagebox.showerror(
                "Errore Caricamento", f"Impossibile leggere il file: {str(e)}"
            )

    # =========================================================================
    # TAB 1: SEGMENT CUTTING & BENDS
    # =========================================================================
    def _build_tab_bend(self):
        self.left_frame = ttk.Frame(self.tab_bend, width=350)
        self.left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        self.canvas_controls = tk.Canvas(
            self.left_frame, width=330, borderwidth=0, highlightthickness=0
        )
        self.scrollbar = ttk.Scrollbar(
            self.left_frame,
            orient="vertical",
            command=self.canvas_controls.yview,
        )
        self.panel_controls = ttk.Frame(self.canvas_controls)

        self.panel_controls.bind(
            "<Configure>",
            lambda e: self.canvas_controls.configure(
                scrollregion=self.canvas_controls.bbox("all")
            ),
        )

        self.canvas_controls.create_window(
            (0, 0), window=self.panel_controls, anchor="nw"
        )
        self.canvas_controls.configure(yscrollcommand=self.scrollbar.set)

        self.canvas_controls.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.panel_canvas = ttk.Frame(self.tab_bend)
        self.panel_canvas.pack(
            side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=5, pady=5
        )

        lbl_title = ttk.Label(
            self.panel_canvas,
            text="2D Segment Cut & Bend Preview",
            font=("Arial", 12, "bold"),
        )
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
            w_start = float(self.var_bevel_start_w.get())
        except ValueError:
            w_start = 20.0

        try:
            w_end = float(self.var_bevel_end_w.get())
        except ValueError:
            w_end = 20.0

        self.active_sections = []
        belly_raw = next(
            (s for s in self.sections_raw if s["name"] == "Belly"), None
        )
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
                    diff_c = next(
                        (s for s in self.sections_raw if s["name"] == "Diffuser C"),
                        sec,
                    )
                    self.active_sections.append(
                        {
                            "name": "Belly Start Bevel",
                            "d1": diff_c["d2"],
                            "d2": sec["d1"],
                            "len": w_start,
                            "target_len": 20.0,
                            "bend": 0.0,
                        }
                    )

                belly_copy = dict(sec)
                belly_copy["len"] = actual_belly_len
                self.active_sections.append(belly_copy)

                if add_end:
                    baffle_sec = next(
                        (s for s in self.sections_raw if s["name"] == "Baffle"),
                        sec,
                    )
                    self.active_sections.append(
                        {
                            "name": "Belly End Bevel",
                            "d1": sec["d2"],
                            "d2": baffle_sec["d1"],
                            "len": w_end,
                            "target_len": 20.0,
                            "bend": 0.0,
                        }
                    )
            else:
                self.active_sections.append(dict(sec))

        self._build_sidebar_controls()

    def _build_sidebar_controls(self):
        for child in self.panel_controls.winfo_children():
            child.destroy()

        frame_bevels = ttk.LabelFrame(
            self.panel_controls, text="Belly Transition Bevels"
        )
        frame_bevels.pack(fill=tk.X, padx=5, pady=5)

        cb1 = ttk.Checkbutton(
            frame_bevels,
            text="Add Start Bevel (Diffuser C → Belly)",
            variable=self.var_bevel_start,
            command=self.on_bevel_change,
        )
        cb1.pack(anchor="w", padx=5, pady=2)

        r_bw1 = ttk.Frame(frame_bevels)
        r_bw1.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw1, text="Bevel Width (mm):", font=("Arial", 8)).pack(
            side=tk.LEFT
        )
        e_bw1 = ttk.Entry(
            r_bw1, textvariable=self.var_bevel_start_w, width=6
        )
        e_bw1.pack(side=tk.LEFT, padx=5)
        e_bw1.bind("<KeyRelease>", lambda e: self.on_bevel_change())

        cb2 = ttk.Checkbutton(
            frame_bevels,
            text="Add End Bevel (Belly → Baffle)",
            variable=self.var_bevel_end,
            command=self.on_bevel_change,
        )
        cb2.pack(anchor="w", padx=5, pady=2)

        r_bw2 = ttk.Frame(frame_bevels)
        r_bw2.pack(fill=tk.X, padx=20)
        ttk.Label(r_bw2, text="Bevel Width (mm):", font=("Arial", 8)).pack(
            side=tk.LEFT
        )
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
            val_tlen = saved.get(
                "tlen", f"{sec.get('target_len', sec['len']/2):.1f}"
            )
            val_bend = saved.get("bend", f"{sec.get('bend', 0.0):.1f}")

            ttk.Label(r1, text="Target Len (mm):", font=("Arial", 8)).grid(
                row=0, column=0, sticky="w"
            )
            var_tlen = tk.StringVar(value=val_tlen)
            e_tlen = ttk.Entry(r1, textvariable=var_tlen, width=6)
            e_tlen.grid(row=1, column=0, padx=2)

            ttk.Label(r1, text="Bend (°):", font=("Arial", 8)).grid(
                row=0, column=1, sticky="w"
            )
            var_bend = tk.StringVar(value=val_bend)
            e_bend = ttk.Entry(r1, textvariable=var_bend, width=5)
            e_bend.grid(row=1, column=1, padx=2)

            lbl_info = ttk.Label(
                sec_frame, text="", font=("Arial", 7), foreground="#555"
            )
            lbl_info.pack(anchor="w", padx=2, pady=2)

            item_ctrl = {
                "sec": sec,
                "var_tlen": var_tlen,
                "var_bend": var_bend,
                "lbl_info": lbl_info,
            }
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
                total_pre_belly_bend += float(item["var_bend"].get())
            except ValueError:
                pass

        for item in self.control_vars:
            sec = item["sec"]
            try:
                t_len = max(2.0, float(item["var_tlen"].get()))
            except ValueError:
                t_len = 30.0

            try:
                bend_deg = float(item["var_bend"].get())
            except ValueError:
                bend_deg = 0.0

            total_len = sec["len"]
            pcs = max(1, round(total_len / t_len))
            seg_len = total_len / pcs
            d1, d2 = sec["d1"], sec["d2"]
            piece_bend = bend_deg / pcs if pcs > 0 else 0.0

            item["lbl_info"].config(
                text=f"Total: {total_len:.1f}mm | Pcs: {pcs} | Bend/pc: {piece_bend:.1f}°"
            )

            for p in range(pcs):
                d_start = d1 + (d2 - d1) * (p / pcs)
                d_end = d1 + (d2 - d1) * ((p + 1) / pcs)
                pieces_meta.append({
                    "sec_name": sec["name"],
                    "seg_len": seg_len,
                    "r1": d_start / 2.0,
                    "r2": d_end / 2.0,
                    "bend_deg": piece_bend,
                    "pcs": pcs,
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
                    bx /= b_len
                    by /= b_len
                else:
                    bx, by = v1_x, v1_y
                
                nx, ny = -by, bx

            joint_normals.append((nx, ny))

        all_segments = []
        for i, pm in enumerate(pieces_meta):
            cx_start, cy_start = joint_centers[i]
            cx_end, cy_end = joint_centers[i + 1]
            
            r1 = pm["r1"]
            r2 = pm["r2"]
            
            n1_x, n1_y = joint_normals[i]
            n2_x, n2_y = joint_normals[i + 1]
            
            p1_top = (cx_start + n1_x * r1, cy_start + n1_y * r1)
            p1_bot = (cx_start - n1_x * r1, cy_start - n1_y * r1)
            
            p2_top = (cx_end + n2_x * r2, cy_end + n2_y * r2)
            p2_bot = (cx_end - n2_x * r2, cy_end - n2_y * r2)

            miter_angle_rad = math.radians(pm["bend_deg"]) / 2.0

            all_segments.append(
                {
                    "sec_name": pm["sec_name"],
                    "p1_top": p1_top,
                    "p1_bot": p1_bot,
                    "p2_top": p2_top,
                    "p2_bot": p2_bot,
                    "center_start": (cx_start, cy_start),
                    "center_end": (cx_end, cy_end),
                    "r1": r1,
                    "r2": r2,
                    "seg_len": pm["seg_len"],
                    "miter_rad": miter_angle_rad,
                    "pcs": pm["pcs"],
                }
            )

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

        def raw_map(pt):
            return (-pt[0], -pt[1])

        raw_pts = []
        for seg in segments:
            for pt in [
                seg["p1_top"],
                seg["p1_bot"],
                seg["p2_top"],
                seg["p2_bot"],
                seg["center_start"],
                seg["center_end"]
            ]:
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
            p1t = map_pt(seg["p1_top"])
            p2t = map_pt(seg["p2_top"])
            p2b = map_pt(seg["p2_bot"])
            p1b = map_pt(seg["p1_bot"])

            poly_coords = [
                p1t[0],
                p1t[1],
                p2t[0],
                p2t[1],
                p2b[0],
                p2b[1],
                p1b[0],
                p1b[1],
            ]
            self.canvas_2d.create_polygon(
                poly_coords, fill="#e8f0fe", outline="#1a73e8", width=1.5
            )
            self.canvas_2d.create_line(
                p2t[0], p2t[1], p2b[0], p2b[1], fill="#1565c0", width=1.2
            )

        for seg in segments:
            cs = map_pt(seg["center_start"])
            ce = map_pt(seg["center_end"])
            self.canvas_2d.create_line(
                cs[0],
                cs[1],
                ce[0],
                ce[1],
                fill="#d81b60",
                width=1.5,
                dash=(4, 4),
            )

        first_seg = segments[0]
        last_seg = segments[-1]
        
        collettore_pt = map_pt(first_seg["center_start"])
        
        belly_segs = [s for s in segments if "Belly" in s["sec_name"]]
        if belly_segs:
            mid_belly = belly_segs[len(belly_segs) // 2]
            pancia_pt = map_pt(mid_belly["center_start"])
        else:
            pancia_pt = map_pt(last_seg["center_end"])

        self.canvas_2d.create_line(
            collettore_pt[0], collettore_pt[1],
            pancia_pt[0], collettore_pt[1],
            fill="#7b1fa2", width=1, dash=(2, 2)
        )
        self.canvas_2d.create_line(
            pancia_pt[0], collettore_pt[1],
            pancia_pt[0], pancia_pt[1],
            fill="#7b1fa2", width=1, dash=(2, 2)
        )

        dist_x = abs(pancia_pt[0] - collettore_pt[0]) / scale
        dist_y = abs(pancia_pt[1] - collettore_pt[1]) / scale

        self.canvas_2d.create_text(
            (collettore_pt[0] + pancia_pt[0]) / 2,
            collettore_pt[1] - 12,
            text=f"X: {dist_x:.1f} mm",
            fill="#7b1fa2",
            font=("Arial", 9, "bold"),
        )
        self.canvas_2d.create_text(
            pancia_pt[0] + 45,
            (collettore_pt[1] + pancia_pt[1]) / 2,
            text=f"Y: {dist_y:.1f} mm",
            fill="#7b1fa2",
            font=("Arial", 9, "bold"),
        )

        total_bend_deg = 0.0
        for item in self.control_vars:
            try:
                total_bend_deg += float(item["var_bend"].get())
            except ValueError:
                pass

        arc_center = collettore_pt
        extent_angle = min(360.0, max(0.0, total_bend_deg))
        
        self.canvas_2d.create_arc(
            arc_center[0] - 40, arc_center[1] - 40,
            arc_center[0] + 40, arc_center[1] + 40,
            start=0, extent=extent_angle,
            outline="#fb8c00", width=1.5, style=tk.ARC, dash=(3, 3)
        )
        self.canvas_2d.create_text(
            arc_center[0] + 20, arc_center[1] - 50,
            text=f"{total_bend_deg:.1f}°",
            fill="#fb8c00",
            font=("Arial", 9, "bold"),
        )

        total_mm = sum(s["seg_len"] for s in segments)
        self.canvas_2d.create_text(
            20,
            20,
            text=f"Sviluppo Totale Asse: {total_mm:.1f} mm",
            anchor="nw",
            fill="#d81b60",
            font=("Arial", 10, "bold"),
        )

        self._generate_flat_patterns_from_segments(segments)

    # =========================================================================
    # TAB 2: CONE CUT PATTERNS
    # =========================================================================
    def _build_tab_patterns(self):
        self.panel_pat_list = ttk.Frame(self.tab_patterns, width=300)
        self.panel_pat_list.pack(side=tk.LEFT, fill=tk.Y, padx=10, pady=10)

        self.panel_pat_view = ttk.Frame(self.tab_patterns)
        self.panel_pat_view.pack(
            side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=10, pady=10
        )

        ttk.Label(
            self.panel_pat_list,
            text="Select Cone Segment",
            font=("Arial", 11, "bold"),
        ).pack(anchor="w", pady=5)

        self.lst_pieces = tk.Listbox(
            self.panel_pat_list,
            font=("Consolas", 10),
            bg="#f8f9fa",
            fg="#212529",
            selectbackground="#90caf9",
        )
        self.lst_pieces.pack(fill=tk.BOTH, expand=True, pady=5)
        self.lst_pieces.bind("<<ListboxSelect>>", self._on_pattern_selected)

        btn_print_sel = tk.Button(
            self.panel_pat_list,
            text="Print Selected Pattern (1:1)",
            bg="#5c6bc0",
            fg="white",
            font=("Arial", 9, "bold"),
            command=self.export_pdf_1to1,
        )
        btn_print_sel.pack(fill=tk.X, pady=3)

        btn_dxf_sel = tk.Button(
            self.panel_pat_list,
            text="Export Selected (.DXF)",
            bg="#0288d1",
            fg="white",
            font=("Arial", 9, "bold"),
            command=self.export_selected_dxf,
        )
        btn_dxf_sel.pack(fill=tk.X, pady=3)

        btn_dxf_all = tk.Button(
            self.panel_pat_list,
            text="Export All Patterns (.DXF)",
            bg="#388e3c",
            fg="white",
            font=("Arial", 9, "bold"),
            command=self.export_dxf,
        )
        btn_dxf_all.pack(fill=tk.X, pady=3)

        self.canvas_pattern = tk.Canvas(self.panel_pat_view, bg="#ffffff")
        self.canvas_pattern.pack(expand=True, fill=tk.BOTH)
        self.canvas_pattern.bind(
            "<Configure>", lambda e: self._redraw_selected_pattern()
        )

    def _generate_flat_patterns_from_segments(self, segments):
        self.flat_patterns = []
        self.lst_pieces.delete(0, tk.END)

        counts = {}
        for seg in segments:
            name = seg["sec_name"]
            counts[name] = counts.get(name, 0) + 1
            idx = counts[name]

            r1, r2 = seg["r1"], seg["r2"]
            seg_len = seg["seg_len"]
            miter = seg["miter_rad"]

            p1_center = ((seg["p1_top"][0] + seg["p1_bot"][0])/2, (seg["p1_top"][1] + seg["p1_bot"][1])/2)
            p2_center = ((seg["p2_top"][0] + seg["p2_bot"][0])/2, (seg["p2_top"][1] + seg["p2_bot"][1])/2)
            slant_h = math.sqrt((p2_center[0] - p1_center[0])**2 + (p2_center[1] - p1_center[1])**2)
            if slant_h < 0.1:
                slant_h = math.sqrt((r2 - r1) ** 2 + seg_len**2)

            is_cylinder = abs(r2 - r1) < 0.05

            if is_cylinder:
                R_outer = r1
                unrolled_angle = 0.0
                R_in = 0.0
                R_out = seg_len
            else:
                diff_r = abs(r2 - r1)
                if diff_r < 0.01:
                    diff_r = 0.01
                
                R1_apex = (min(r1, r2) * slant_h) / diff_r
                R_in = R1_apex
                R_out = R1_apex + slant_h
                
                apex_angle = math.atan2(diff_r, seg_len)
                unrolled_angle = 360.0 * math.sin(apex_angle)

            name_piece = f"{name} - Piece {idx}"

            pat_item = {
                "name": name_piece,
                "r1": r1,
                "r2": r2,
                "R_inner": R_in,
                "R_outer": R_out,
                "angle_deg": unrolled_angle if not is_cylinder else 0.0,
                "miter_rad": miter,
                "seg_len": slant_h if not is_cylinder else seg_len,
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
        if not sel or not self.flat_patterns:
            return
        pat = self.flat_patterns[sel[0]]

        self.canvas_pattern.delete("all")
        w = self.canvas_pattern.winfo_width() or 700
        h = self.canvas_pattern.winfo_height() or 550

        if pat.get("is_cylinder", False):
            R = pat["r1"]
            L = pat["seg_len"]
            miter = pat["miter_rad"]
            width_rect = 2 * math.pi * R

            if miter == 0.0:
                raw_poly = [
                    (0, 0),
                    (width_rect, 0),
                    (width_rect, L),
                    (0, L)
                ]
            else:
                num_pts = 100
                pts_top = []
                pts_bottom = []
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
            num_pts = 100
            pts_outer = []
            pts_inner = []

            R_in = pat["R_inner"]
            R_out = pat["R_outer"]

            diff_r = abs(pat["r2"] - pat["r1"])
            apex_angle_val = math.atan2(diff_r, pat["seg_len"])
            sin_apex = max(1e-4, math.sin(apex_angle_val))

            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex

                r_out_i = R_out + (pat["r2"] * math.tan(miter) * math.cos(theta_3d))
                x_o = r_out_i * math.sin(theta_dev)
                y_o = -r_out_i * math.cos(theta_dev)
                pts_outer.append((x_o, y_o))

                r_in_i = R_in - (pat["r1"] * math.tan(miter) * math.cos(theta_3d))
                x_i = r_in_i * math.sin(theta_dev)
                y_i = -r_in_i * math.cos(theta_dev)
                pts_inner.append((x_i, y_i))

            raw_poly = pts_outer + list(reversed(pts_inner))

        min_x = min(p[0] for p in raw_poly)
        max_x = max(p[0] for p in raw_poly)
        min_y = min(p[1] for p in raw_poly)
        max_y = max(p[1] for p in raw_poly)

        range_x = max(10.0, max_x - min_x)
        range_y = max(10.0, max_y - min_y)

        padding = 90
        scale_x = (w - 2 * padding) / range_x
        scale_y = (h - 2 * padding) / range_y
        scale = min(scale_x, scale_y)

        offset_x = padding + (w - 2 * padding - range_x * scale) / 2.0 - min_x * scale
        offset_y = padding + (h - 2 * padding - range_y * scale) / 2.0 - min_y * scale

        def map_pt(pt):
            return (pt[0] * scale + offset_x, pt[1] * scale + offset_y)

        scaled_poly_flat = []
        for pt in raw_poly:
            spt = map_pt(pt)
            scaled_poly_flat.extend(spt)

        if pat.get("is_cylinder", False):
            self.canvas_pattern.create_polygon(
                scaled_poly_flat, outline="#1a73e8", fill="#e8f0fe", width=2
            )
            info_txt = (
                f"Sviluppo Lamiera (Cilindro):\n"
                f"- Circonferenza: {2 * math.pi * pat['r1']:.1f} mm\n"
                f"- Lunghezza Asse: {pat['seg_len']:.1f} mm\n"
                f"- Miter Angle: {math.degrees(pat['miter_rad']):.1f}°"
            )
        else:
            self.canvas_pattern.create_polygon(
                scaled_poly_flat, fill="#fefbe9", outline="#6d4c41", width=2
            )
            info_txt = (
                f"Sviluppo Lamiera (Tronco di Cono / Controcono):\n"
                f"- Pattern Angle: {pat['angle_deg']:.1f}°\n"
                f"- Inner Radius (R1): {pat['R_inner']:.1f} mm\n"
                f"- Outer Radius (R2): {pat['R_outer']:.1f} mm\n"
                f"- Miter Angle: {math.degrees(pat['miter_rad']):.1f}°"
            )

        self.canvas_pattern.create_text(
            30, 20,
            text=f"Flat Sheet Metal Unrolled Pattern: {pat['name']}",
            anchor="nw",
            font=("Arial", 11, "bold"),
            fill="#1565c0",
        )
        self.canvas_pattern.create_text(
            30, 45,
            text=info_txt,
            anchor="nw",
            font=("Arial", 9, "bold"),
            fill="#37474f",
        )

    def export_selected_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        sel = self.lst_pieces.curselection()
        if not sel:
            return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".dxf",
            initialfile=f"{pat['name'].replace(' ', '_')}.dxf",
            filetypes=[("DXF Files", "*.dxf")],
        )
        if not filepath:
            return

        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        self._add_pattern_to_dxf_space(msp, pat, 0)
        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"File salvato con successo:\n{filepath}")

    def export_dxf(self):
        if not HAS_EZDXF:
            messagebox.showerror("Errore Libreria", "Installare ezdxf con: pip install ezdxf")
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=".dxf", filetypes=[("DXF Files", "*.dxf")]
        )
        if not filepath:
            return

        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        offset_x = 0

        for pat in self.flat_patterns:
            self._add_pattern_to_dxf_space(msp, pat, offset_x)
            offset_x += (2 * math.pi * pat["r1"] if pat.get("is_cylinder", False) else pat["R_outer"]) * 1.2 + 50.0

        doc.saveas(filepath)
        messagebox.showinfo("Export DXF", f"Tutti i pattern esportati in:\n{filepath}")

    def _add_pattern_to_dxf_space(self, msp, pat, offset_x):
        if pat.get("is_cylinder", False):
            R = pat["r1"]
            L = pat["seg_len"]
            miter = pat["miter_rad"]
            if miter == 0.0:
                w_rect = 2 * math.pi * R
                pts = [
                    (offset_x, 0),
                    (offset_x + w_rect, 0),
                    (offset_x + w_rect, L),
                    (offset_x, L)
                ]
            else:
                num_pts = 80
                pts_top = []
                pts_bottom = []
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
        num_pts = 80
        pts_outer = []
        pts_inner = []

        diff_r = abs(pat["r2"] - pat["r1"])
        apex_angle_val = math.atan2(diff_r, pat["seg_len"])
        sin_apex = max(1e-4, math.sin(apex_angle_val))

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
        if not sel:
            return
        pat = self.flat_patterns[sel[0]]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{pat['name'].replace(' ', '_')}_1to1.pdf",
            filetypes=[("PDF Files", "*.pdf")],
        )
        if not filepath:
            return

        mm_to_pt = 2.834645
        c = pdf_canvas.Canvas(filepath, pagesize=A4)
        page_width, page_height = A4

        c.setFont("Helvetica-Bold", 11)
        c.drawString(40, page_height - 35, f"2-Stroke Exhaust Pattern 1:1 Scale: {pat['name']}")
        c.setFont("Helvetica", 9)
        if pat.get("is_cylinder", False):
            c.drawString(
                40, page_height - 50,
                f"Circonferenza: {2 * math.pi * pat['r1']:.1f} mm | Lunghezza: {pat['seg_len']:.1f} mm | Miter Angle: {math.degrees(pat['miter_rad']):.1f}°"
            )
        else:
            c.drawString(
                40, page_height - 50,
                f"Inner Radius: {pat['R_inner']:.1f} mm | Outer Radius: {pat['R_outer']:.1f} mm | Angle: {pat['angle_deg']:.1f}°"
            )

        cx = page_width / 2.0
        cy = page_height / 2.0 + 20

        if pat.get("is_cylinder", False):
            R = pat["r1"]
            L = pat["seg_len"]
            miter = pat["miter_rad"]
            if miter == 0.0:
                w_rect = 2 * math.pi * R * mm_to_pt
                h_rect = L * mm_to_pt
                rx = cx - w_rect / 2.0
                ry = cy - h_rect / 2.0
                c.rect(rx, ry, w_rect, h_rect, stroke=1, fill=0)
            else:
                num_pts = 100
                path = c.beginPath()
                first = True
                pts_top = []
                pts_bottom = []
                for i in range(num_pts + 1):
                    t = i / num_pts
                    theta = (t - 0.5) * 2.0 * math.pi
                    x = cx + theta * R * mm_to_pt
                    y_top = cy + (L / 2.0 + R * math.tan(miter) * math.cos(theta)) * mm_to_pt
                    y_bot = cy + (-L / 2.0 - R * math.tan(miter) * math.cos(theta)) * mm_to_pt
                    pts_top.append((x, y_top))
                    pts_bottom.append((x, y_bot))
                for pt in pts_top:
                    if first:
                        path.moveTo(pt[0], pt[1])
                        first = False
                    else:
                        path.lineTo(pt[0], pt[1])
                for pt in reversed(pts_bottom):
                    path.lineTo(pt[0], pt[1])
                path.close()
                c.drawPath(path, stroke=1, fill=0)
        else:
            phi_total = math.radians(pat["angle_deg"])
            miter = pat["miter_rad"]
            num_pts = 100
            path = c.beginPath()

            diff_r = abs(pat["r2"] - pat["r1"])
            apex_angle_val = math.atan2(diff_r, pat["seg_len"])
            sin_apex = max(1e-4, math.sin(apex_angle_val))

            first = True
            for i in range(num_pts + 1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_out_i = (pat["R_outer"] + pat["r2"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                x = cx + r_out_i * math.sin(theta_dev)
                y = cy - r_out_i * math.cos(theta_dev)
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)

            for i in range(num_pts, -1, -1):
                t = i / num_pts
                theta_dev = -phi_total / 2.0 + t * phi_total
                theta_3d = theta_dev / sin_apex
                r_in_i = (pat["R_inner"] - pat["r1"] * math.tan(miter) * math.cos(theta_3d)) * mm_to_pt
                x = cx + r_in_i * math.sin(theta_dev)
                y = cy - r_in_i * math.cos(theta_dev)
                path.lineTo(x, y)

            path.close()
            c.drawPath(path, stroke=1, fill=0)

        c.showPage()
        c.save()
        messagebox.showinfo("Export PDF 1:1", f"PDF in scala 1:1 generato con successo:\n{filepath}")

if __name__ == "__main__":
    root = tk.Tk()
    app = ExhaustPatternStudioApp(root)
    root.mainloop()
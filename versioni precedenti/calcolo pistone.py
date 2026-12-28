import math
import tkinter as tk
from tkinter import ttk


class MotoreSimulatoreApp:

  def __init__(self, root):
    self.root = root
    self.root.title("Simulatore Cinematico Pistone-Biella-Manovella (Corretto)")
    self.root.geometry("700x1000")

    self.stroke = 39.0
    self.r = self.stroke / 2.0  # Raggio corretto = Corsa / 2
    self.l = 85.0
    self.angle = 0.0
    self.updating = False

    control_frame = ttk.LabelFrame(
        root, text=" Parametri e Controlli ", padding=15
    )
    control_frame.pack(
        side=tk.LEFT, fill=tk.Y, padx=10, pady=10, ipadx=5, ipady=5
    )

    ttk.Label(
        control_frame, text="Angolo Albero (0 - 360°):", font=("Arial", 10, "bold")
    ).pack(anchor="w", pady=5)
    self.slider = ttk.Scale(
        control_frame,
        from_=0,
        to=360,
        orient="horizontal",
        command=self.on_slider_change,
    )
    self.slider.pack(fill=tk.X, pady=5)
    self.slider.set(0)

    ttk.Label(control_frame, text="Inserisci Angolo (°):").pack(
        anchor="w", pady=2
    )
    self.angle_var = tk.StringVar(value="0.0")
    self.angle_entry = ttk.Entry(
        control_frame, textvariable=self.angle_var, width=15
    )
    self.angle_entry.pack(anchor="w", pady=5)
    self.angle_entry.bind("<Return>", self.on_entry_angle)

    ttk.Label(control_frame, text="Corsa Totale Albero (mm):").pack(
        anchor="w", pady=2
    )
    self.stroke_var = tk.StringVar(value=str(self.stroke))
    self.stroke_entry = ttk.Entry(
        control_frame, textvariable=self.stroke_var, width=15
    )
    self.stroke_entry.pack(anchor="w", pady=5)

    ttk.Label(control_frame, text="Interasse Biella (mm):").pack(
        anchor="w", pady=2
    )
    self.rod_var = tk.StringVar(value=str(self.l))
    self.rod_entry = ttk.Entry(
        control_frame, textvariable=self.rod_var, width=15
    )
    self.rod_entry.pack(anchor="w", pady=5)

    ttk.Separator(control_frame, orient="horizontal").pack(
        fill=tk.X, pady=15
    )
    ttk.Label(
        control_frame,
        text="Funzione Inversa (Quota -> Angolo)",
        font=("Arial", 10, "bold"),
        foreground="navy",
    ).pack(anchor="w", pady=5)

    ttk.Label(control_frame, text="Posizione Pistone da PMS (mm):").pack(
        anchor="w", pady=2
    )
    self.pos_var = tk.StringVar(value="39.0")
    self.pos_entry = ttk.Entry(
        control_frame, textvariable=self.pos_var, width=15
    )
    self.pos_entry.pack(anchor="w", pady=5)
    self.pos_entry.bind("<Return>", self.calc_inverse)

    btn_calc_inv = ttk.Button(
        control_frame,
        text="Trova Angoli per questa Quota",
        command=self.calc_inverse,
    )
    btn_calc_inv.pack(fill=tk.X, pady=5)

    self.result_label = ttk.Label(
        control_frame,
        text="Angoli corrispondenti: -",
        foreground="blue",
        font=("Arial", 9),
    )
    self.result_label.pack(anchor="w", pady=5)

    self.canvas = tk.Canvas(root, bg="white")
    self.canvas.pack(
        side=tk.RIGHT, expand=True, fill=tk.BOTH, padx=10, pady=10
    )
    self.canvas.bind("<Configure>", lambda e: self.draw_engine())

  def compute_x(self, theta_deg, r, l):
    th = math.radians(theta_deg)
    return r * (1 - math.cos(th)) + l * (
        1 - math.sqrt(1 - (r / l) ** 2 * (math.sin(th)) ** 2)
    )

  def on_slider_change(self, val):
    if self.updating:
      return
    self.angle = float(val)
    self.angle_var.set(f"{self.angle:.1f}")
    self.draw_engine()

  def on_entry_angle(self, event=None):
    try:
      val = float(self.angle_var.get())
      self.angle = val % 360
      self.updating = True
      self.slider.set(self.angle)
      self.updating = False
      self.draw_engine()
    except ValueError:
      pass

  def calc_inverse(self, event=None):
    try:
      target_x = float(self.pos_var.get())
      stroke_tot = float(self.stroke_var.get())
      r = stroke_tot / 2.0
      l = float(self.rod_var.get())
      max_x = stroke_tot

      if target_x < 0 or target_x > max_x:
        self.result_label.config(text=f"Errore: Quota tra 0 e {max_x:.1f} mm")
        return

      matching_angles = []

      # Ramo 1: da 0° a 180° (funzione strettamente crescente)
      low, high = 0.0, 180.0
      if (
          self.compute_x(low, r, l) <= target_x
          <= self.compute_x(high, r, l)
      ):
        for _ in range(40):
          mid = (low + high) / 2.0
          if self.compute_x(mid, r, l) < target_x:
            low = mid
          else:
            high = mid
        angle1 = round((low + high) / 2.0, 1)
        matching_angles.append(angle1)

      # Ramo 2: da 180° a 360° (funzione strettamente decrescente)
      low, high = 180.0, 360.0
      if (
          self.compute_x(high, r, l) <= target_x
          <= self.compute_x(low, r, l)
      ):
        for _ in range(40):
          mid = (low + high) / 2.0
          if self.compute_x(mid, r, l) > target_x:
            low = mid
          else:
            high = mid
        angle2 = round((low + high) / 2.0, 1)
        if angle2 >= 360.0:
          angle2 = 0.0
        # Evita duplicati se siamo esattamente al vertice (es. 180°)
        if not matching_angles or abs(angle2 - matching_angles[-1]) > 0.5:
          matching_angles.append(angle2)

      matching_angles = sorted(list(set(matching_angles)))

      if matching_angles:
        txt = ", ".join([f"{a:.1f}°" for a in matching_angles])
        self.result_label.config(text=f"Angoli trovati: {txt}")
        self.angle = float(matching_angles[0])
        self.updating = True
        self.slider.set(self.angle)
        self.angle_var.set(str(self.angle))
        self.updating = False
        self.draw_engine()
      else:
        self.result_label.config(text="Nessun angolo trovato")
    except ValueError:
      self.result_label.config(text="Valore non valido")

  def draw_engine(self):
    self.canvas.delete("all")
    width = self.canvas.winfo_width()
    height = self.canvas.winfo_height()
    if width < 50:
      width = 500
    if height < 50:
      height = 600

    try:
      stroke_tot = float(self.stroke_var.get())
      self.r = stroke_tot / 2.0
      self.l = float(self.rod_var.get())
    except ValueError:
      pass

    cx = width / 2
    cy = height / 2 - 30
    scale = min(width, height) / 320.0 * 1.8

    th_rad = math.radians(self.angle)
    cp_x = cx + self.r * math.sin(th_rad) * scale
    cp_y = cy - self.r * math.cos(th_rad) * scale

    x_val = self.compute_x(self.angle, self.r, self.l)
    dx = cx - cp_x
    term = (self.l * scale) ** 2 - dx**2
    if term < 0:
      term = 0
    piston_y = cp_y - math.sqrt(term)

    self.canvas.create_oval(
        cx - self.r * scale,
        cy - self.r * scale,
        cx + self.r * scale,
        cy + self.r * scale,
        outline="#aaa",
        dash=(3, 3),
        width=1.5,
    )
    self.canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill="black")

    self.canvas.create_line(cx, cy, cp_x, cp_y, fill="#1f77b4", width=5)
    self.canvas.create_line(cp_x, cp_y, cx, piston_y, fill="#2ca02c", width=4)

    p_w, p_h = 70, 45
    self.canvas.create_rectangle(
        cx - p_w / 2,
        piston_y - p_h / 2,
        cx + p_w / 2,
        piston_y + p_h / 2,
        fill="#e0e0e0",
        outline="black",
        width=2,
    )
    self.canvas.create_text(
        cx, piston_y, text="Pistone", font=("Arial", 9, "bold")
    )

    pms_y = cy - (self.r + self.l) * scale
    pmi_y = cy + (self.r + self.l) * scale
    self.canvas.create_line(
        cx - p_w / 2 - 6,
        pms_y - 20,
        cx - p_w / 2 - 6,
        pmi_y + 20,
        fill="black",
        width=2,
    )
    self.canvas.create_line(
        cx + p_w / 2 + 6,
        pms_y - 20,
        cx + p_w / 2 + 6,
        pmi_y + 20,
        fill="black",
        width=2,
    )

    info_str = (
        f"Angolo: {self.angle:.1f}°   |   Spostamento dal PMS (x):"
        f" {x_val:.2f} mm"
    )
    self.canvas.create_text(
        cx,
        height - 30,
        text=info_str,
        font=("Arial", 11, "bold"),
        fill="#333",
    )


if __name__ == "__main__":
  root = tk.Tk()
  app = MotoreSimulatoreApp(root)
  root.mainloop()
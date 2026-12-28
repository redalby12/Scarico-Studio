"""Verifica nativa della suite v16: motore a onde, 4 schede, fasature, quote, export e ricarica."""
import json
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import ezdxf
import pymupdf as fitz
from PIL import ImageGrab

import diagramma_fasature as F
from master_v16_onde import IntegratedApp

PARENT = Path(__file__).resolve().parent
OUT = Path(tempfile.mkdtemp(prefix='_gui_v16_onde_', dir=PARENT))
print('GUI artifacts:', OUT)
root = tk.Tk()
app = IntegratedApp(root)


def pump(seconds=0.0):
    end = time.time() + seconds
    while True:
        for _ in range(4):
            root.update_idletasks()
            root.update()
        if time.time() >= end:
            break
        time.sleep(0.02)


def grab(widget, name):
    widget.attributes('-topmost', True)
    widget.lift()
    pump(0.12)
    ImageGrab.grab(bbox=(widget.winfo_rootx(), widget.winfo_rooty(),
                         widget.winfo_rootx() + widget.winfo_width(),
                         widget.winfo_rooty() + widget.winfo_height())).save(OUT / name)
    widget.attributes('-topmost', False)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def unexpected_error(title, text):
    raise AssertionError(f'{title}: {text}')


def select(index):
    app.notebook.select(index)
    pump(0.12)


def set_inputs():
    for key, value in dict(cc=72, stroke=39, rod_len=80, ex_dur=196, tr_dur=130,
                           ex_area=690, flange_d=32, int_duct=35, target_rpm=12000).items():
        app.app1.vars[key].set(str(value))


def run():
    pump(0.9)
    check(app.notebook.index('end') == 4, f"schede attese 4, trovate {app.notebook.index('end')}")
    titles = [app.notebook.tab(i, 'text') for i in range(4)]
    check(titles[2].startswith('3. Fasature') and titles[3].startswith('4. Quote'),
          f'titoli schede inattesi: {titles}')
    check(app.app1.calculated_data is not None, 'calcolo automatico non eseguito')
    check(app.app1.calculated_data['engine'] == 'v16_onde', 'motore non v16')

    # cambio modalita' -> regime nominale automatico solo se il target era nominale o vuoto
    app.app1.vars['mode'].set('Strada Sportiva')
    pump(0.1)
    check(abs(float(app.app1.vars['target_rpm'].get()) - 10000) < 0.5,
          f"nominale Strada non applicato: {app.app1.vars['target_rpm'].get()}")
    app.app1.vars['target_rpm'].set('10500')
    app.app1.vars['mode'].set('Pista / Racing')
    pump(0.1)
    check(abs(float(app.app1.vars['target_rpm'].get()) - 10500) < 0.5,
          f"target manuale sovrascritto: {app.app1.vars['target_rpm'].get()}")
    app.app1.vars['target_rpm'].set('')
    app.app1.vars['mode'].set('Pista Extreme / Drag')
    pump(0.1)
    check(abs(float(app.app1.vars['target_rpm'].get()) - 14000) < 0.5,
          f"nominale Drag non applicato: {app.app1.vars['target_rpm'].get()}")
    app.app1.vars['mode'].set('Pista / Racing')
    pump(0.1)
    check(abs(float(app.app1.vars['target_rpm'].get()) - 12000) < 0.5,
          f"nominale Pista non applicato: {app.app1.vars['target_rpm'].get()}")

    set_inputs()
    app.app1.calculate_exhaust()
    pump(0.3)
    data = app.app1.calculated_data
    derived = data['derived']
    check(abs(derived['l_tuned'] - 697.2402) < 0.01, f"l_tuned v16: {derived['l_tuned']}")
    check(abs(derived['header_len'] - 99.2) < 0.01, f"collettore v16: {derived['header_len']}")
    check(abs(derived['belly_d'] - 81.5103) < 0.01, f"pancia v16: {derived['belly_d']}")
    check(abs(derived['stinger_d'] - 18.1962) < 0.01, f"spillo v16: {derived['stinger_d']}")
    check(abs(derived['pipe_dp'] - 0.115) < 0.001, f"contropressione spillo: {derived['pipe_dp']}")
    check(abs(derived['band']['rpm_peak'] - 12000) < 0.01, f"accordo: {derived['band']}")
    check(derived['ta_ex'] > 1.6e-4, f"area-tempo scarico: {derived['ta_ex']}")
    caption = app.app1.kpi_caption['tuned'].cget('text')
    check('-4.8%' in caption, f"percentuale Bell non corretta: {caption}")
    warnings = [text for _level, text in data['warnings']]
    check(any('Motore v16 a onde' in text for text in warnings), 'manca il warning del motore v16')
    check(any('Area-tempo scarico' in text for text in warnings), 'manca il controllo area-tempo')
    check(any('Spillo' in text and 'Non deriva dal diametro flangia' in text
              for text in warnings), 'manca il warning dello spillo v16')
    grab(root, '01_scheda1.png')

    select(1)
    pump(0.5)
    check(len(app.app2.sections_raw) == 8,
          f"sezioni studio sagome: {len(app.app2.sections_raw)}")
    check(app.app2.project_data['engine'] == 'v16_onde', 'studio sagome non ha il progetto v16')
    check(len(app.app2.canvas_2d.find_all()) > 10, 'anteprima 2D sagome vuota')
    grab(root, '02_scheda2.png')

    select(2)
    info = {key: label.cget('text') for key, label in app.fasature_panel.info_labels.items()}
    check(info['area'].startswith('690'), f"area scheda 3: {info['area']}")
    check('196' in info['fasi'] and '130' in info['fasi'], f"fasi scheda 3: {info['fasi']}")
    check('allineate' in app.fasature_panel.status_var.get(), app.fasature_panel.status_var.get())
    grab(root, '03_scheda3.png')

    app.fasature_panel.open_editor()
    pump(0.3)
    editor = app.fasature_panel.editor
    check(editor is not None, 'editor fasature non aperto')
    check(len(editor.book['luci']) == 3, f"luci attese 3, trovate {len(editor.book['luci'])}")
    check(abs(editor.book['luci'][0]['area_mm2'] - 690.0) < 0.2,
          f"area scarico editor: {editor.book['luci'][0]['area_mm2']}")
    durations = [round(item['durata'], 1) for item in editor.book['luci']]
    check(durations == [196.0, 130.0, 130.0], f'durate editor: {durations}')

    pdf_path = OUT / 'fasature_v16.pdf'
    dxf_path = OUT / 'fasature_v16.dxf'
    json_path = OUT / 'fasature_v16.json'
    with patch.object(F.FasatureApp, '_ask_save',
                      side_effect=lambda suffix: str(OUT / ('fasature_v16' + suffix))), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(editor.export_pdf_dialog(), 'export PDF editor fallito')
        check(editor.export_dxf_dialog(), 'export DXF editor fallito')
        check(editor.save_dialog(), 'salvataggio JSON editor fallito')
    with fitz.open(pdf_path) as document:
        check(len(document) == 1, 'PDF non in una pagina')
        text = document[0].get_text()
        check('SAGOMA OBIETTIVO 1:1' in text, 'titolo PDF assente')
        check('196' in text and '130' in text, 'fasi assenti dal PDF')
    with open(json_path, encoding='utf-8') as handle:
        payload = json.load(handle)
    check(len(payload['luci']) == 3, 'JSON editor non contiene 3 luci')
    dxf = ezdxf.readfile(dxf_path)
    check(dxf.header['$INSUNITS'] == 4, 'DXF non millimetrico')
    check(len([p for p in dxf.modelspace().query('LWPOLYLINE') if p.dxf.layer == 'TAGLIO']) == 3,
          'DXF non contiene 3 sagome')
    print('Editor fasature: 3 luci, area 690, PDF/DXF/JSON: OK')

    # salvataggio e ricarica del progetto v16 dalla scheda 1
    project_path = OUT / 'progetto_v16.json'
    with patch('master_v13_chiarezza_quote.filedialog.asksaveasfilename',
               return_value=str(project_path)), \
            patch('master_v13_chiarezza_quote.messagebox.showinfo'):
        app.app1.export_json()
    with open(project_path, encoding='utf-8') as handle:
        saved = json.load(handle)
    check(saved['engine'] == 'v16_onde', 'progetto salvato non v16')
    check(saved['parameters']['target_rpm'] == 12000.0, 'target non salvato')
    app.app1.vars['target_rpm'].set('11000')
    app.app1.vars['mode'].set('Pista Extreme / Drag')
    pump(0.1)
    app.app1.vars['target_rpm'].set('13000')
    app.app1.calculate_exhaust()
    pump(0.2)
    app.app1.vars['mode'].set('Pista / Racing')
    app.app1.vars['target_rpm'].set('12000')
    pump(0.1)
    with patch('master_v13_chiarezza_quote.filedialog.askopenfilename',
               return_value=str(project_path)):
        app.app1.load_project_file()
    pump(0.4)
    check(abs(float(app.app1.vars['target_rpm'].get()) - 12000) < 0.5,
          f"target non ricaricato: {app.app1.vars['target_rpm'].get()}")
    check(app.app1.vars['mode'].get() == 'Pista / Racing', 'modalita non ricaricata')
    check(abs(app.app1.calculated_data['derived']['l_tuned'] - 697.2402) < 0.01,
          'progetto ricaricato diverso')
    print('Ricarica progetto v16 dalla GUI: OK')

    select(3)
    piston = app.piston_panel
    piston.sync_from_engine()
    pump(0.1)
    engine_text = piston.engine_var.get()
    check('Scarico' in engine_text and 'Travasi' in engine_text, f'info motore scheda 4: {engine_text}')
    check('196' in engine_text and '130' in engine_text, f'fasi scheda 4: {engine_text}')
    check(abs(float(piston.stroke_var.get()) - 39.0) < 1e-9,
          f"corsa scheda 4: {piston.stroke_var.get()}")
    piston.angle_var.set('180.0')
    piston._on_angle_entry()
    pump(0.1)
    check(len(piston.canvas.find_all()) > 20, 'disegno pistone vuoto')
    grab(root, '04_scheda4.png')

    editor._dirty = False
    editor._on_close()
    pump(0.15)
    print('Scheda quote pistone: OK')
    print('GUI v16: 4 schede, motore a onde, ricarica, export: OK')


try:
    run()
finally:
    try:
        root.destroy()
    except tk.TclError:
        pass

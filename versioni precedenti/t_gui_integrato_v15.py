"""Verifica nativa della suite v15: motore v13, 4 schede, fasature, quote pistone, export."""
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
from master_v15_integrato import IntegratedApp

PARENT = Path(__file__).resolve().parent
OUT = Path(tempfile.mkdtemp(prefix='_gui_integrato_v15_', dir=PARENT))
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


def run():
    pump(0.9)
    check(app.notebook.index('end') == 4, f"schede attese 4, trovate {app.notebook.index('end')}")
    titles = [app.notebook.tab(i, 'text') for i in range(4)]
    check(titles[2].startswith('3. Fasature') and titles[3].startswith('4. Quote'),
          f'titoli schede inattesi: {titles}')
    check(app.app1.calculated_data is not None, 'calcolo automatico non eseguito')
    for key, value in dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194, tr_dur=128,
                           ex_area=690, flange_d=28, int_duct=40, target_rpm=12500).items():
        app.app1.vars[key].set(str(value))
    app.app1.calculate_exhaust()
    pump(0.3)
    derived = app.app1.calculated_data['derived']
    check(abs(derived['l_tuned'] - 647.6902) < 0.01, f"l_tuned v13: {derived['l_tuned']}")
    check(abs(derived['header_len'] - 85.9565) < 0.01, f"collettore v13: {derived['header_len']}")
    check(abs(derived['header_angle'] - 2.8) < 1e-9, f"angolo collettore: {derived['header_angle']}")
    check(abs(derived['belly_d'] - 81.5103) < 0.01, f"pancia v13: {derived['belly_d']}")
    check(abs(derived['stinger_d'] - 19.2090) < 0.01, f"spillo automatico: {derived['stinger_d']}")
    check(abs(derived['pipe_dp'] - 0.115) < 0.001, f"contropressione spillo: {derived['pipe_dp']}")
    warnings = [text for _level, text in app.app1.calculated_data['warnings']]
    check(any('Auto v15: collettore racing esterno' in text for text in warnings),
          'manca il warning del collettore automatico v15')
    check(any('Auto v15: angolo collettore' in text for text in warnings),
          'manca il warning dell\'angolo automatico v15')
    check(any('Auto v15: spillo' in text and 'non deriva dal diametro flangia' in text
              for text in warnings),
          'manca il warning dello spillo automatico v15')
    grab(root, '01_scheda1.png')

    select(2)
    info = {key: label.cget('text') for key, label in app.fasature_panel.info_labels.items()}
    check(info['area'].startswith('690'), f"area scheda 3: {info['area']}")
    check('194' in info['fasi'] and '128' in info['fasi'], f"fasi scheda 3: {info['fasi']}")
    check('corda 32.19' in info['larghezza'], f"corda scheda 3: {info['larghezza']}")
    check(info['scoperta'].startswith('19.73'), f"scoperta scheda 3: {info['scoperta']}")
    check('allineate' in app.fasature_panel.status_var.get(), app.fasature_panel.status_var.get())
    grab(root, '02_scheda3.png')

    app.fasature_panel.open_editor()
    pump(0.3)
    editor = app.fasature_panel.editor
    check(editor is not None, 'editor fasature non aperto')
    check(editor.root.winfo_exists(), 'finestra editor non esistente')
    check(len(editor.book['luci']) == 3, f"luci attese 3, trovate {len(editor.book['luci'])}")
    check(abs(editor.book['luci'][0]['area_mm2'] - 690.0) < 0.2,
          f"area scarico editor: {editor.book['luci'][0]['area_mm2']}")
    durations = [round(item['durata'], 1) for item in editor.book['luci']]
    check(durations == [194.0, 128.0, 128.0], f'durate editor: {durations}')
    check(abs(editor.book['cilindro']['alesaggio'] - 50.01) < 0.02, 'alesaggio editor errato')
    grab(editor.root, '03_editor_fasature.png')

    pdf_path = OUT / 'fasature_integrate.pdf'
    dxf_path = OUT / 'fasature_integrate.dxf'
    json_path = OUT / 'fasature_integrate.json'
    with patch.object(F.FasatureApp, '_ask_save',
                      side_effect=lambda suffix: str(OUT / ('fasature_integrate' + suffix))), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(editor.export_pdf_dialog(), 'export PDF editor fallito')
        check(editor.export_dxf_dialog(), 'export DXF editor fallito')
        check(editor.save_dialog(), 'salvataggio JSON editor fallito')
    with fitz.open(pdf_path) as document:
        check(len(document) == 1, 'PDF non in una pagina')
        text = document[0].get_text()
        check('SAGOMA OBIETTIVO 1:1' in text, 'titolo PDF assente')
        check('194' in text and '128' in text, 'fasi assenti dal PDF')
    with open(json_path, encoding='utf-8') as handle:
        payload = json.load(handle)
    check(len(payload['luci']) == 3, 'JSON editor non contiene 3 luci')
    dxf = ezdxf.readfile(dxf_path)
    check(dxf.header['$INSUNITS'] == 4, 'DXF non millimetrico')
    check(len([p for p in dxf.modelspace().query('LWPOLYLINE') if p.dxf.layer == 'TAGLIO']) == 3,
          'DXF non contiene 3 sagome')
    print('Editor fasature: 3 luci, area 690, PDF/DXF/JSON: OK')

    select(3)
    piston = app.piston_panel
    engine_text = piston.engine_var.get()
    check('Scarico' in engine_text and 'Travasi' in engine_text, f'info motore scheda 4: {engine_text}')
    check('apre 83.0' in engine_text, f"apertura scarico inattesa: {engine_text}")
    check(abs(float(piston.stroke_var.get()) - 39.2) < 1e-9,
          f"corsa scheda 4: {piston.stroke_var.get()}")
    check(piston.port_var.get() == '19.47', f"quota scarico scheda 4: {piston.port_var.get()}")

    piston.quota_var.set('19.47')
    piston._on_inverse()
    pump(0.1)
    result = piston.result_var.get()
    check('83.0' in result and '277.0' in result, f'inversa quota: {result}')

    piston.angle_var.set('83.0')
    piston._on_angle_entry()
    pump(0.1)
    def quota_shown():
        return float(piston.current_var.get().split(':')[1].split()[0])

    check(abs(quota_shown() - 19.47) < 0.03, f"quota ad 83 gradi: {piston.current_var.get()}")

    piston.angle_var.set('180.0')
    piston._on_angle_entry()
    pump(0.1)
    check(abs(quota_shown() - 39.2) < 0.01, f"quota al PMI: {piston.current_var.get()}")
    check('apre 83.0' in piston.timing_var.get() and 'chiude 277.0' in piston.timing_var.get(),
          f"fasi al PMI: {piston.timing_var.get()}")
    check(len(piston.canvas.find_all()) > 20, 'disegno pistone vuoto')
    grab(root, '04_scheda4.png')

    piston.angle_var.set('83.0')
    piston._on_angle_entry()
    pump(0.1)
    grab(root, '05_scheda4_scarico.png')

    editor._dirty = False
    editor._on_close()
    pump(0.15)
    try:
        alive = app.fasature_panel.editor is not None and app.fasature_panel.editor.root.winfo_exists()
    except tk.TclError:
        alive = False
    check(not alive, 'editor non chiuso')
    print('Scheda quote pistone: quota, inversa, PMI, disegno: OK')
    print('GUI integrata: 4 schede, precompilazione, export, quote: OK')


try:
    run()
finally:
    try:
        root.destroy()
    except tk.TclError:
        pass

"""Verifica nativa della GUI v6 dello strumento fasature."""
import json
import math
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import ezdxf
import pymupdf as fitz
from PIL import ImageGrab

import diagramma_fasature as F

PARENT = Path(__file__).resolve().parent
OUT = Path(tempfile.mkdtemp(prefix='_gui_fasature_v6_', dir=PARENT))
print('GUI artifacts:', OUT)
root = tk.Tk()
app = F.FasatureApp(root, F.example_project())


def pump():
    for _ in range(4):
        root.update_idletasks()
        root.update()


def screenshot(name):
    root.attributes('-topmost', True)
    root.lift()
    pump()
    time.sleep(0.08)
    pump()
    ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                         root.winfo_rootx() + root.winfo_width(),
                         root.winfo_rooty() + root.winfo_height())).save(OUT / name)
    root.attributes('-topmost', False)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def handles():
    return {name for name, _, _ in app._handle_px}


def pdf_line_lengths(page):
    lengths = []
    for path in page.get_drawings():
        for item in path['items']:
            if item[0] == 'l':
                lengths.append(math.hypot(item[2].x - item[1].x, item[2].y - item[1].y))
    return lengths


def unexpected_error(title, text):
    raise AssertionError(f'{title}: {text}')


def run():
    pump()
    check(app.book is not None, 'anteprima non disegnata')
    check(len(app.luci_raw) == 3, 'luci attese: 3')
    check(len(app.tree.get_children('')) == 3, 'elenco luci non popolato')
    check(app.status_var.get().startswith('Pronto'), app.status_var.get())
    check('50.0% Ø' in app.info_var.get(), f"percentuale alesaggio assente: {app.info_var.get()}")
    check(abs(app.drawing['width'] - math.pi * 50) < 1e-6, 'larghezza sviluppo errata')
    check(handles() == {'top', 'bottom', 'left', 'right', 'base_left', 'base_right'},
          f'maniglie attese 6, trovate {handles()}')
    screenshot('01_iniziale.png')

    app.field_vars['durata'].set('210')
    check(app.apply_now(), 'durata 210 rifiutata')
    top_210 = app.book['luci'][0]['top_y']
    check(abs(app.book['luci'][0]['durata'] - 210.0) < 1e-9, 'durata non applicata')
    check(top_210 < 19.2171, 'con durata maggiore il bordo non sale')
    app.field_vars['durata'].set('200')
    check(app.apply_now(), 'ripristino durata fallito')
    screenshot('02_durata_210.png')

    app.select_index(0)
    app.field_vars['finestre'].set('1')
    app.field_vars['traversino'].set('0')
    app.field_vars['larghezza'].set('25')
    app.field_vars['larghezza_inf'].set('12')
    app.field_vars['spostamento_inf'].set('2.5')
    app.field_vars['altezza'].set('12')
    app.field_vars['tetto'].set('V')
    app.field_vars['sagitta'].set('2')
    app.field_vars['raggio_sup'].set('0')
    app.field_vars['raggio_inf'].set('0')
    check(app.apply_now(), 'forma a V rifiutata')
    port = app.book['luci'][0]
    check(port['tetto'] == 'v', 'tetto a V non applicato')
    check(abs(port['larghezza_inf'] - 12.0) < 1e-9, 'corda di base non applicata')
    check(abs(port['spostamento_inf'] - 2.5) < 1e-9, 'spostamento base non applicato')
    check(port['windows'][0]['bottom_half_arc'] < port['windows'][0]['top_half_arc'],
          'la base a V non si restringe')
    check(port['durata_lati'] < port['durata'], 'il tetto a V non riduce la durata ai lati')
    screenshot('03_forma_v.png')

    app.field_vars['finestre'].set('2')
    app.field_vars['traversino'].set('4')
    app.field_vars['tetto'].set('arco')
    app.field_vars['sagitta'].set('1.5')
    app.field_vars['raggio_inf'].set('2')
    check(app.apply_now(), 'forma ad arco con traversino rifiutata')
    exhaust = app.book['luci'][0]
    check(exhaust['finestre'] == 2, 'finestre non applicate')
    check(exhaust['tetto'] == 'arco', 'tetto non applicato')
    check(len(exhaust['windows']) == 2, 'finestre geometriche attese: 2')
    check(exhaust['ponte_arco'] > 0, 'traversino senza arco')
    check(any(item.get('role') == 'bridge' for item in app.drawing['items']),
          'linea del traversino assente')
    check(any(item.get('role') == 'bridge_zone' for item in app.drawing['items']),
          'fascia verde del traversino assente')
    check(abs(exhaust['sagitta'] - 1.5) < 1e-9, 'sagitta non applicata')
    check('8.0% Ø' in app.info_var.get(),
          f"percentuale traversino assente: {app.info_var.get()}")
    check('nominale' in app.info_var.get() and 'reale' in app.info_var.get(),
          f"larghezza reale della finestra assente: {app.info_var.get()}")
    screenshot('04_forma_arco_traversino.png')

    app.field_vars['tetto'].set('piatto')
    app.field_vars['raggio_sup'].set('0')
    check(app.apply_now(), 'finestra piatta con due finestre rifiutata')
    real_flat = app.book['luci'][0]['finestra_corda_reale']
    app.field_vars['raggio_sup'].set('2')
    check(app.apply_now(), 'raggio superiore 2 rifiutato')
    real_rounded = app.book['luci'][0]['finestra_corda_reale']
    check(real_rounded < real_flat - 1.0,
          f'il raggio non riduce la finestra reale: {real_flat} -> {real_rounded}')
    check(f"reale {real_rounded:.1f} mm" in app.info_var.get(), app.info_var.get())
    screenshot('04b_finestra_reale.png')
    app.field_vars['raggio_sup'].set('0')
    app.field_vars['sagitta'].set('1.5')
    app.field_vars['tetto'].set('arco')
    check(app.apply_now(), 'ripristino arco con traversino fallito')

    app.field_vars['larghezza_inf'].set('20')
    app.field_vars['finestre'].set('3')
    app.field_vars['traversino'].set('3')
    app.field_vars['raggio_inf'].set('0.5')
    check(app.apply_now(), 'tre finestre rifiutate')
    three = app.book['luci'][0]
    check(three['finestre'] == 3, 'tre finestre non applicate')
    check(len(three['windows']) == 3, f"finestre geometriche attese 3, "
                                      f"trovate {len(three['windows'])}")
    check(len(three['bridge_spans']) == 2, 'traversini top attesi: 2')
    check(len(three['bridge_spans_bottom']) == 2, 'traversini base attesi: 2')
    check(sum(1 for item in app.drawing['items']
              if item.get('role') == 'bridge_zone') >= 2, 'fasce verdi dei traversini mancanti')
    check('3 finestre' in app.info_var.get(), app.info_var.get())
    check('traversini 3.0 mm' in app.info_var.get(), app.info_var.get())
    screenshot('04c_tre_finestre.png')
    app.field_vars['larghezza_inf'].set('12')
    app.field_vars['finestre'].set('2')
    app.field_vars['traversino'].set('4')
    app.field_vars['raggio_inf'].set('2')
    check(app.apply_now(), 'ripristino due finestre fallito')

    before = app.drawing
    app.field_vars['larghezza'].set('999')
    check(not app.apply_now(), 'corda 999 accettata')
    check('larghezza' in app.status_var.get().lower(), app.status_var.get())
    check(app.drawing is before, 'anteprima persa dopo errore')
    screenshot('05_errore.png')
    app.field_vars['larghezza'].set('25')
    check(app.apply_now(), 'ripristino corda fallito')

    app.field_vars['tetto'].set('V')
    app.field_vars['sagitta'].set('2')
    app.field_vars['raggio_inf'].set('2')
    check(app.apply_now(), 'V a due finestre rifiutata')
    app.select_index(0)
    pump()

    position = app._handle_canvas_position('top')
    check(position is not None, 'maniglia superiore non trovata')
    x, y = position
    duration_before = app.book['luci'][0]['durata']
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(x), y=int(y))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(x), y=int(y - 25))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(x), y=int(y - 25))
    pump()
    duration_after = app.book['luci'][0]['durata']
    check(duration_after > duration_before + 1.0,
          f'trascinamento non cambia la durata: {duration_before} -> {duration_after}')
    check(app.status_var.get().startswith('Pronto'), app.status_var.get())

    app.select_index(0)
    pump()
    height_before = app.book['luci'][0]['altezza']
    bottom_x, bottom_y = app._handle_canvas_position('bottom')
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(bottom_x), y=int(bottom_y))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(bottom_x), y=int(bottom_y + 14))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(bottom_x), y=int(bottom_y + 14))
    pump()
    height_after = app.book['luci'][0]['altezza']
    check(height_after > height_before + 0.5,
          f'maniglia inferiore non cambia altezza: {height_before} -> {height_after}')

    chord_before = app.book['luci'][0]['larghezza']
    side_x, side_y = app._handle_canvas_position('right')
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(side_x), y=int(side_y))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(side_x + 18), y=int(side_y))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(side_x + 18), y=int(side_y))
    pump()
    chord_after = app.book['luci'][0]['larghezza']
    check(chord_after > chord_before + 0.5,
          f'maniglia laterale non cambia corda: {chord_before} -> {chord_after}')

    base_before = app.book['luci'][0]['larghezza_inf']
    base_x, base_y = app._handle_canvas_position('base_right')
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(base_x), y=int(base_y))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(base_x + 18), y=int(base_y))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(base_x + 18), y=int(base_y))
    pump()
    base_after = app.book['luci'][0]['larghezza_inf']
    check(base_after > base_before + 0.3,
          f'maniglia base non cambia corda di base: {base_before} -> {base_after}')
    check(app.status_var.get().startswith('Pronto'), app.status_var.get())
    screenshot('06_maniglie.png')

    zoom_before = app._zoom
    app.draw_canvas.event_generate('<MouseWheel>', delta=120, x=620, y=320)
    pump()
    check(app._zoom > zoom_before, 'zoom con rotella non applicato')
    screenshot('07_zoom.png')
    app.zoom_fit()
    pump()

    app.notebook.select(1)
    pump()
    check(len(app.law_canvas.find_all()) > 20, 'grafico della legge di apertura vuoto')
    screenshot('08_legge_apertura.png')

    app.notebook.select(2)
    pump()
    check(len(app.summary_tree.get_children('')) == 3, 'riepilogo non popolato')
    check('area media totale' in app.summary_var.get(), app.summary_var.get())
    check('blowdown' in app.summary_extra_var.get(), app.summary_extra_var.get())
    rows = [app.summary_tree.item(iid)['values']
            for iid in app.summary_tree.get_children('')]
    check(str(rows[1][11]) == '108', f'area max scoperta travasi errata: {rows[1][11]}')
    check(str(rows[1][13]) == '22/22%', f'percentuale alesaggio errata: {rows[1][13]}')
    check('scoperta 65%' in str(rows[1][10]), f'nota scoperta mancante: {rows[1][10]}')
    check('area max scoperta travasi 215' in app.summary_extra_var.get(),
          app.summary_extra_var.get())
    max_chord = max(item['percento_sup'] for item in app.book['luci'])
    max_base = max(item['percento_inf'] for item in app.book['luci'])
    check(f'corda max {max_chord:.0f}% Ø' in app.summary_extra_var.get(),
          app.summary_extra_var.get())
    check(f'base max {max_base:.0f}% Ø' in app.summary_extra_var.get(),
          app.summary_extra_var.get())
    check('non del tutto scoperte al PMI' in app.warning_var.get(), app.warning_var.get())
    check('Travaso DX' in app.warning_var.get() and 'Travaso SX' in app.warning_var.get(),
          app.warning_var.get())
    screenshot('09_riepilogo.png')

    app.notebook.select(3)
    pump()
    check(len(app.jet_canvas.find_all()) > 60, 'scheda getto vuota')
    check(set(app._jet_port_ids.values()) == {0, 1, 2},
          f'getti mancanti: {set(app._jet_port_ids.values())}')
    check('Lavaggio' in app.jet_phase_var.get(), app.jet_phase_var.get())
    check('area scoperta scarico' in app.jet_detail_var.get(),
          app.jet_detail_var.get())
    check('non simula' in app.jet_detail_var.get(), app.jet_detail_var.get())
    screenshot('10_getto_lavaggio.png')

    flow_items = len(app.jet_canvas.find_all())
    app.jet_flow_var.set(False)
    app._draw_jet()
    pump()
    check(len(app.jet_canvas.find_all()) < flow_items, 'le frecce del flusso restano disegnate')
    app.jet_flow_var.set(True)
    app._draw_jet()
    pump()

    app.set_jet_angle(100)
    pump()
    check('Blowdown' in app.jet_phase_var.get(), app.jet_phase_var.get())
    screenshot('10b_getto_blowdown.png')
    app.set_jet_angle(250)
    pump()
    check('Scarico residuo' in app.jet_phase_var.get(), app.jet_phase_var.get())
    screenshot('10c_getto_scarico_residuo.png')
    app.set_jet_angle(0)
    pump()
    check('Tutte le luci chiuse' in app.jet_phase_var.get(), app.jet_phase_var.get())
    app.set_jet_angle(180)
    pump()

    transfer = app.book['luci'][1]
    span = transfer['spans'][0]
    midpoint = (span[0] + span[1]) / 2.0
    geometry = app._jet_geometry
    radians = math.radians(90.0 - midpoint)
    click_x = geometry['cx'] + (geometry['radius'] - 1.5) * math.cos(radians)
    click_y = geometry['cy'] - (geometry['radius'] - 1.5) * math.sin(radians)
    app.jet_canvas.event_generate('<Button-1>', x=int(click_x), y=int(click_y))
    pump()
    check(app.current_index == 1, f'clic sul getto non seleziona la luce: {app.current_index}')
    app.select_index(0)
    pump()

    app.notebook.select(4)
    pump()
    check(len(app.polar_canvas.find_all()) > 20, 'vista cilindro vuota')
    check(set(app._polar_port_ids.values()) == {0, 1, 2},
          f'archi cilindro mancanti: {set(app._polar_port_ids.values())}')
    selected_chord = f"{app.book['luci'][app.current_index]['percento_sup']:.1f}% Ø"
    check(selected_chord in app.info_var.get(), app.info_var.get())
    screenshot('10d_vista_cilindro.png')
    app.notebook.select(0)
    pump()

    app.select_index(0)
    count = len(app.luci_raw)
    app.add_port()
    pump()
    check(len(app.luci_raw) == count + 1, 'aggiunta luce fallita')
    check(app.apply_now(), 'nuova luce non valida')
    check(len(app.book['luci']) == count + 1, 'nuova luce non calcolata')
    check(app.current_index == count, 'nuova luce non selezionata')
    seam_index = app.current_index
    check(app.book['luci'][seam_index]['wrapped'], 'la luce a 180° non avvolge la giunzione')
    check(app.field_vars['angolo'].get().strip() == '180',
          f"angolo 180 mostrato come {app.field_vars['angolo'].get()!r}")
    seam_row = app.tree.item(f'p{seam_index}')['values']
    check(str(seam_row[3]) == '180', f'angolo in elenco errato: {seam_row[3]}')
    app.field_vars['larghezza'].set('12')
    app.field_vars['larghezza_inf'].set('0')
    app.field_vars['altezza'].set('12')
    app.field_vars['tetto'].set('V')
    app.field_vars['sagitta'].set('2')
    check(app.apply_now(), 'luce a V a 180° rifiutata')
    seam_port = app.book['luci'][seam_index]
    check(seam_port['wrapped'] and seam_port['larghezza_inf'] == 0.0,
          'la luce a V a 180° non ha base a punta')
    check(seam_port['tetto'] == 'v', 'tetto a V perso sulla giunzione')
    parts = [item for item in app.drawing['items']
             if item.get('role') == 'port' and item.get('duct') == seam_index]
    tags = [item for item in app.drawing['items']
            if item.get('role') == 'tag' and item.get('duct') == seam_index]
    check(len(parts) == 2, f'luce a 180°: attese 2 metà, trovate {len(parts)}')
    check(len(tags) == 2, f'luce a 180°: attesi 2 richiami, trovati {len(tags)}')
    screenshot('11_luce_180.png')
    app.notebook.select(3)
    pump()
    check(seam_index in set(app._jet_port_ids.values()),
          'luce a 180° assente dalla scheda getto')
    screenshot('11b_getto_180.png')
    app.notebook.select(4)
    pump()
    check(seam_index in set(app._polar_port_ids.values()),
          'luce a 180° assente dalla vista cilindro')
    screenshot('11c_cilindro_180.png')
    app.notebook.select(0)
    pump()
    app.delete_port()
    pump()
    check(len(app.luci_raw) == count, 'eliminazione luce a 180° fallita')
    check(app.book is not None and len(app.book['luci']) == count,
          'stato dopo eliminazione errato')
    app.select_index(0)
    pump()

    app.duplicate_port()
    pump()
    check(len(app.luci_raw) == count + 1, 'duplicazione fallita')
    app.delete_port()
    pump()
    check(len(app.luci_raw) == count, 'eliminazione duplicato fallita')

    app.cylinder_vars['alesaggio'].set('100')
    check(app.apply_now(), 'cilindro da 100 mm rifiutato')
    check(abs(app.drawing['width'] - math.pi * 100) < 1e-6, 'sviluppo cilindro grande errato')
    screenshot('12_cilindro_100.png')
    app.cylinder_vars['alesaggio'].set('50')
    check(app.apply_now(), 'ripristino cilindro fallito')
    app.select_index(0)
    pump()

    pdf_path = OUT / 'fasature.pdf'
    dxf_path = OUT / 'fasature.dxf'
    json_path = OUT / 'fasature.json'
    with patch.object(F.FasatureApp, '_ask_save',
                      side_effect=lambda suffix: str(OUT / ('fasature' + suffix))), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(app.export_pdf_dialog(), 'export PDF fallito')
        check(app.export_dxf_dialog(), 'export DXF fallito')
        check(app.save_dialog(), 'salvataggio JSON fallito')

    with open(json_path, encoding='utf-8') as handle:
        payload = json.load(handle)
    check(payload['versione'] == 6, 'versione JSON errata')
    for key in ('larghezza_inf', 'spostamento_sup', 'spostamento_inf', 'tetto',
                'sagitta', 'asimmetrica'):
        check(key in payload['luci'][0], f'{key} assente dal JSON')
    for legacy in ('durata_sx', 'durata_dx', 'lato_angolo', 'rampa_pct'):
        check(legacy not in payload['luci'][0], f'{legacy} ancora nel JSON')
    check(payload['luci'][0]['asimmetrica'] is False, 'asimmetria errata nel JSON')
    check(abs(payload['luci'][0]['spostamento_sup']) < 1e-9,
          'spostamento superiore errato')
    check('delta' not in payload['luci'][0], 'il JSON contiene valori calcolati')
    check('top_y' not in payload['luci'][0], 'il JSON contiene geometria calcolata')
    saved_duration = payload['luci'][0]['durata']
    saved_windows = payload['luci'][0]['finestre']
    saved_base = payload['luci'][0]['larghezza_inf']
    saved_shift = payload['luci'][0]['spostamento_inf']
    saved_tetto = payload['luci'][0]['tetto']
    check(saved_windows == 2, 'finestre non salvate')
    check(saved_tetto == 'v', 'tetto a V non salvato')
    print('JSON v6: valori obiettivo, V, base, traversino e spostamenti: OK')

    with fitz.open(pdf_path) as document:
        check(len(document) == 1, 'PDF atteso in una pagina')
        page = document[0]
        text = page.get_text()
        check('SAGOMA OBIETTIVO 1:1' in text, 'titolo PDF assente')
        check('2 finestre' in text, 'finestre assenti dalla legenda PDF')
        check('reale' in text, 'larghezza reale della finestra assente dal PDF')
        check('traversino 4.0' in text, 'traversino assente dalla legenda PDF')
        check('tetto a V' in text, 'tetto a V assente dalla legenda PDF')
        check('corda base' in text, 'corda di base assente dalla legenda PDF')
        check('SCAVARE' not in text.upper() and 'AGGIUNGERE' not in text.upper(),
              'il PDF parla ancora di scavare/aggiungere')
        lengths = pdf_line_lengths(page)
        check(any(abs(length - 50 * F.MM) < 0.2 for length in lengths), 'barra 50 mm assente')
        check(any(abs(length - math.pi * 50 * F.MM) < 0.2 for length in lengths),
              'sviluppo non in scala 1:1')
    print('PDF 1:1: V, base, traversino, barra 50 mm: OK')

    dxf = ezdxf.readfile(dxf_path)
    check(dxf.header['$INSUNITS'] == 4, 'unità DXF non millimetriche')
    layers = {layer.dxf.name for layer in dxf.layers}
    check({'TAGLIO', 'RIFERIMENTO', 'TESTO'} <= layers, 'layer DXF mancanti')
    cut = [p for p in dxf.modelspace().query('LWPOLYLINE') if p.dxf.layer == 'TAGLIO']
    check(len(cut) >= 3, f'polilinee di taglio attese >= 3, trovate {len(cut)}')
    texts = ' '.join(t.dxf.text for t in dxf.modelspace().query('TEXT'))
    check('SAGOMA OBIETTIVO' in texts, 'titolo assente dal DXF')
    print('DXF: unità mm, layer TAGLIO/RIFERIMENTO/TESTO, sagome chiuse: OK')

    app.field_vars['durata'].set('190')
    app.field_vars['finestre'].set('1')
    app.field_vars['traversino'].set('0')
    check(app.apply_now(), 'modifica prima della ricarica fallita')
    with patch.object(F.filedialog, 'askopenfilename', return_value=str(json_path)), \
            patch.object(F.messagebox, 'askyesno', return_value=True), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(app.load_dialog(), 'ricarica del progetto fallita')
    pump()
    check(abs(app.book['luci'][0]['durata'] - saved_duration) < 0.2,
          'durata non ricaricata')
    check(app.book['luci'][0]['finestre'] == 2, 'finestre non ricaricate')
    check(abs(app.book['luci'][0]['larghezza_inf'] - saved_base) < 0.01,
          'corda di base non ricaricata')
    check(abs(app.book['luci'][0]['spostamento_inf'] - saved_shift) < 0.01,
          'spostamento base non ricaricato')
    check(app.book['luci'][0]['tetto'] == 'v', 'tetto a V non ricaricato')
    check(app.drawing is not None, 'anteprima assente dopo la ricarica')
    check(len(app.luci_raw) == 3, 'numero luci errato dopo la ricarica')
    screenshot('13_dopo_caricamento.png')
    print('Ricarica JSON: durata, V, base, finestre e disegno ripristinati: OK')

    app.select_index(0)
    pump()
    for key, value in {
            'durata': '200', 'finestre': '1', 'traversino': '0',
            'larghezza': '25', 'larghezza_inf': '25', 'spostamento_inf': '0',
            'altezza': '19.73', 'tetto': 'piatto', 'sagitta': '0',
            'raggio_sup': '4', 'raggio_inf': '3'}.items():
        app.field_vars[key].set(value)
    check(app.apply_now(), 'ripristino luce base fallito')
    port = app.book['luci'][0]
    area_before = port['area_mm2']
    duration_before = port['durata']
    check(abs(area_before - 505.688) < 0.05, f'area base inattesa: {area_before}')
    check(not app.asym_var.get(), 'asimmetria già attiva')

    app.asym_check.invoke()
    pump()
    port = app.book['luci'][0]
    check(app.asym_var.get() and port['asimmetrica'], 'lati indipendenti non attivati')
    check(abs(port['area_mm2'] - area_before) < 0.01,
          f"l'attivazione cambia la forma: {area_before} -> {port['area_mm2']}")
    check(abs(port['durata'] - duration_before) < 0.05,
          f"l'attivazione cambia la durata max: {duration_before} -> {port['durata']}")
    check(str(app.durata_entry.cget('state')) == 'normal',
          f"durata non modificabile: {app.durata_entry.cget('state')}")
    check(str(app.shift_sup_entry.cget('state')) == 'normal',
          'spostamento superiore non attivo')
    check(str(app.tetto_combo.cget('state')) == 'readonly', 'tetto non attivo')
    check(str(app.sagitta_entry.cget('state')) == 'normal', 'sagitta non attiva')
    check(float(app.field_vars['spostamento_sup'].get()) == 0.0,
          'spostamento superiore iniziale errato')
    check('SX' in app.info_var.get() and 'DX' in app.info_var.get(),
          f"durate SX/DX assenti: {app.info_var.get()}")
    screenshot('14_lati_indipendenti.png')

    app.field_vars['spostamento_sup'].set('3')
    check(app.apply_now(), 'spostamento superiore rifiutato')
    port = app.book['luci'][0]
    nominal = F.x_of_angle(0.0, app.book['cilindro']['alesaggio'])
    check(abs(port['top_center_x'] - nominal - 3.0) < 1e-6,
          f"spostamento sup non applicato: {port['top_center_x'] - nominal}")
    check(abs(port['spostamento_sup'] - 3.0) < 1e-9, port['spostamento_sup'])
    check('spostata sup +3.0 mm' in app.info_var.get(), app.info_var.get())

    app.field_vars['tetto'].set('V')
    app.field_vars['sagitta'].set('2')
    check(app.apply_now(), 'tetto a V con lati indipendenti rifiutato')
    port = app.book['luci'][0]
    check(port['tetto'] == 'v' and abs(port['sagitta'] - 2.0) < 1e-9,
          f"tetto a V non applicato: {port['tetto']} {port['sagitta']}")
    screenshot('15_lati_indipendenti_v.png')
    app.field_vars['tetto'].set('piatto')
    app.field_vars['sagitta'].set('0')
    check(app.apply_now(), 'ripristino tetto piatto fallito')
    port = app.book['luci'][0]

    def edge_positions(item):
        half = item['larghezza_arco'] / 2.0
        return item['top_center_x'] - half, item['top_center_x'] + half

    left_before, right_before = edge_positions(port)
    chord_before = port['larghezza']
    shift_before = port['spostamento_sup']
    duration_target = port['durata']
    px, py = app._handle_canvas_position('right')
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(px), y=int(py))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(px + 16), y=int(py))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(px + 16), y=int(py))
    pump()
    port = app.book['luci'][0]
    left_after, right_after = edge_positions(port)
    chord_after = port['larghezza']
    shift_after = port['spostamento_sup']
    check(abs(left_after - left_before) < 0.1,
          f'il bordo sinistro si muove: {left_before} -> {left_after}')
    check(right_after > right_before + 1.0,
          f'il bordo destro non si allarga: {right_before} -> {right_after}')
    check(chord_after > chord_before + 1.0,
          f'la corda non cresce: {chord_before} -> {chord_after}')
    check(shift_after > shift_before + 0.1,
          f'lo spostamento non segue il bordo: {shift_before} -> {shift_after}')
    check(abs(port['durata'] - duration_target) < 0.05,
          f'il trascinamento laterale cambia la durata: {port["durata"]}')

    px, py = app._handle_canvas_position('left')
    app.draw_canvas.event_generate('<ButtonPress-1>', x=int(px), y=int(py))
    app.draw_canvas.event_generate('<B1-Motion>', x=int(px + 12), y=int(py))
    pump()
    app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(px + 12), y=int(py))
    pump()
    port = app.book['luci'][0]
    left_final, right_final = edge_positions(port)
    check(abs(right_final - right_after) < 0.1,
          f'il bordo destro si muove: {right_after} -> {right_final}')
    check(left_final > left_after + 0.8,
          f'il bordo sinistro non rientra: {left_after} -> {left_final}')
    check(port['larghezza'] < chord_after - 0.5,
          f'la corda non si riduce: {chord_after} -> {port["larghezza"]}')
    check(port['spostamento_sup'] > shift_after + 0.1,
          f'lo spostamento non aumenta: {shift_after} -> {port["spostamento_sup"]}')
    check(abs(port['durata'] - duration_target) < 0.05,
          f'il trascinamento del bordo cambia la durata: {port["durata"]}')
    check('spostata sup' in app.info_var.get(), app.info_var.get())
    screenshot('16_bordi_indipendenti.png')

    app.notebook.select(4)
    pump()
    labels = [app.polar_canvas.itemcget(item, 'text')
              for item in app.polar_canvas.find_all()
              if app.polar_canvas.type(item) == 'text']
    check(any('lati indipendenti' in text for text in labels),
          f"lati indipendenti assenti dalla vista cilindro: {labels}")
    check(any(text.startswith('SX ') for text in labels),
          f"durate SX assenti dalla vista cilindro: {labels}")
    check(not any('rampa' in text.lower() for text in labels),
          f"etichette rampa ancora presenti: {labels}")
    screenshot('17_vista_cilindro_lati.png')
    app.notebook.select(0)
    pump()

    app.notebook.select(2)
    pump()
    rows = [app.summary_tree.item(iid)['values']
            for iid in app.summary_tree.get_children('')]
    check(str(rows[0][5]) == f"{port['durata_sx']:.1f}",
          f"riepilogo SX errato: {rows[0][5]}")
    check(str(rows[0][6]) == f"{port['durata_dx']:.1f}",
          f"riepilogo DX errato: {rows[0][6]}")
    check('lati indipendenti' in str(rows[0][10]), rows[0][10])
    check('sup +' in str(rows[0][10]), rows[0][10])
    check('rampa' not in str(rows[0][10]).lower(), rows[0][10])
    screenshot('18_riepilogo_lati.png')
    app.notebook.select(0)
    pump()

    asym_path = OUT / 'lati_indipendenti.json'
    with patch.object(F.FasatureApp, '_ask_save',
                      side_effect=lambda suffix: str(OUT / ('lati_indipendenti' + suffix))), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(app.save_dialog(), 'salvataggio lati indipendenti fallito')
    with open(asym_path, encoding='utf-8') as handle:
        asym_payload = json.load(handle)
    first = asym_payload['luci'][0]
    check(asym_payload['versione'] == 6, 'versione JSON asimmetrica errata')
    check(first['asimmetrica'] is True, 'lati indipendenti non salvati')
    check(abs(first['spostamento_sup'] - port['spostamento_sup']) < 1e-6,
          first['spostamento_sup'])
    check(abs(first['larghezza'] - port['larghezza']) < 1e-6, first['larghezza'])
    check(abs(first['durata'] - duration_target) < 1e-6, first['durata'])
    for legacy in ('durata_sx', 'durata_dx', 'lato_angolo', 'rampa_pct'):
        check(legacy not in first, f'{legacy} ancora nel JSON')
    print('JSON v6: spostamento superiore, corda e lati indipendenti salvati: OK')

    app.field_vars['spostamento_sup'].set('0.5')
    check(app.apply_now(), 'modifica dello spostamento prima della ricarica fallita')
    with patch.object(F.filedialog, 'askopenfilename', return_value=str(asym_path)), \
            patch.object(F.messagebox, 'askyesno', return_value=True), \
            patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(app.load_dialog(), 'ricarica dei lati indipendenti fallita')
    pump()
    port = app.book['luci'][0]
    check(app.asym_var.get() and port['asimmetrica'],
          'lati indipendenti persi nella ricarica')
    check(abs(port['spostamento_sup'] - first['spostamento_sup']) < 1e-6,
          port['spostamento_sup'])
    check(abs(port['larghezza'] - first['larghezza']) < 0.01, port['larghezza'])
    check(abs(port['durata'] - first['durata']) < 0.05, port['durata'])
    check(str(app.shift_sup_entry.cget('state')) == 'normal',
          'spostamento superiore non attivo dopo la ricarica')
    check(str(app.tetto_combo.cget('state')) == 'readonly', 'tetto non attivo')
    check(str(app.sagitta_entry.cget('state')) == 'normal', 'sagitta non attiva')
    screenshot('19_lati_ricaricati.png')

    app.asym_check.invoke()
    pump()
    port = app.book['luci'][0]
    check(not app.asym_var.get() and not port['asimmetrica'],
          'lati indipendenti non disattivati')
    check(str(app.durata_entry.cget('state')) == 'normal', 'durata ancora bloccata')
    check(str(app.shift_sup_entry.cget('state')) == 'disabled',
          'spostamento superiore ancora attivo')
    check(abs(port['spostamento_sup']) < 1e-9, port['spostamento_sup'])
    check(float(app.field_vars['spostamento_sup'].get()) == 0.0,
          app.field_vars['spostamento_sup'].get())
    check(str(app.tetto_combo.cget('state')) == 'readonly', 'tetto ancora bloccato')
    check(str(app.sagitta_entry.cget('state')) == 'normal', 'sagitta ancora bloccata')
    check('SX' in app.info_var.get() and 'DX' in app.info_var.get(),
          app.info_var.get())
    check(abs(port['durata'] - duration_target) < 0.05,
          f"la disattivazione cambia la durata: {port['durata']}")
    screenshot('20_lati_spenti.png')

    scenario = {
        'versione': 6,
        'cilindro': dict(F.DEFAULT_CYLINDER),
        'luci': [
            dict(nome='Scarico', tipo='scarico', angolo=0, durata=196, larghezza=30,
                 larghezza_inf=18, spostamento_sup=0, spostamento_inf=0, altezza=18.0,
                 finestre=2, traversino=3, raggio_sup=3, raggio_inf=2, tetto='piatto',
                 sagitta=0, asimmetrica=False),
            dict(nome='Primario DX', tipo='travaso', angolo=68, durata=175, larghezza=24,
                 larghezza_inf=22, spostamento_sup=0, spostamento_inf=0, altezza=16.0,
                 finestre=1, traversino=0, raggio_sup=2.5, raggio_inf=2, tetto='piatto',
                 sagitta=0, asimmetrica=False),
            dict(nome='Secondario DX', tipo='travaso', angolo=112, durata=132, larghezza=22,
                 larghezza_inf=20, spostamento_sup=0, spostamento_inf=0, altezza=15.0,
                 finestre=1, traversino=0, raggio_sup=2.5, raggio_inf=2, tetto='piatto',
                 sagitta=0, asimmetrica=False),
        ],
    }
    scenario_path = OUT / 'primario_secondario.json'
    scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2),
                             encoding='utf-8')
    with patch.object(F.messagebox, 'showinfo'), \
            patch.object(F.messagebox, 'showerror', unexpected_error):
        check(app.load_path(str(scenario_path)), 'scenario adiacenza non caricato')
    pump()
    check(app.select_index(1), 'primario non selezionato')
    pump()
    check(app.current_index == 1, app.current_index)
    prim = app.book['luci'][1]
    sec = app.book['luci'][2]
    check(any('Primario DX e Secondario DX si sovrappongono' in warning
              for warning in app.book['avvisi']), app.book['avvisi'])
    check('Primario DX e Secondario DX si sovrappongono' in app.warning_var.get(),
          app.warning_var.get())
    left_top = prim['spans'][0][0]
    left_base = prim['spans_bottom'][0][0]
    screenshot('21_adiacenza_prima.png')

    app.asym_check.invoke()
    pump()
    check(app.book['luci'][1]['asimmetrica'],
          'lati indipendenti non attivati sul primario')
    target_angle = 84.5
    radius = app.book['cilindro']['alesaggio'] / 2.0

    def drag_edge(name, target):
        port = app.book['luci'][1]
        current = (port['spans'][0][1] if name == 'right'
                   else port['spans_bottom'][0][1])
        dx = -radius * math.radians(current - target) * app._scale
        x, y = app._handle_canvas_position(name)
        check(x is not None, f'maniglia {name} assente')
        app.draw_canvas.event_generate('<ButtonPress-1>', x=int(round(x)), y=int(round(y)))
        app.draw_canvas.event_generate('<B1-Motion>', x=int(round(x + dx)),
                                       y=int(round(y)))
        pump()
        app.draw_canvas.event_generate('<ButtonRelease-1>', x=int(round(x + dx)),
                                       y=int(round(y)))
        pump()

    drag_edge('right', target_angle)
    prim = app.book['luci'][1]
    check(abs(prim['spans'][0][0] - left_top) < 0.05,
          f'il bordo superiore sinistro si muove: {left_top} -> {prim["spans"][0][0]}')
    check(prim['spans'][0][1] < sec['spans'][0][0],
          f'sovrapposizione superiore rimasta: {prim["spans"][0][1]} vs {sec["spans"][0][0]}')
    check(abs(prim['spans'][0][1] - target_angle) < 0.3,
          f'il bordo non segue il mouse 1:1: {prim["spans"][0][1]}')
    check(any('alla base' in warning for warning in app.book['avvisi']),
          app.book['avvisi'])
    screenshot('22_adiacenza_top.png')

    drag_edge('base_right', target_angle)
    prim = app.book['luci'][1]
    check(abs(prim['spans_bottom'][0][0] - left_base) < 0.05,
          f'il bordo base sinistro si muove: {left_base} -> {prim["spans_bottom"][0][0]}')
    check(prim['spans_bottom'][0][1] < sec['spans_bottom'][0][0],
          f'sovrapposizione base rimasta: {prim["spans_bottom"][0][1]} '
          f'vs {sec["spans_bottom"][0][0]}')
    check(abs(prim['spans_bottom'][0][1] - target_angle) < 0.3,
          f'la base non segue il mouse 1:1: {prim["spans_bottom"][0][1]}')
    check(abs(prim['spans'][0][1] - prim['spans_bottom'][0][1]) < 0.3,
          f"lato destro non verticale: {prim['spans'][0][1]} "
          f"vs {prim['spans_bottom'][0][1]}")
    check(not any('Primario DX e Secondario DX' in warning
                  for warning in app.book['avvisi']), app.book['avvisi'])
    check('Primario DX e Secondario DX' not in app.warning_var.get(),
          app.warning_var.get())
    check(prim['spostamento_sup'] < -0.5, prim['spostamento_sup'])
    check(prim['spostamento_inf'] < -0.5, prim['spostamento_inf'])
    screenshot('23_adiacenza_dopo.png')
    print('Adiacenza primario/secondario: bordo 1:1, lato raddrizzato e avviso risolto: OK')

    print('Lati indipendenti: bordi fermi, spostamento, tetto attivo e ricarica: OK')
    print('GUI v6: getto, vista cilindro, lati indipendenti, forma V, export: OK')


try:
    run()
finally:
    try:
        root.destroy()
    except tk.TclError:
        pass

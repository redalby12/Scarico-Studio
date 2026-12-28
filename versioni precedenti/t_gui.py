import copy
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import struct
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch

import ezdxf
import pymupdf as fitz
from PIL import Image, ImageGrab

import master as M
from test_master import AM6_50, TPR77


PARENT = Path(__file__).resolve().parent
assert PARENT.is_dir()
OUT = Path(tempfile.mkdtemp(prefix='_gui_test_v8_', dir=PARENT))
print('GUI artifacts:', OUT)
root = tk.Tk()
app = M.CombinedApp(root)
app.app1.var_auto.set(False)
errors = []


def save_dialog(**kwargs):
    return str(OUT / kwargs['initialfile'])


def message_error(title, text):
    raise AssertionError(f'{title}: {text}')


def screenshot(name, screen=False):
    root.update()
    if screen:
        root.attributes('-topmost', True)
        root.lift()
        root.update()
    if screen or sys.platform != 'win32':
        ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                            root.winfo_rootx() + root.winfo_width(),
                            root.winfo_rooty() + root.winfo_height())).save(OUT / name)
        if screen:
            root.attributes('-topmost', False)
        return
    # Capture the actual Tk client, not an unrelated foreground window covering it.
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    signatures = (
        (user.GetAncestor, [wintypes.HWND, wintypes.UINT], wintypes.HWND),
        (user.GetDC, [wintypes.HWND], wintypes.HDC),
        (user.ReleaseDC, [wintypes.HWND, wintypes.HDC], ctypes.c_int),
        (user.PrintWindow, [wintypes.HWND, wintypes.HDC, wintypes.UINT], wintypes.BOOL),
        (gdi.CreateCompatibleDC, [wintypes.HDC], wintypes.HDC),
        (gdi.CreateCompatibleBitmap, [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP),
        (gdi.SelectObject, [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ),
        (gdi.GetDIBits, [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT], ctypes.c_int),
        (gdi.DeleteObject, [wintypes.HGDIOBJ], wintypes.BOOL),
        (gdi.DeleteDC, [wintypes.HDC], wintypes.BOOL),
    )
    for function, arguments, result in signatures:
        function.argtypes, function.restype = arguments, result
    hwnd = user.GetAncestor(root.winfo_id(), 2)
    width, height = root.winfo_width(), root.winfo_height()
    source = user.GetDC(hwnd)
    target = gdi.CreateCompatibleDC(source)
    bitmap = gdi.CreateCompatibleBitmap(source, width, height)
    old = gdi.SelectObject(target, bitmap)
    try:
        assert user.PrintWindow(hwnd, target, 3), 'Native Tk screenshot failed'
        gdi.SelectObject(target, old)
        pixels = ctypes.create_string_buffer(width * height * 4)
        header = ctypes.create_string_buffer(struct.pack('<IiiHHIIiiII', 40, width, -height,
                                                         1, 32, 0, len(pixels), 0, 0, 0, 0))
        assert gdi.GetDIBits(target, bitmap, 0, height, pixels, header, 0) == height
        Image.frombytes('RGB', (width, height), pixels.raw, 'raw', 'BGRX').save(OUT / name)
    finally:
        gdi.SelectObject(target, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(target)
        user.ReleaseDC(hwnd, source)


def verify_pdf(path, pat, tiled=False):
    mm = 72 / 25.4
    poly, _ = M.cut_outline(pat, pat.get('tab', 0), num_pts=200)
    with fitz.open(path) as document:
        assert (len(document) > 1) if tiled else (len(document) == 1)
        for page in document:
            assert '50 mm' in page.get_text()
            drawings = page.get_drawings()
            assert any(item[0] == 'l' and abs(item[1].y - item[2].y) < .001
                       and abs(abs(item[1].x - item[2].x) - 50 * mm) < .001
                       for drawing in drawings for item in drawing['items'])
            if not tiled:
                outline = next(drawing for drawing in drawings
                               if abs(drawing['width'] - .6) < .001)
                rect = outline['rect']
                assert abs(rect.width / mm - (max(x for x, _ in poly) - min(x for x, _ in poly))) < .001
                assert abs(rect.height / mm - (max(y for _, y in poly) - min(y for _, y in poly))) < .001
        print('PDF', path.name, 'pages', len(document), 'scala e barra 50 mm: OK')


def verify():
    try:
        studio = app.app2
        thermal_case = dict(AM6_50, int_duct=100, egt_meas=700, egt_meas2=500, egt_meas2_pos=200)
        for values in (AM6_50, thermal_case, TPR77):
            app.app1._apply_params(M.DEFAULTS)
            app.app1._apply_params(values)
            app.app1.calculate_exhaust(silent=True, new_project=True)
            data = app.app1.calculated_data
            assert data is not None
            assert studio.project_data is data
            assert studio.flat_patterns
            if 'egt_meas' in values:
                assert abs(data['derived']['egt'] - values['egt_meas']) < .2
            print('case', values['cc'], 'belly', data['derived']['belly_d'],
                  'header', data['derived']['header_len'])
        screenshot('tpr77_profile.png')
        results_tabs = app.app1.cv_timing.master.master
        results_tabs.select(1)
        screenshot('tpr77_timing.png')
        results_tabs.select(2)
        root.update()
        assert len(app.app1.tree.get_children()) == 9
        app.app1.tree.xview_moveto(1)
        screenshot('tpr77_sections.png', screen=True)
        results_tabs.select(0)
        with patch.object(M.filedialog, 'asksaveasfilename', save_dialog), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            app.app1.export_json()
            app.app1.export_report()
            app.app1.export_csv()
            app.notebook.select(app.tab2)
            studio.notebook.select(studio.tab_patterns)
            studio.lst_pieces.selection_clear(0, tk.END)
            studio.lst_pieces.selection_set(0)
            studio._redraw_selected_pattern()
            studio.export_dxf()
            studio.export_pdf_1to1()
        name = data['project_name']
        for filename in (f'{name}.json', f'{name}_report.txt', f'{name}_sezioni.csv',
                         f'{name}_sagome.dxf'):
            assert (OUT / filename).stat().st_size > 100, filename
        pat = studio._selected_pattern()
        pdf = OUT / f"{pat['num']:02d}_{pat['name'].replace(' ', '_')}_1a1.pdf"
        verify_pdf(pdf, pat)
        cad = ezdxf.readfile(OUT / f'{name}_sagome.dxf')
        assert cad.header['$INSUNITS'] == 4
        contours = list(cad.modelspace().query('LWPOLYLINE[layer=="TAGLIO"]'))
        assert len(contours) == len(studio.flat_patterns)
        poly, _ = M.cut_outline(pat, pat.get('tab', 0), num_pts=100)
        x0, y0 = min(x for x, _ in poly), min(y for _, y in poly)
        assert contours[0].closed
        for actual, (x, y) in zip(contours[0].get_points('xy'), poly):
            assert abs(actual[0] - (x - x0)) < 1e-7
            assert abs(actual[1] + (y - y0)) < 1e-7
        saved = json.loads((OUT / f'{name}.json').read_text(encoding='utf-8'))
        assert saved['derived']['belly_d'] == data['derived']['belly_d']
        screenshot('tpr77_patterns.png')

        invalid_path = OUT / 'invalid_project.json'
        for mutation in ('parameters', 'segmentation'):
            invalid = copy.deepcopy(saved)
            if mutation == 'parameters':
                invalid['parameters']['ex_area'] = 'nan'
            else:
                invalid['parameters']['target_rpm'] = 2000
                for section in invalid['sections']:
                    section['target_len'] = 2
            invalid_path.write_text(json.dumps(invalid), encoding='utf-8')
            previous_data, previous_patterns = studio.project_data, studio.flat_patterns
            with patch.object(M.filedialog, 'askopenfilename', return_value=str(invalid_path)), \
                    patch.object(M.messagebox, 'showerror') as error_dialog:
                app.app1.load_project_file()
                assert error_dialog.call_count == 1
            assert studio.project_data is previous_data
            assert studio.flat_patterns is previous_patterns
            assert app.app1.calculated_data is previous_data

        valid = copy.deepcopy(saved)
        valid['parameters']['flange_d'] = 26
        valid['derived']['belly_d'] = 999
        valid_path = OUT / 'recalculate_project.json'
        valid_path.write_text(json.dumps(valid, allow_nan=False), encoding='utf-8')
        with patch.object(M.filedialog, 'askopenfilename', return_value=str(valid_path)), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            studio.load_json_project()
        assert studio.project_data is app.app1.calculated_data
        assert abs(studio.project_data['derived']['belly_d'] - 97.51961987339669) < 1e-6
        assert float(app.app1.vars['flange_d'].get()) == 26
        fractional = copy.deepcopy(saved)
        fractional['parameters']['target_rpm'] = 2000
        for section in fractional['sections']:
            section['target_len'] = 4.6
        valid_path.write_text(json.dumps(fractional, allow_nan=False), encoding='utf-8')
        with patch.object(M.filedialog, 'askopenfilename', return_value=str(valid_path)), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            studio.load_json_project()
        expected = M.compute_exhaust(fractional['parameters'])
        count = sum(max(1, round(section['len'] / 4.6)) for section in expected['sections'])
        assert count <= 1000
        assert len(studio.flat_patterns) == count
        assert all(float(item['var_tlen'].get()) == 4.6 for item in studio.control_vars)
        studio.load_project_from_data(copy.deepcopy(saved))

        for key, value in dict(thickness='1.2', weld='0.7', tab='3', sheet_w='1250', sheet_h='2400',
                               bevel_start_w='12', bevel_end_w='14').items():
            getattr(studio, 'var_' + key).set(value)
        studio.var_bevel_start.set(True)
        studio.var_bevel_end.set(True)
        studio.var_stagger.set(True)
        studio.on_bevel_change()
        belly = next(item for item in studio.control_vars if item['sec']['name'] == 'Belly')
        belly['var_bend'].set('20')
        belly['var_tlen'].set('24')
        for item in studio.control_vars:
            if item['sec']['name'] in M.BEVEL_NAMES:
                item['var_tlen'].set('6')
        assert studio.flat_patterns
        assert all(p['thickness'] == 1.2 for p in studio.flat_patterns)
        assert abs(sum(s['len'] for s in studio.active_sections) - data['derived']['total_len']) < 1e-7
        studio.notebook.select(studio.tab_bend)
        screenshot('tpr77_bend_controls.png')
        studio.notebook.select(studio.tab_patterns)
        index = next(i for i, p in enumerate(studio.flat_patterns) if p['section'] == 'Pancia')
        studio.lst_pieces.selection_clear(0, tk.END)
        studio.lst_pieces.selection_set(index)
        studio._redraw_selected_pattern()
        screenshot('tpr77_curved_patterns.png')
        with patch.object(M.filedialog, 'asksaveasfilename',
                          side_effect=lambda **kw: str(OUT / ('curved_' + kw['initialfile']))), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            studio.export_selected_dxf()
            studio.export_pdf_1to1()
        pat = studio._selected_pattern()
        # La pancia v9 (ø97.5 mm) sviluppata con la curva supera il foglio A4: la stampa 1:1 va in due pagine.
        verify_pdf(OUT / f"curved_{pat['num']:02d}_{pat['name'].replace(' ', '_')}_1a1.pdf", pat, tiled=True)
        curved_cad = ezdxf.readfile(OUT / f"curved_{pat['num']:02d}_{pat['name'].replace(' ', '_')}.dxf")
        assert len(list(curved_cad.modelspace().query('LWPOLYLINE'))) == 1

        edited_path = OUT / 'edited_studio.json'
        before = copy.deepcopy(app.app1.calculated_data)
        actual_patterns = copy.deepcopy(studio.flat_patterns)
        actual_outlines = [M.cut_outline(pat, pat['tab']) for pat in actual_patterns]
        actual_controls = {key: getattr(studio, 'var_' + key).get() for key in M.STUDIO_DEFAULTS}
        actual_sections = {item['sec']['name']: (float(item['var_tlen'].get()), float(item['var_bend'].get()))
                           for item in studio.control_vars}
        with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(edited_path)), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            app.app1.export_json()
        assert app.app1.calculated_data == before
        fresh_window = tk.Toplevel(root)
        fresh_window.withdraw()
        try:
            fresh = M.CombinedApp(fresh_window)
            fresh.app1.var_auto.set(False)
            with patch.object(M.filedialog, 'askopenfilename', return_value=str(edited_path)), \
                    patch.object(M.messagebox, 'showerror', message_error):
                fresh.app1.load_project_file()
            assert fresh.app2.flat_patterns == actual_patterns
            assert [M.cut_outline(pat, pat['tab']) for pat in fresh.app2.flat_patterns] == actual_outlines
            assert {key: getattr(fresh.app2, 'var_' + key).get() for key in M.STUDIO_DEFAULTS} == actual_controls
            assert {item['sec']['name']: (float(item['var_tlen'].get()), float(item['var_bend'].get()))
                    for item in fresh.app2.control_vars} == actual_sections
        finally:
            fresh_window.destroy()

        invalid = json.loads(edited_path.read_text(encoding='utf-8'))
        invalid['studio']['thickness'] = 'nan'
        invalid_path.write_text(json.dumps(invalid, allow_nan=False), encoding='utf-8')
        previous_data, previous_patterns = studio.project_data, studio.flat_patterns
        with patch.object(M.filedialog, 'askopenfilename', return_value=str(invalid_path)), \
                patch.object(M.messagebox, 'showerror') as error_dialog:
            app.app1.load_project_file()
        assert error_dialog.call_count == 1
        assert studio.project_data is previous_data
        assert studio.flat_patterns is previous_patterns
        assert app.app1.calculated_data is previous_data

        studio.var_bevel_start_w.set('15')
        draft_path = OUT / 'refused_draft.json'
        with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(draft_path)), \
                patch.object(M.messagebox, 'showerror'):
            app.app1.export_json()
        assert not draft_path.exists()
        studio.on_bevel_change()
        assert studio.flat_patterns

        diffuser = next(item for item in studio.control_vars if item['sec']['name'] == 'Diffuser A')
        diffuser['var_bend'].set('20')
        assert not studio.flat_patterns
        assert all(str(button['state']) == 'disabled' for button in studio.pattern_export_buttons)
        screenshot('tpr77_conical_limit.png')
        diffuser['var_bend'].set('0')
        assert studio.flat_patterns
        studio.var_thickness.set('nan')
        assert not studio.flat_patterns
        studio.var_thickness.set('1.0')
        assert studio.flat_patterns
        header = next(item for item in studio.control_vars if item['sec']['name'] == 'Header')
        header['var_tlen'].set('')
        studio.on_bevel_change()
        assert studio._bevel_error and not studio.flat_patterns
        header['var_tlen'].set('30')
        assert studio._bevel_error is None and studio.flat_patterns
        assert all(str(button['state']) == 'normal' for button in studio.pattern_export_buttons)
        studio.notebook.select(studio.tab_bend)
        screenshot('tpr77_recovered_controls.png')

        studio.var_bevel_start_w.set('30')
        studio.var_bevel_end_w.set('30')
        studio.on_bevel_change()
        app.app1.vars['target_rpm'].set('20000')
        app.app1.calculate_exhaust(silent=True)
        assert app.app1.calculated_data is not None
        assert not studio.flat_patterns
        app.app1.vars['target_rpm'].set('12500')
        app.app1.calculate_exhaust(silent=True)
        assert app.app1.calculated_data is not None
        assert studio.flat_patterns

        app.notebook.select(app.tab1)
        for key, invalid_value, restored in (('ex_area', 'nan', '690'), ('target_rpm', 'nan', '12500')):
            app.app1.vars[key].set(invalid_value)
            app.app1.calculate_exhaust(silent=True)
            assert app.app1.calculated_data is None, 'Risultato motore obsoleto ancora esportabile'
            assert str(app.app1.btn_export['state']) == 'disabled'
            assert not app.app1.cv_profile.find_all()
            assert not app.app1.tree.get_children()
            assert not studio.flat_patterns
            assert not studio.canvas_2d.find_all()
            assert all(str(button['state']) == 'disabled' for button in studio.pattern_export_buttons)
            app.app1.vars[key].set(restored)
            app.app1.calculate_exhaust(silent=True)
            assert app.app1.calculated_data is not None
            assert studio.flat_patterns
            belly = next(item for item in studio.control_vars if item['sec']['name'] == 'Belly')
            assert belly['var_bend'].get() == '20'

        studio.var_weld.set('0')
        studio.var_tab.set('0')
        studio._generate_flat_patterns_from_segments([
            dict(sec_name='Belly', r1=80, r2=80, seg_len=600, miter_start=0, miter_end=0)])
        studio.lst_pieces.selection_set(0)
        studio._redraw_selected_pattern()
        pat = studio._selected_pattern()
        assert abs(pat['r1'] - 80.5) < 1e-7
        with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(OUT / 'tiled_1to1.pdf')), \
                patch.object(M.messagebox, 'showinfo'), \
                patch.object(M.messagebox, 'showerror', message_error):
            studio.export_pdf_1to1()
        verify_pdf(OUT / 'tiled_1to1.pdf', pat, tiled=True)
        print('GUI, ipotesi acustiche, export CAD/PDF, progetti completi, curve e recupero input: OK')
    except BaseException as error:
        errors.append(error)
    finally:
        root.update_idletasks()
        for job in root.tk.call('after', 'info'):
            root.after_cancel(job)
        root.destroy()


root.after(300, verify)
root.mainloop()
if errors:
    raise errors[0]

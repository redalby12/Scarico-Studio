import copy
import csv
import json
import math
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import master as M
from test_master import calculate, TPR77


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = calculate(**TPR77)

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = M.CombinedApp(self.root)
        self.app.app1.var_auto.set(False)
        self.studio = self.app.app2
        self.studio.load_project_from_data(copy.deepcopy(self.data), sync_app1=False)

    def tearDown(self):
        self.root.update_idletasks()
        for job in self.root.tk.call('after', 'info'):
            self.root.after_cancel(job)
        self.root.destroy()

    def _edit_fabrication(self):
        studio = self.studio
        for key, value in dict(bevel_start_w='12', bevel_end_w='14', thickness='1.2',
                               weld='0.7', tab='3', sheet_w='1250', sheet_h='2400').items():
            getattr(studio, 'var_' + key).set(value)
        studio.var_bevel_start.set(True)
        studio.var_bevel_end.set(True)
        studio.var_stagger.set(True)
        studio.on_bevel_change()
        edits = {'Header': ('25', '0'), 'Belly': ('24', '16'),
                 'Belly Start Bevel': ('6', '0'), 'Belly End Bevel': ('7', '0')}
        for item in studio.control_vars:
            if item['sec']['name'] in edits:
                target, bend = edits[item['sec']['name']]
                item['var_tlen'].set(target)
                item['var_bend'].set(bend)
        self.assertTrue(studio.flat_patterns)

    @staticmethod
    def _controls(studio):
        names = ('bevel_start', 'bevel_end', 'bevel_start_w', 'bevel_end_w',
                 'thickness', 'weld', 'tab', 'sheet_w', 'sheet_h', 'stagger')
        return {key: getattr(studio, 'var_' + key).get() for key in names}

    @staticmethod
    def _sections(studio):
        return {item['sec']['name']: (float(item['var_tlen'].get()), float(item['var_bend'].get()))
                for item in studio.control_vars}

    def test_json_export_roundtrips_real_studio_patterns_without_mutating_calculation(self):
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        self._edit_fabrication()
        original = copy.deepcopy(self.app.app1.calculated_data)
        patterns = copy.deepcopy(self.studio.flat_patterns)
        outlines = [M.cut_outline(pat, pat['tab']) for pat in patterns]
        controls = self._controls(self.studio)
        sections = self._sections(self.studio)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'edited.json'
            with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)), \
                    patch.object(M.messagebox, 'showinfo'):
                self.app.app1.export_json()
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(self.app.app1.calculated_data, original)
            self.assertIn('studio', saved)
            self.assertEqual(len(saved['sections']), 8)
            self.assertEqual(next(s for s in saved['sections'] if s['name'] == 'Belly')['bend'], 16)
            window = tk.Toplevel(self.root)
            window.withdraw()
            try:
                fresh = M.CombinedApp(window)
                fresh.app1.var_auto.set(False)
                with patch.object(M.filedialog, 'askopenfilename', return_value=str(path)):
                    fresh.app1.load_project_file()
                self.assertEqual(self._controls(fresh.app2), controls)
                self.assertEqual(self._sections(fresh.app2), sections)
                self.assertEqual(fresh.app2.flat_patterns, patterns)
                self.assertEqual([M.cut_outline(pat, pat['tab']) for pat in fresh.app2.flat_patterns], outlines)
                self.assertIs(fresh.app1.calculated_data, fresh.app2.project_data)
            finally:
                window.destroy()

    def test_failed_json_save_preserves_previous_file_and_removes_temporary_file(self):
        self.app.app1.calculate_exhaust(silent=True)
        original = b'{"previous_project": true}\n'
        for operation in ('fsync', 'replace'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'project.json'
                path.write_bytes(original)
                with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)), \
                        patch.object(M.messagebox, 'showinfo'), patch.object(M.messagebox, 'showerror'), \
                        patch.object(os, operation, side_effect=OSError('Errore disco simulato')):
                    self.app.app1.export_json()
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_invalid_saved_studio_is_atomic_for_both_views(self):
        self._edit_fabrication()
        for key, value in (('thickness', 'nan'), ('sheet_w', 0), ('bevel_start_w', 1000),
                           ('stagger', 'false'), ('bevel_end_w', float('inf'))):
            with self.subTest(key=key):
                bad = copy.deepcopy(self.data)
                bad['studio'] = dict(self._controls(self.studio), **{key: value})
                previous = self.studio.project_data
                calculated = self.app.app1.calculated_data
                patterns = self.studio.flat_patterns
                controls = self._controls(self.studio)
                sections = self._sections(self.studio)
                params = {key: var.get() for key, var in self.app.app1.vars.items()}
                with self.assertRaises(M.InputError):
                    self.studio.load_project_from_data(bad)
                self.assertIs(self.studio.project_data, previous)
                self.assertIs(self.app.app1.calculated_data, calculated)
                self.assertIs(self.studio.flat_patterns, patterns)
                self.assertEqual(self._controls(self.studio), controls)
                self.assertEqual(self._sections(self.studio), sections)
                self.assertEqual({key: var.get() for key, var in self.app.app1.vars.items()}, params)

    def test_draft_bevel_refuses_json_before_save_dialog_or_file_creation(self):
        self.app.app1.calculate_exhaust(silent=True)
        self.studio.var_bevel_start.set(True)
        self.studio.on_bevel_change()
        self.studio.var_bevel_start_w.set('10')
        self.assertTrue(self.studio._bevel_pending)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'draft.json'
            with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)) as dialog, \
                    patch.object(M.messagebox, 'showinfo'), patch.object(M.messagebox, 'showerror'):
                self.app.app1.export_json()
            self.assertFalse(path.exists())
            self.assertEqual(dialog.call_count, 0)

    def test_loading_without_studio_resets_all_fabrication_controls(self):
        self._edit_fabrication()
        self.studio.load_project_from_data(copy.deepcopy(self.data))
        self.assertEqual(self._controls(self.studio), dict(bevel_start=False, bevel_end=False,
                         bevel_start_w='20', bevel_end_w='20', thickness='1', weld='0.5', tab='0',
                         sheet_w='1000', sheet_h='2000', stagger=False))
        self.assertFalse(self.studio._bevel_pending)

    def test_saved_bevel_section_inputs_preserve_nonzero_bends_without_silent_straightening(self):
        data = copy.deepcopy(self.data)
        data['studio'] = dict(bevel_start=True, bevel_end=True, bevel_start_w=12, bevel_end_w=14,
                              section_inputs={'Belly Start Bevel': dict(target_len=6, bend=4),
                                              'Belly End Bevel': dict(target_len=7, bend=-4)})
        self.studio.load_project_from_data(data)
        inputs = self._sections(self.studio)
        self.assertEqual(inputs['Belly Start Bevel'], (6, 4))
        self.assertEqual(inputs['Belly End Bevel'], (7, -4))
        # These bends tilt adjoining conical joints: keep the edit visible, never export it as straight.
        self.assertFalse(self.studio.flat_patterns)
        self.assertEqual(self.studio.project_data['studio']['section_inputs'], data['studio']['section_inputs'])

    def test_restored_bevel_targets_are_used_at_the_piece_limit(self):
        data = calculate(**dict(TPR77, target_rpm=2000))
        counts = {'Header': 300, 'Header Trans': 60, 'Diffuser A': 130, 'Diffuser B': 150,
                  'Diffuser C': 150, 'Baffle': 150, 'Stinger': 57}
        for section in data['sections']:
            section['target_len'] = section['len'] / counts[section['name']] if section['name'] in counts else 10000
        data['studio'] = dict(bevel_start=True, bevel_start_w=68,
                              section_inputs={'Belly Start Bevel': dict(target_len=10000, bend=0)})
        self.studio.load_project_from_data(data)
        self.assertEqual(len(self.studio.flat_patterns), 999)
        self.assertEqual(self._sections(self.studio)['Belly Start Bevel'], (10000, 0))
        self.assertIs(self.app.app1.calculated_data, self.studio.project_data)
        self.assertEqual(len(self.studio.snapshot_project()['sections']), 8)
        invalid = copy.deepcopy(data)
        invalid['sections'][0]['target_len'] = invalid['sections'][0]['len'] / 350
        previous, patterns = self.studio.project_data, self.studio.flat_patterns
        with self.assertRaisesRegex(M.InputError, '1000'):
            self.studio.load_project_from_data(invalid)
        self.assertIs(self.studio.project_data, previous)
        self.assertIs(self.app.app1.calculated_data, previous)
        self.assertIs(self.studio.flat_patterns, patterns)

    def test_fabrication_precision_preserves_piece_boundary_on_roundtrip(self):
        values = dict(thickness=1.23456789, weld=.123456789, tab=3.987654321,
                      sheet_w=1234.56789, sheet_h=2345.67891, bevel_end_w=12.3456789)
        for key, value in values.items():
            getattr(self.studio, 'var_' + key).set(str(value))
        self.studio.var_bevel_start.set(True)
        self.studio.on_bevel_change()
        bevel = next(item for item in self.studio.control_vars if item['sec']['name'] == 'Belly Start Bevel')
        bevel['var_tlen'].set('7.9999999')
        patterns = copy.deepcopy(self.studio.flat_patterns)
        self.assertTrue(patterns)
        self.studio.load_project_from_data(self.studio.snapshot_project())
        self.assertEqual(self._sections(self.studio)['Belly Start Bevel'], (7.9999999, 0))
        self.assertEqual(sum(segment['sec_name'] == 'Belly Start Bevel'
                             for segment in self.studio._last_segments), 3)
        self.assertEqual(self.studio.flat_patterns, patterns)
        for key, value in values.items():
            self.assertEqual(float(getattr(self.studio, 'var_' + key).get()), value)

    def test_loaded_measurements_preserve_float_precision(self):
        data = copy.deepcopy(self.data)
        values = dict(stroke=39.23456789, ex_area=690.123456789, flange_d=28.123456789)
        data['parameters'].update(values)
        self.studio.load_project_from_data(data)
        for key, value in values.items():
            self.assertEqual(float(self.app.app1.vars[key].get()), value)

    def test_section_table_scrolls_to_the_complete_last_column(self):
        tree = self.app.app1.tree
        self.app.notebook.select(self.app.tab1)
        tree.master.master.select(tree.master)
        self.root.deiconify()
        self.root.update()
        scrollbars = [child for child in tree.master.winfo_children()
                      if isinstance(child, M.ttk.Scrollbar) and str(child.cget('orient')) == 'horizontal']
        self.assertEqual(len(scrollbars), 1)
        self.assertTrue(scrollbars[0].winfo_ismapped())
        self.root.tk.call(scrollbars[0].cget('command'), 'moveto', 1)
        self.root.update()
        self.assertEqual(len(tree.get_children()), 9)
        x, _, width, _ = tree.bbox(tree.get_children()[0], 'a')
        self.assertLessEqual(x + width, tree.winfo_width())

    def test_invalid_bevel_input_maps_are_atomic(self):
        for inputs in ({'Belly Start Bevel': dict(target_len=6, bend='nan')},
                       {'Belly End Bevel': dict(target_len=1, bend=0)},
                       {'Belly': dict(target_len=20, bend=0)},
                       {'Belly Start Bevel': dict(target_len=6)}):
            with self.subTest(inputs=inputs):
                data = copy.deepcopy(self.data)
                data['studio'] = dict(section_inputs=inputs)
                previous, patterns = self.studio.project_data, self.studio.flat_patterns
                with self.assertRaises(M.InputError):
                    self.studio.load_project_from_data(data)
                self.assertIs(self.studio.project_data, previous)
                self.assertIs(self.studio.flat_patterns, patterns)

    def test_invalid_studio_refuses_json_and_reset_clears_every_control(self):
        self.app.app1.calculate_exhaust(silent=True)
        self._edit_fabrication()
        self.studio.var_thickness.set('nan')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'invalid.json'
            with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)) as dialog, \
                    patch.object(M.messagebox, 'showerror'):
                self.app.app1.export_json()
            self.assertFalse(path.exists())
            self.assertEqual(dialog.call_count, 0)
        self.app.app1.reset_defaults()
        self.assertEqual(self._controls(self.studio), dict(bevel_start=False, bevel_end=False,
                         bevel_start_w='20', bevel_end_w='20', thickness='1', weld='0.5', tab='0',
                         sheet_w='1000', sheet_h='2000', stagger=False))
        self.assertTrue(self.studio.flat_patterns)

    def test_missing_project_measurements_do_not_become_example_defaults(self):
        for key in ('cc', 'flange_d', 'int_duct', 'stroke', 'ex_area'):
            with self.subTest(key=key):
                data = copy.deepcopy(self.data)
                del data['parameters'][key]
                previous, patterns = self.studio.project_data, self.studio.flat_patterns
                with self.assertRaises(M.InputError):
                    self.studio.load_project_from_data(data)
                self.assertIs(self.studio.project_data, previous)
                self.assertIs(self.studio.flat_patterns, patterns)

    def test_never_issued_version_is_rejected_without_changing_either_view(self):
        legacy = copy.deepcopy(self.data)
        legacy['version'] = 7
        legacy['parameters']['belly_d'] = 999
        legacy['parameters']['calib'] = 30
        previous = self.studio.project_data
        calculated = self.app.app1.calculated_data
        patterns = self.studio.flat_patterns
        with self.assertRaisesRegex(M.InputError, 'non supportata'):
            self.studio.load_project_from_data(legacy)
        self.assertIs(self.studio.project_data, previous)
        self.assertIs(self.app.app1.calculated_data, calculated)
        self.assertIs(self.studio.flat_patterns, patterns)

    def test_nonfinite_bend_invalidates_all_exportable_patterns_and_recovers(self):
        item = self.studio.control_vars[0]
        item['var_bend'].set('inf')
        self.assertEqual(self.studio.flat_patterns, [])
        self.assertIsNone(self.studio._selected_pattern())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'stale.pdf'
            with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)), \
                    patch.object(M.messagebox, 'showinfo'):
                self.studio.export_pdf_1to1()
            self.assertFalse(path.exists())
        item['var_bend'].set('0')
        self.assertTrue(self.studio.flat_patterns)

    def test_invalid_weld_is_not_substituted_with_exportable_defaults(self):
        self.studio.var_weld.set('nan')
        self.assertFalse(self.studio.flat_patterns)
        self.studio.var_weld.set('0.5')
        self.assertTrue(self.studio.flat_patterns)

    def test_corrected_section_recovers_after_failed_bevel_commit(self):
        self.studio.var_bevel_start.set(True)
        self.studio.on_bevel_change()
        item = self.studio.control_vars[0]
        for key, invalid, valid in (('var_tlen', '', '30'), ('var_bend', 'nan', '0')):
            with self.subTest(key=key):
                item[key].set(invalid)
                self.studio.on_bevel_change()
                self.assertTrue(self.studio._bevel_error)
                self.assertFalse(self.studio._bevel_pending)
                self.assertFalse(self.studio.flat_patterns)
                item[key].set(valid)
                self.assertIsNone(self.studio._bevel_error)
                self.assertTrue(self.studio.flat_patterns)
                self.assertTrue(self.studio.canvas_2d.find_all())
                self.assertTrue(all(str(button['state']) == 'normal'
                                    for button in self.studio.pattern_export_buttons))
                self.assertEqual(len(self.studio.snapshot_project()['sections']), 8)

    def test_failed_engine_calculation_invalidates_studio_but_keeps_manual_bend(self):
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        self.studio.var_bevel_start.set(True)
        self.studio.var_bevel_end.set(True)
        self.studio.on_bevel_change()
        belly = next(item for item in self.studio.control_vars if item['sec']['name'] == 'Belly')
        belly['var_bend'].set('20')
        self.app.app1.vars['ex_area'].set('nan')
        self.app.app1.calculate_exhaust(silent=True)
        self.assertFalse(self.studio.flat_patterns)
        self.assertFalse(self.studio.canvas_2d.find_all())
        self.app.app1.vars['ex_area'].set('690')
        self.app.app1.calculate_exhaust(silent=True)
        self.assertTrue(self.studio.flat_patterns)
        belly = next(item for item in self.studio.control_vars if item['sec']['name'] == 'Belly')
        self.assertEqual(belly['var_bend'].get(), '20')

    def test_oblique_cones_with_noncoincident_edges_are_not_exportable(self):
        self.studio.var_weld.set('0')
        self.studio.sections_raw = [dict(name='Header', d1=30, d2=90, len=80, target_len=40, bend=20)]
        self.studio.user_inputs.clear()
        self.studio.control_vars = []
        self.studio.rebuild_sections_list()
        self.studio.draw_2d_preview()
        self.assertFalse(self.studio.flat_patterns)
        self.assertIsNone(self.studio._selected_pattern())

    def test_invalid_project_is_rejected_before_either_view_changes(self):
        for mutation in ('parameters', 'empty', 'negative', 'gap', 'version', 'segmentation'):
            with self.subTest(mutation=mutation):
                bad = copy.deepcopy(self.data)
                if mutation == 'parameters':
                    bad['parameters']['ex_area'] = 'nan'
                elif mutation == 'empty':
                    bad['sections'] = []
                elif mutation == 'negative':
                    bad['sections'][0]['len'] = -1
                elif mutation == 'gap':
                    bad['sections'][1]['d1'] += 1
                elif mutation == 'version':
                    bad['version'] = 100
                else:
                    bad['parameters']['target_rpm'] = 2000
                    for section in bad['sections']:
                        section['target_len'] = 2
                previous = self.studio.project_data
                patterns = self.studio.flat_patterns
                parameters = {key: var.get() for key, var in self.app.app1.vars.items()}
                with self.assertRaises(M.InputError):
                    self.studio.load_project_from_data(bad)
                self.assertIs(self.studio.project_data, previous)
                self.assertIs(self.studio.flat_patterns, patterns)
                self.assertEqual({key: var.get() for key, var in self.app.app1.vars.items()}, parameters)

    def test_loaded_fractional_targets_keep_valid_piece_count(self):
        data = copy.deepcopy(self.data)
        data['parameters']['target_rpm'] = 2000
        for section in data['sections']:
            section['target_len'] = 4.6
        self.studio.load_project_from_data(data)
        self.assertTrue(all(float(item['var_tlen'].get()) == 4.6 for item in self.studio.control_vars))
        expected = M.compute_exhaust(data['parameters'])
        count = sum(max(1, round(section['len'] / 4.6)) for section in expected['sections'])
        self.assertLessEqual(count, 1000)
        self.assertEqual(len(self.studio.flat_patterns), count)
        self.assertIs(self.app.app1.calculated_data, self.studio.project_data)

    def test_loaded_fractional_bend_is_not_silently_straightened(self):
        data = copy.deepcopy(self.data)
        next(section for section in data['sections'] if section['name'] == 'Belly')['bend'] = .04
        self.studio.load_project_from_data(data)
        belly = next(item for item in self.studio.control_vars if item['sec']['name'] == 'Belly')
        self.assertEqual(float(belly['var_bend'].get()), .04)
        self.assertFalse(self.studio.flat_patterns)

    def test_belly_bevels_cannot_extend_a_short_belly(self):
        self.studio.sections_raw = [dict(name='Belly', d1=80, d2=80, len=30, target_len=30, bend=0)]
        self.studio.var_bevel_start.set(True)
        self.studio.var_bevel_end.set(True)
        self.studio.on_bevel_change()
        self.assertFalse(self.studio.flat_patterns)
        self.studio.var_bevel_start_w.set('5')
        self.studio.var_bevel_end_w.set('10')
        self.studio.on_bevel_change()
        self.assertAlmostEqual(sum(s['len'] for s in self.studio.active_sections), 30)
        self.assertTrue(self.studio.flat_patterns)

    def test_engine_belly_correction_recovers_committed_bevels(self):
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        self.studio.var_bevel_start_w.set('30')
        self.studio.var_bevel_end_w.set('30')
        self.studio.var_bevel_start.set(True)
        self.studio.var_bevel_end.set(True)
        self.studio.on_bevel_change()
        self.assertTrue(self.studio.flat_patterns)
        self.app.app1.vars['target_rpm'].set('20000')
        self.app.app1.calculate_exhaust(silent=True)
        self.assertIsNotNone(self.app.app1.calculated_data)
        self.assertFalse(self.studio.flat_patterns)
        self.app.app1.vars['target_rpm'].set('12500')
        self.app.app1.calculate_exhaust(silent=True)
        self.assertIsNotNone(self.app.app1.calculated_data)
        self.assertTrue(self.studio.flat_patterns)
        belly = next(s for s in self.studio.active_sections if s['name'] == 'Belly')
        self.assertAlmostEqual(belly['len'], 57.818, delta=.01)

    def test_engine_recalculation_does_not_confirm_draft_bevel_width(self):
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        self.studio.var_bevel_start.set(True)
        self.studio.on_bevel_change()
        self.studio.var_bevel_start_w.set('10')
        self.app.app1.vars['target_rpm'].set('12000')
        self.app.app1.calculate_exhaust(silent=True)
        self.assertIsNotNone(self.app.app1.calculated_data)
        self.assertFalse(self.studio.flat_patterns)
        self.studio.on_bevel_change()
        self.assertTrue(self.studio.flat_patterns)

    def test_preview_dimensions_use_belly_midpoint_not_piece_start(self):
        self.app.notebook.select(self.app.tab2)
        self.studio.notebook.select(self.studio.tab_bend)
        self.root.deiconify()
        self.root.update()
        before_belly = 0.0
        for section in self.studio.sections_raw:
            if section['name'] == 'Belly':
                expected_x = before_belly + section['len'] / 2
                break
            before_belly += section['len']
        belly = next(item for item in self.studio.control_vars if item['sec']['name'] == 'Belly')
        for target_length in ('80', '60'):
            belly['var_tlen'].set(target_length)
            texts = [self.studio.canvas_2d.itemcget(item, 'text')
                     for item in self.studio.canvas_2d.find_all()
                     if self.studio.canvas_2d.type(item) == 'text']
            x = float(next(text for text in texts if text.startswith('X:')).split()[1])
            self.assertAlmostEqual(x, expected_x, delta=.1)

    def test_selection_stays_on_same_section_after_earlier_section_resegmentation(self):
        index = next(i for i, pat in enumerate(self.studio.flat_patterns) if pat['section'] == 'Pancia')
        name = self.studio.flat_patterns[index]['name']
        self.studio.lst_pieces.selection_clear(0, tk.END)
        self.studio.lst_pieces.selection_set(index)
        self.studio.control_vars[0]['var_tlen'].set('15')
        self.assertEqual(self.studio._selected_pattern()['name'], name)

    def test_uncommitted_bevel_width_cannot_export_old_geometry(self):
        self.studio.var_bevel_start.set(True)
        self.studio.on_bevel_change()
        self.assertTrue(self.studio.flat_patterns)
        self.studio.var_bevel_start_w.set('999')
        self.assertFalse(self.studio.flat_patterns)
        self.studio.control_vars[0]['var_tlen'].set('35')
        self.assertFalse(self.studio.flat_patterns)
        self.studio.var_bevel_start_w.set('10')
        self.studio.on_bevel_change()
        self.assertTrue(self.studio.flat_patterns)

    def test_typing_bevel_width_does_not_destroy_the_editor(self):
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)
        entry = next(widget for widget in children(self.studio.panel_controls)
                     if isinstance(widget, M.ttk.Entry) and
                     str(widget.cget('textvariable')) == str(self.studio.var_bevel_start_w))
        self.app.notebook.select(self.app.tab2)
        self.studio.notebook.select(self.studio.tab_bend)
        self.root.deiconify()
        self.root.update()
        entry.focus_force()
        self.root.update()
        self.studio.var_bevel_start_w.set('15')
        entry.event_generate('<KeyRelease>', keysym='5')
        self.root.update()
        self.assertTrue(entry.winfo_exists())
        self.assertEqual(entry.get(), '15')

    def test_cylinder_blank_uses_middle_of_sheet_not_inner_surface(self):
        self.studio.var_weld.set('0')
        segment = dict(sec_name='Belly', r1=40, r2=40, seg_len=100, miter_start=0, miter_end=0)
        self.studio._generate_flat_patterns_from_segments([segment])
        poly = M.pattern_outline(self.studio.flat_patterns[0])
        self.assertAlmostEqual(max(x for x, _ in poly) - min(x for x, _ in poly), math.pi * 81, places=7)

    def test_cone_blank_offsets_sheet_thickness_normal_to_wall(self):
        self.studio.var_weld.set('0')
        segment = dict(sec_name='Baffle', r1=45, r2=15, seg_len=80, miter_start=0, miter_end=0)
        self.studio._generate_flat_patterns_from_segments([segment])
        pat = self.studio.flat_patterns[0]
        poly = M.pattern_outline(pat)
        half = len(poly) // 2
        outer_radius = math.hypot(*poly[0])
        inner_radius = math.hypot(*poly[half])
        phi = math.radians(pat['angle_deg'])
        self.assertAlmostEqual(outer_radius * phi, math.pi * (90 + math.sqrt(1 + .375 ** 2)), places=7)
        self.assertAlmostEqual(inner_radius * phi, math.pi * (30 + math.sqrt(1 + .375 ** 2)), places=7)

    def test_cylinder_end_cuts_follow_shared_joint_planes(self):
        self.studio.var_weld.set('0')
        self.studio.sections_raw = [
            dict(name='Header', d1=40, d2=40, len=120, target_len=60, bend=60),
            dict(name='Belly', d1=40, d2=40, len=80, target_len=80, bend=0)]
        self.studio.user_inputs.clear()
        self.studio.control_vars = []
        self.studio.rebuild_sections_list()
        self.studio.draw_2d_preview()
        self.assertEqual(len(self.studio.flat_patterns), 3)
        for pat, cuts in zip(self.studio.flat_patterns, ((0, 15), (15, 7.5), (7.5, 0))):
            poly = M.pattern_outline(pat)
            half = len(poly) // 2
            for edge, angle in zip((poly[:half], poly[half:]), cuts):
                spread = max(y for _, y in edge) - min(y for _, y in edge)
                self.assertAlmostEqual(spread, 41 * math.tan(math.radians(angle)), places=7)


    def test_profile_quotes_every_section_without_gaps_in_the_chain(self):
        params = dict(M.DEFAULTS)
        params.update(TPR77)
        params.update(tr_dur="130", ex_area="690")
        self.app.app1._apply_params(params)
        self.app.app1.calculate_exhaust(silent=True)
        for _ in range(2):
            c = self.app.app1.cv_profile
            texts = [c.itemcget(it, "text") for it in c.find_all() if c.type(it) == "text"]
            for sec in self.app.app1.calculated_data["sections"]:
                self.assertIn(M.SECTION_SHORT[sec["name"]], texts)
                self.assertIn(f"{sec['len']:.0f}", texts)
            self.root.deiconify()
            self.root.update()
            self.app.app1._draw_profile()

    def test_tuned_length_is_the_reflection_point_distinct_from_cone_midpoint(self):
        report = M.format_report(self.data).lower()
        self.assertIn('punto di riflessione', report)
        self.assertIn('centro controcono', report)
        self.assertNotEqual(self.data['derived']['l_tuned'], self.data['derived']['x_marks']['mid'])
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        caption = self.app.app1.kpi_caption['tuned'].cget('text')
        self.assertIn('riflessione controcono', caption)
        self.assertIn('centro controcono', caption)
        c = self.app.app1.cv_profile
        texts = [c.itemcget(it, 'text') for it in c.find_all() if c.type(it) == 'text']
        self.assertTrue(any('(riflessione)' in text for text in texts))
        self.assertTrue(any('centro controcono' in text for text in texts))

    def test_estimated_temperatures_are_shown_and_flagged_not_blank(self):
        self.app.app1._apply_params(dict(M.DEFAULTS, **TPR77))
        self.app.app1.calculate_exhaust(silent=True)
        derived = self.app.app1.calculated_data['derived']
        self.assertTrue(derived['egt_estimated'])
        self.assertIsNotNone(derived['egt'])
        for row in self.app.app1.tree.get_children()[:-1]:
            self.assertTrue(all(value not in ('', '—')
                                for value in self.app.app1.tree.item(row, 'values')[-3:]))
        c = self.app.app1.cv_profile
        texts = [c.itemcget(it, 'text') for it in c.find_all() if c.type(it) == 'text']
        self.assertTrue(any('non profilo misurato' in text for text in texts))
        self.assertTrue(any('°C' in text for text in texts))
        self.assertIn('stimata', M.format_report(self.app.app1.calculated_data).lower())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'estimated.csv'
            with patch.object(M.filedialog, 'asksaveasfilename', return_value=str(path)), \
                    patch.object(M.messagebox, 'showinfo'):
                self.app.app1.export_csv()
            with path.open(encoding='utf-8-sig', newline='') as file:
                rows = list(csv.reader(file, delimiter=';'))
            self.assertTrue(all(row[-3:] != ['', '', ''] for row in rows[1:-1]))

    def test_two_probe_profile_and_timing_are_explicitly_assumed(self):
        params = dict(M.DEFAULTS, **TPR77)
        params.update(egt_meas=700, egt_meas2=500, egt_meas2_pos=200)
        self.app.app1._apply_params(params)
        self.app.app1.calculate_exhaust(silent=True)
        self.assertIsNotNone(self.app.app1.calculated_data)
        c = self.app.app1.cv_profile
        texts = [c.itemcget(it, 'text') for it in c.find_all() if c.type(it) == 'text']
        self.assertTrue(any('interpolate/ipotizzate' in text for text in texts))
        c = self.app.app1.cv_timing
        texts = [c.itemcget(it, 'text') for it in c.find_all() if c.type(it) == 'text']
        self.assertTrue(any('Diagramma di fase' in text for text in texts))
        self.assertTrue(any('Pressione di ritorno (controcono)' in text for text in texts))
        self.assertFalse(any('emissione ipotizzata' in text for text in texts))


if __name__ == '__main__':
    unittest.main(verbosity=2)

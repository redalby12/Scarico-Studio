import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import master as M


TPR77 = dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194, tr_dur=128,
             ex_area=690, flange_d=28, int_duct=40, target_rpm=12500)
AM6_50 = dict(cc=49.7, stroke=39.2, rod_len=85, ex_dur=192, tr_dur=130,
              ex_area=510, flange_d=25, int_duct=35, target_rpm=12000)


def calculate(**values):
    params = dict(M.DEFAULTS)
    params.update({key: str(value) for key, value in values.items()})
    return M.compute_exhaust(params)


class GeometryTests(unittest.TestCase):
    def test_belly_is_capped_by_the_bore_ceiling(self):
        # v9: la pancia non puo' superare 1.95 x alesaggio, anche se la portata luce chiederebbe di piu'.
        d = calculate(**TPR77)['derived']
        self.assertAlmostEqual(d['belly_room'], 1.95 * d['bore'], places=6)
        self.assertGreater(d['belly_flow'], d['belly_room'])
        self.assertAlmostEqual(d['belly_d'], min(d['belly_flow'], d['belly_room']), places=6)
        self.assertAlmostEqual(d['belly_d'], 97.5196, places=3)

    def test_tuned_length_is_the_baffle_reflection_point(self):
        d = calculate(**TPR77)['derived']
        marks = d['x_marks']
        self.assertAlmostEqual(d['l_tuned'], marks['refl'], places=6)
        self.assertAlmostEqual(d['l_tuned'], marks['tuned'], places=6)
        self.assertAlmostEqual(d['l_build'], d['l_tuned'] - d['leg_piston'], places=6)
        # il centro fisico del controcono e' un riferimento distinto, a monte della riflessione
        self.assertLess(marks['mid'], d['l_tuned'])
        self.assertAlmostEqual(d['l_tuned'], 646.448, places=3)
        self.assertAlmostEqual(d['leg_piston'], d['port_height'] + 40, places=6)

    def test_sections_join_without_gaps_and_sum_to_total_length(self):
        data = calculate(**TPR77)
        sections = data['sections']
        self.assertEqual([s['name'] for s in sections], list(M.DEFAULT_TARGET_LEN))
        for a, b in zip(sections, sections[1:]):
            self.assertAlmostEqual(a['d2'], b['d1'], places=7)
        for section in sections:
            self.assertGreater(section['len'], 0)
            self.assertTrue(math.isfinite(section['len']))
        self.assertAlmostEqual(sum(s['len'] for s in sections), data['derived']['total_len'], places=6)

    def test_port_area_drives_the_flow_belly_and_the_flange_ratio_diagnosis(self):
        # l'area luce non e' un diametro nascosto: in v9 alimenta la pancia di portata e il rapporto di strozzo
        big = calculate(**TPR77)
        small = calculate(**dict(TPR77, ex_area=510))
        self.assertAlmostEqual(big['derived']['d_port_eq'], 29.6401, places=3)
        self.assertNotAlmostEqual(big['derived']['belly_d'], small['derived']['belly_d'], places=3)
        # flangia piu' stretta della luce (690) -> avviso di strozzo; entro il range ideale (510) -> ok
        self.assertAlmostEqual(big['derived']['flange_to_port_area'], 0.892, places=2)
        self.assertAlmostEqual(small['derived']['flange_to_port_area'], 1.207, places=2)
        self.assertTrue(any(level == 'warn' and 'flangia' in text.lower() for level, text in big['warnings']))
        self.assertTrue(any(level == 'ok' and 'flangia/luce' in text.lower() for level, text in small['warnings']))

    def test_egt_is_estimated_and_flagged_and_power_is_not_invented(self):
        data = calculate(**TPR77)
        d = data['derived']
        self.assertTrue(d['egt_estimated'])
        self.assertAlmostEqual(d['egt'], 670.395, places=2)
        self.assertAlmostEqual(d['egt_port'], 686.965, places=2)
        self.assertLess(d['egt_stinger'], d['egt'])
        self.assertTrue(all(s['temp_in_c'] is not None for s in data['sections']))
        self.assertIsNotNone(d['pipe_dp'])
        self.assertNotIn('power_hp', data['results'])
        self.assertIsNone(json.loads(json.dumps(data, allow_nan=False))['results'].get('power_hp'))
        self.assertIn('non validato', M.format_report(data).lower())

    def test_single_probe_overrides_the_estimate_and_cools_the_pipe(self):
        base = calculate(**TPR77)['derived']
        d = calculate(**TPR77, egt_meas=600)['derived']
        self.assertFalse(d['egt_estimated'])
        self.assertAlmostEqual(d['egt'], 600.0, places=6)
        # gas piu' freddo del previsto -> velocita' acustica minore -> lunghezza accordata piu' corta
        self.assertLess(d['l_tuned'], base['l_tuned'])

    def test_second_probe_calibrates_the_heat_multiplier_to_match_the_measurement(self):
        data = calculate(**TPR77, egt_meas=700, egt_meas2=450, egt_meas2_pos=250)
        d = data['derived']
        self.assertTrue(d['heat_calibrated'])
        self.assertGreater(d['heat_mult'], 1.0)
        probe_x = d['leg_piston'] + 250
        closest = min(data['profile'], key=lambda p: abs(p[0] - probe_x))
        self.assertAlmostEqual(closest[2], 450.0, delta=3.0)

    def test_band_is_a_synchronism_range_not_a_power_curve(self):
        data = calculate(**TPR77)
        band = data['derived']['band']
        self.assertLess(band['rpm_lo'], band['rpm_peak'])
        self.assertLess(band['rpm_peak'], band['rpm_hi'])
        rows = band['rows']
        self.assertTrue(all(rows[i]['rpm'] <= rows[i + 1]['rpm'] for i in range(len(rows) - 1)))
        self.assertTrue(all(0.0 <= r['index'] <= 1.0 for r in rows))
        self.assertIn('banda', M.format_report(data).lower())

    def test_larger_engine_gives_a_monotonically_larger_pipe(self):
        previous = None
        for cc in (50, 77, 125, 250, 500):
            with self.subTest(cc=cc):
                q = (cc / 77) ** (1 / 3)
                data = calculate(cc=cc, stroke=39.2 * q, rod_len=85 * q, ex_dur=194, tr_dur=128,
                                 ex_area=690 * q * q, flange_d=28 * q, int_duct=40 * q,
                                 target_rpm=round(12500 / q))
                d = data['derived']
                current = (d['belly_d'], d['l_tuned'], d['volume_l'])
                if previous is not None:
                    self.assertGreater(current[0], previous[0])
                    self.assertGreater(current[1], previous[1])
                    self.assertGreater(current[2], previous[2])
                previous = current


class AnalyticalTests(unittest.TestCase):
    def test_piston_datum_and_rotation_symmetry(self):
        for stroke, rod in ((39.2, 85), (50, 105), (60, 120)):
            with self.subTest(stroke=stroke):
                self.assertAlmostEqual(M.piston_x(0, stroke, rod), 0, places=10)
                self.assertAlmostEqual(M.piston_x(180, stroke, rod), stroke, places=10)
                for angle in (30, 60, 90, 120):
                    self.assertAlmostEqual(M.piston_x(angle, stroke, rod),
                                           M.piston_x(360 - angle, stroke, rod), places=10)

    def test_frustum_volume_matches_exact_area_integration(self):
        for d1, d2, length in ((28, 50, 190), (100, 23, 189), (68, 68, 200)):
            with self.subTest(diameters=(d1, d2)):
                areas = [math.pi * diameter ** 2 / 4 for diameter in (d1, (d1 + d2) / 2, d2)]
                self.assertAlmostEqual(M.frustum_volume(d1, d2, length),
                                       length * (areas[0] + 4 * areas[1] + areas[2]) / 6, places=7)

    def test_numeric_module_runs_without_loading_tkinter(self):
        result = subprocess.run([sys.executable, '-B', '-c',
                                 'import sys; import exhaust_model as m; '
                                 'm.compute_exhaust(m.DEFAULTS); '
                                 'assert "tkinter" not in sys.modules'],
                                cwd=Path(M.__file__).parent, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


class CommandLineTests(unittest.TestCase):
    def run_calculation(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'input.json'
            file.write_text(json.dumps(payload), encoding='utf-8')
            env = dict(os.environ, PYTHONUTF8='0', PYTHONIOENCODING='cp1252')
            result = subprocess.run([sys.executable, str(Path(M.__file__)), '--calc', str(file), '--json'],
                                    capture_output=True, env=env, timeout=30)
            try:
                result.stdout = result.stdout.decode('utf-8')
                result.stderr = result.stderr.decode('utf-8')
            except UnicodeDecodeError as error:
                self.fail(f'CLI output must be UTF-8 even with Windows encoding: {error}')
            return result

    def test_json_file_drives_headless_calculation(self):
        result = self.run_calculation(TPR77)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['parameters']['ex_area'], 690)
        self.assertEqual(data['parameters']['cc'], 77)
        self.assertEqual(data['version'], M.DATA_VERSION)

    def test_never_issued_version_is_rejected(self):
        result = self.run_calculation(dict(version=7, parameters=TPR77))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('non supportata', result.stderr.lower())
        self.assertEqual(result.stdout, '')

    def test_missing_flange_diameter_does_not_become_an_example_measurement(self):
        payload = dict(TPR77)
        del payload['flange_d']
        result = self.run_calculation(payload)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('flangia', result.stderr.lower())
        self.assertEqual(result.stdout, '')

    def test_legacy_project_without_version_computes_with_the_port_top_datum(self):
        # le versioni 1-5 usavano gia' il riferimento bordo-alto-luce: nessuna rimisurazione forzata
        result = self.run_calculation(dict(parameters=TPR77))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertAlmostEqual(data['derived']['leg_piston'],
                               data['derived']['port_height'] + 40, places=4)

    def test_version8_project_converts_the_full_piston_to_flange_distance(self):
        result = self.run_calculation(dict(version=8, parameters=TPR77))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        # int_duct salvato (40, pistone->flangia) viene ridotto dell'altezza luce; la distanza fisica resta ~40
        # (la migrazione arrotonda il condotto a 3 decimali, da cui il residuo sub-micrometrico)
        self.assertAlmostEqual(data['derived']['leg_piston'], 40.0, delta=0.01)
        self.assertLess(data['parameters']['int_duct'], 40.0)

    def test_invalid_input_returns_utf8_error_even_with_windows_encoding(self):
        result = self.run_calculation(dict(TPR77, ex_area='nan'))
        self.assertEqual(result.returncode, 2)
        self.assertIn('finito', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_nonobject_json_returns_readable_error(self):
        result = self.run_calculation([1, 2, 3])
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_invalid_utf8_returns_readable_error(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'invalid.json'
            file.write_bytes(b'{"cc":"\xff"}')
            result = subprocess.run([sys.executable, str(Path(M.__file__)), '--calc', str(file)],
                                    capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_removed_geometry_override_is_rejected_not_silently_ignored(self):
        result = self.run_calculation(dict(TPR77, belly_d=90))
        self.assertEqual(result.returncode, 2)
        self.assertIn('belly_d', result.stderr)
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main(verbosity=2)

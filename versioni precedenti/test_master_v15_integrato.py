import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import diagramma_fasature as F
import master_v13_chiarezza_quote as engine
import master_v15_integrato as integrated
from master_v14_integrato import engine_project_from

TPR77 = dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194, tr_dur=128,
             ex_area=690, flange_d=28, int_duct=40, target_rpm=12500)
SCRIPT = Path(__file__).with_name('master_v15_integrato.py')


def calculate(**values):
    params = dict(engine.DEFAULTS)
    params.update({key: str(value) for key, value in values.items()})
    return engine.compute_exhaust(params)


class EngineTests(unittest.TestCase):
    def test_v13_engine_drives_the_integrated_suite(self):
        data = calculate(**TPR77)
        d = data['derived']
        self.assertEqual(data['version'], 7)
        self.assertAlmostEqual(d['l_tuned'], 647.6902, places=3)
        self.assertAlmostEqual(d['header_len'], 85.9565, places=3)
        self.assertAlmostEqual(d['belly_d'], 81.5103, places=3)
        self.assertAlmostEqual(d['total_len'], 879.9318, places=3)
        self.assertAlmostEqual(d['x_eo'], 19.4675, places=3)
        self.assertAlmostEqual(d['port_width'], 34.9677, places=3)

    def test_racing_collector_is_short_and_progressive(self):
        data = calculate(**TPR77)
        d = data['derived']
        self.assertGreaterEqual(d['header_len'], 70.0)
        self.assertLessEqual(d['header_len'], 100.0)
        self.assertAlmostEqual(d['header_angle'], 2.8, places=6)
        stages = d['stage_angles']
        self.assertEqual(len(stages), 4)
        self.assertEqual(stages, sorted(stages))
        self.assertAlmostEqual(stages[0], d['header_angle'], places=6)
        self.assertGreater(stages[-1], stages[0])
        self.assertLess(stages[-1], 10.0)
        self.assertAlmostEqual(d['l_tuned'], 647.6902, places=3)
        texts = [text for _level, text in data['warnings']]
        self.assertTrue(any('Auto v15: collettore racing esterno' in text for text in texts))
        self.assertTrue(any('Auto v15: angolo collettore' in text for text in texts))
        self.assertFalse(any('fuori dal campo usuale 0.8-2.3' in text for text in texts))

    def test_racing_850_area_uses_the_same_rule(self):
        data = calculate(**dict(TPR77, ex_area=850))
        d = data['derived']
        self.assertAlmostEqual(d['header_len'], 95.4035, places=3)
        self.assertAlmostEqual(d['header_angle'], 2.8, places=6)
        self.assertAlmostEqual(d['l_tuned'], 647.2218, places=3)
        self.assertAlmostEqual(d['belly_d'], 90.4685, places=3)
        self.assertAlmostEqual(d['stage_angles'][0], 2.8, places=6)
        self.assertAlmostEqual(d['stage_angles'][-1], 7.8289, places=3)

    def test_auto_values_stay_automatic_in_saved_parameters(self):
        data = calculate(**TPR77)
        self.assertEqual(data['parameters']['hdr_len'], '')
        self.assertEqual(data['parameters']['hdr_angle'], '')
        self.assertEqual(data['parameters']['stinger_d'], '')
        self.assertEqual(data['parameters']['pipe_dp'], '')
        self.assertTrue(data['derived']['stinger_auto'])

    def test_strada_uses_a_regime_collector_and_a_larger_belly(self):
        data = calculate(**dict(TPR77, mode='Strada Sportiva'))
        d = data['derived']
        self.assertAlmostEqual(d['header_len'], 105.6475, places=3)
        self.assertAlmostEqual(d['header_angle'], 2.1, places=6)
        self.assertAlmostEqual(d['belly_d'], 75.5822, places=3)
        self.assertAlmostEqual(d['volume_l'], 1.5929, places=3)
        self.assertAlmostEqual(d['l_tuned'], 648.6945, places=3)
        texts = [text for _level, text in data['warnings']]
        self.assertTrue(any('Auto v15: collettore strada esterno' in text for text in texts))
        self.assertTrue(any('Auto v15: pancia Strada' in text for text in texts))

    def test_auto_stinger_is_independent_of_the_flange(self):
        diameters = []
        for flange in (24, 26, 28, 30, 32):
            data = calculate(**dict(TPR77, flange_d=flange))
            diameters.append(data['derived']['stinger_d'])
            self.assertAlmostEqual(data['derived']['pipe_dp'], 0.115, places=3)
        self.assertLess(max(diameters) - min(diameters), 0.1)

    def test_stinger_grows_from_strada_to_extreme(self):
        data = []
        for mode in ('Strada Sportiva', 'Pista / Racing', 'Pista Extreme / Drag'):
            derived = calculate(**dict(TPR77, mode=mode))['derived']
            data.append((derived['stinger_d'], derived['pipe_dp']))
        self.assertLess(data[0][0], data[1][0])
        self.assertLess(data[1][0], data[2][0])
        self.assertGreater(data[0][1], data[1][1])
        self.assertGreater(data[1][1], data[2][1])

    def test_manual_stinger_override_is_not_replaced(self):
        data = calculate(**dict(TPR77, stinger_d=22))
        self.assertAlmostEqual(data['derived']['stinger_d'], 22.0, places=6)
        self.assertAlmostEqual(data['parameters']['stinger_d'], 22.0, places=6)
        self.assertFalse(any('Auto v15: spillo' in text for _level, text in data['warnings']))

    def test_manual_collector_overrides_the_auto_correction(self):
        data = calculate(**dict(TPR77, hdr_len=150, hdr_angle=2.6))
        d = data['derived']
        self.assertAlmostEqual(d['header_len'], 90.2675, places=3)
        self.assertAlmostEqual(d['header_angle'], 2.6, places=6)
        self.assertAlmostEqual(d['l_tuned'], 647.9190, places=3)
        self.assertAlmostEqual(data['parameters']['hdr_len'], 150.0, places=6)
        self.assertAlmostEqual(data['parameters']['hdr_angle'], 2.6, places=6)
        self.assertFalse(any('Auto v15: collettore' in text for _level, text in data['warnings']))
        self.assertTrue(any('Auto v15: spillo' in text for _level, text in data['warnings']))

    def test_manual_geometry_is_still_available(self):
        data = calculate(**TPR77, belly_d=90)
        self.assertAlmostEqual(data['derived']['belly_d'], 90.0, places=6)

    def test_fasature_project_keeps_the_measured_area_with_v13_data(self):
        for area, duration in ((690, 194), (510, 192), (320, 180)):
            with self.subTest(area=area):
                data = calculate(**dict(TPR77, ex_area=area, ex_dur=duration))
                project = engine_project_from(data)
                self.assertIsNotNone(project)
                book = F.compute_project(project)
                self.assertEqual(len(book['luci']), 3)
                self.assertAlmostEqual(book['luci'][0]['area_mm2'], area, delta=0.2)
                self.assertAlmostEqual(book['luci'][0]['durata'], duration, places=6)
                self.assertAlmostEqual(book['luci'][1]['durata'], 128.0, places=6)


class CommandLineTests(unittest.TestCase):
    def run_calculation(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'input.json'
            file.write_text(json.dumps(payload), encoding='utf-8')
            env = dict(os.environ, PYTHONUTF8='0', PYTHONIOENCODING='cp1252')
            result = subprocess.run([sys.executable, str(SCRIPT), '--calc', str(file), '--json'],
                                    capture_output=True, env=env, timeout=60)
            try:
                result.stdout = result.stdout.decode('utf-8')
                result.stderr = result.stderr.decode('utf-8')
            except UnicodeDecodeError as error:
                self.fail(f'CLI output must be UTF-8 even with Windows encoding: {error}')
            return result

    def test_json_cli_uses_the_v13_engine(self):
        result = self.run_calculation(TPR77)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['version'], 7)
        self.assertAlmostEqual(data['parameters']['ex_area'], 690.0, places=6)
        self.assertAlmostEqual(data['derived']['l_tuned'], 647.6902, places=3)
        self.assertAlmostEqual(data['derived']['header_len'], 85.9565, places=3)
        self.assertAlmostEqual(data['derived']['belly_d'], 81.5103, places=3)

    def test_manual_belly_override_reaches_the_engine(self):
        result = self.run_calculation(dict(TPR77, belly_d=90))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertAlmostEqual(data['derived']['belly_d'], 90.0, places=6)

    def test_saved_project_round_trip_keeps_racing_auto(self):
        first = self.run_calculation(TPR77)
        self.assertEqual(first.returncode, 0, first.stderr)
        payload = json.loads(first.stdout)
        self.assertEqual(payload['parameters']['hdr_len'], '')
        self.assertEqual(payload['parameters']['hdr_angle'], '')
        self.assertEqual(payload['parameters']['stinger_d'], '')
        self.assertEqual(payload['parameters']['pipe_dp'], '')
        second = self.run_calculation(payload)
        self.assertEqual(second.returncode, 0, second.stderr)
        data = json.loads(second.stdout)
        self.assertAlmostEqual(data['derived']['header_len'], 85.9565, places=3)
        self.assertAlmostEqual(data['derived']['header_angle'], 2.8, places=6)
        self.assertAlmostEqual(data['derived']['stinger_d'], 19.2090, places=3)
        self.assertAlmostEqual(data['derived']['l_tuned'], 647.6902, places=3)

    def test_version_after_v13_is_rejected(self):
        result = self.run_calculation(dict(version=8, parameters=TPR77))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('non supportata', result.stderr.lower())
        self.assertEqual(result.stdout, '')

    def test_legacy_project_still_loads(self):
        result = self.run_calculation(dict(version=1, parameters=TPR77))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['version'], 7)
        self.assertAlmostEqual(data['derived']['l_tuned'], 647.6902, places=3)

    def test_invalid_number_returns_utf8_error_without_traceback(self):
        result = self.run_calculation(dict(TPR77, ex_area='nan'))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main(verbosity=2)

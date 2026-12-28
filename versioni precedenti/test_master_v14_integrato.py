import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import master_v14_integrato as I
import exhaust_model as M
import diagramma_fasature as F

TPR77 = dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194, tr_dur=128,
             ex_area=690, flange_d=28, int_duct=40, target_rpm=12500)


def sample_data(**overrides):
    params = dict(M.DEFAULTS)
    params.update({key: str(value) for key, value in dict(TPR77, **overrides).items()})
    return M.compute_exhaust(params)


class QuotaTests(unittest.TestCase):
    def test_quota_and_angles_are_inverse(self):
        for stroke, rod in ((39.2, 85.0), (50.0, 105.0), (60.0, 120.0)):
            for quota in (0.0, 1.0, stroke / 2.0, stroke - 1.0, stroke):
                with self.subTest(stroke=stroke, quota=quota):
                    angles = I.solve_angles_for_quota(quota, stroke, rod)
                    self.assertGreaterEqual(len(angles), 1)
                    for angle in angles:
                        self.assertAlmostEqual(M.piston_x(angle, stroke, rod), quota, places=8)

    def test_quota_symmetry_and_limits(self):
        angles = I.solve_angles_for_quota(12.0, 39.2, 85.0)
        self.assertEqual(len(angles), 2)
        self.assertAlmostEqual(angles[0] + angles[1], 360.0, places=8)
        self.assertEqual(I.solve_angles_for_quota(0.0, 39.2, 85.0), [0.0])
        self.assertEqual(I.solve_angles_for_quota(39.2, 39.2, 85.0), [180.0])
        with self.assertRaises(M.InputError):
            I.solve_angles_for_quota(-1.0, 39.2, 85.0)
        with self.assertRaises(M.InputError):
            I.solve_angles_for_quota(40.0, 39.2, 85.0)
        with self.assertRaises(M.InputError):
            I.solve_angles_for_quota(10.0, 39.2, 10.0)

    def test_port_depth_gives_the_design_timing(self):
        data = sample_data()
        depth = data['derived']['x_eo']
        opening, closing, duration = I.timing_for_depth(depth, 39.2, 85.0)
        self.assertAlmostEqual(duration, 194.0, places=6)
        self.assertAlmostEqual(opening, 83.0, places=6)
        self.assertAlmostEqual(closing, 277.0, places=6)
        self.assertAlmostEqual(39.2 - depth, data['derived']['port_height'], places=6)


class FasatureProjectTests(unittest.TestCase):
    def test_project_keeps_the_measured_exhaust_area(self):
        data = sample_data()
        project = I.engine_project_from(data)
        self.assertIsNotNone(project)
        self.assertAlmostEqual(project['cilindro']['alesaggio'], data['derived']['bore'], places=9)
        self.assertAlmostEqual(project['cilindro']['corsa'], 39.2, places=9)
        self.assertAlmostEqual(project['cilindro']['biella'], 85.0, places=9)
        book = F.compute_project(project)
        exhaust = book['luci'][0]
        self.assertAlmostEqual(exhaust['area_mm2'], 690.0, places=6)
        self.assertAlmostEqual(exhaust['durata'], 194.0, places=9)
        self.assertEqual(exhaust['tipo'], 'scarico')
        # la corda e' minore della larghezza sviluppata usata dal calcolo espansione
        self.assertLess(exhaust['larghezza'], data['derived']['port_width'])
        self.assertAlmostEqual(exhaust['larghezza'], 2.0 * data['derived']['bore'] / 2.0 *
                               math.sin((data['derived']['port_width'] / 2.0) /
                                        (data['derived']['bore'] / 2.0)), places=6)
        self.assertEqual(len(book['luci']), 3)
        self.assertFalse(book['avvisi'])

    def test_transfers_use_the_engine_timing(self):
        data = sample_data()
        book = F.compute_project(I.engine_project_from(data))
        for port in book['luci'][1:]:
            self.assertEqual(port['tipo'], 'travaso')
            self.assertAlmostEqual(port['durata'], 128.0, places=9)
            self.assertAlmostEqual(port['durata_centro'], 128.0, places=6)

    def test_missing_or_invalid_data_returns_none(self):
        self.assertIsNone(I.engine_project_from(None))
        self.assertIsNone(I.engine_project_from({}))
        broken = sample_data()
        broken['parameters']['ex_dur'] = '0'
        self.assertIsNone(I.engine_project_from(broken))

    def test_area_conversion_holds_for_other_engines(self):
        for area, duration in ((510, 192), (900, 200), (320, 180)):
            data = sample_data(ex_area=area, ex_dur=duration)
            project = I.engine_project_from(data)
            book = F.compute_project(project)
            with self.subTest(area=area, duration=duration):
                self.assertAlmostEqual(book['luci'][0]['area_mm2'], area, delta=0.5)
                self.assertAlmostEqual(book['luci'][0]['durata'], duration, places=6)


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(I.__file__)), *args],
            capture_output=True, text=True, encoding='utf-8', timeout=60,
            cwd=Path(I.__file__).parent,
        )

    def test_json_cli_matches_the_tested_engine(self):
        result = self.run_cli('--calc', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['version'], M.DATA_VERSION)
        reference = M.compute_exhaust(dict(M.DEFAULTS))
        self.assertAlmostEqual(data['derived']['l_tuned'], reference['derived']['l_tuned'], places=6)
        self.assertAlmostEqual(data['derived']['belly_d'], reference['derived']['belly_d'], places=6)
        self.assertAlmostEqual(data['derived']['stinger_d'], reference['derived']['stinger_d'], places=6)

    def test_old_geometry_override_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.json'
            path.write_text(json.dumps(dict(version=7, parameters=TPR77)), encoding='utf-8')
            result = self.run_cli('--calc', str(path), '--json')
        self.assertEqual(result.returncode, 2)
        self.assertIn('non supportata', result.stderr.lower())
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main(verbosity=2)

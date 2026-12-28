import glob
import json
import math
import os
import tempfile
import unittest
from unittest import mock

import diagramma_fasature as df

BORE, STROKE, ROD, DECK = 50.0, 39.2, 85.0, 0.8


def project():
    return df.example_project()


def computed():
    return df.compute_project(project())


def rectangle_exhaust(height=10.0):
    raw = project()
    raw['luci'] = [dict(raw['luci'][0])]
    raw['luci'][0].update(altezza=height, raggio_sup=0.0, raggio_inf=0.0,
                         tetto='piatto', sagitta=0.0)
    return raw


class KinematicsTests(unittest.TestCase):
    def test_piston_matches_numeric_core(self):
        import exhaust_model
        for theta in (0, 15, 30, 45, 60, 75, 90, 120, 150, 179):
            with self.subTest(theta=theta):
                self.assertAlmostEqual(df.piston_x(theta, STROKE, ROD),
                                       exhaust_model.piston_x(theta, STROKE, ROD), places=10)

    def test_known_port_heights(self):
        cases = {194: 19.4675, 200: 18.4171, 128: 30.0376, 132: 29.4794}
        for duration, height in cases.items():
            with self.subTest(duration=duration):
                self.assertAlmostEqual(df.crown_height_for_duration(duration, STROKE, ROD),
                                       height, delta=0.002)

    def test_open_angle_and_roundtrip(self):
        self.assertAlmostEqual(df.open_angle_for_duration(200), 80.0)
        self.assertAlmostEqual(df.duration_for_open_angle(80.0), 200.0)
        for duration in (100, 128, 150, 194, 200, 260):
            height = df.crown_height_for_duration(duration, STROKE, ROD)
            self.assertAlmostEqual(df.duration_for_crown_height(height, STROKE, ROD),
                                   duration, delta=1e-6)

    def test_duration_at_depth_limits(self):
        self.assertEqual(df.duration_at_depth(0.0, STROKE, ROD), 360.0)
        self.assertEqual(df.duration_at_depth(-1.0, STROKE, ROD), 360.0)
        self.assertEqual(df.duration_at_depth(STROKE, STROKE, ROD), 0.0)
        self.assertEqual(df.duration_at_depth(STROKE + 1.0, STROKE, ROD), 0.0)
        self.assertAlmostEqual(df.duration_at_depth(18.4171, STROKE, ROD), 200.0, delta=0.01)

    def test_height_outside_stroke_is_rejected(self):
        for height in (0.0, STROKE, -1.0, STROKE + 1.0):
            with self.subTest(height=height):
                with self.assertRaises(df.InputError):
                    df.duration_for_crown_height(height, STROKE, ROD)

    def test_unwrapped_strip_positions(self):
        self.assertAlmostEqual(df.x_of_angle(0, BORE), math.pi * BORE / 2)
        self.assertAlmostEqual(df.x_of_angle(180, BORE), math.pi * BORE)
        self.assertAlmostEqual(df.x_of_angle(90, BORE), math.pi * BORE / 2 + (BORE / 2) * math.pi / 2)
        self.assertAlmostEqual(df.x_of_angle(-90, BORE), math.pi * BORE / 2 - (BORE / 2) * math.pi / 2)

    def test_angle_normalization(self):
        self.assertAlmostEqual(df.normalized_angle(370), 10.0)
        self.assertAlmostEqual(df.normalized_angle(-370), -10.0)
        self.assertAlmostEqual(df.normalized_angle(-180), 180.0)

    def test_chord_to_angle(self):
        self.assertAlmostEqual(df.chord_to_angle(25.0, 25.0), math.radians(30.0))
        self.assertAlmostEqual(df.chord_to_angle(50.0, 25.0), math.pi / 2.0)
        with self.assertRaises(df.InputError):
            df.chord_to_angle(50.5, 25.0)
        with self.assertRaises(df.InputError):
            df.chord_to_angle(0.0, 25.0)


class TargetModelTests(unittest.TestCase):
    def test_defaults_are_target_values(self):
        book = computed()
        exhaust = book['luci'][0]
        self.assertAlmostEqual(exhaust['top_y'], 19.2171, delta=0.002)
        self.assertAlmostEqual(exhaust['bottom_y'], 19.2171 + 19.73, delta=0.002)
        self.assertAlmostEqual(exhaust['larghezza_arco'], 2 * 25 * math.radians(30), delta=1e-6)
        self.assertAlmostEqual(exhaust['largest_finestra_corda'], 25.0, delta=1e-9)
        self.assertLess(exhaust['durata_lati'], 200.0)
        self.assertGreater(exhaust['durata_lati'], 170.0)
        self.assertAlmostEqual(book['luci'][1]['top_y'], 30.2794, delta=0.002)
        self.assertLess(book['luci'][1]['durata_lati'], 132.0)
        self.assertFalse(book['avvisi'])

    def test_port_widths_as_percentage_of_bore(self):
        book = computed()
        exhaust = book['luci'][0]
        self.assertAlmostEqual(exhaust['percento_sup'], 50.0)
        self.assertAlmostEqual(exhaust['percento_inf'], 50.0)
        transfer = book['luci'][1]
        self.assertAlmostEqual(transfer['percento_sup'], 22.5)
        self.assertAlmostEqual(transfer['percento_inf'], 22.5)
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['percento_traversino'], 8.0)
        self.assertAlmostEqual(port['percento_finestra'],
                               100.0 * port['largest_finestra_corda'] / BORE)
        raw = project()
        raw['cilindro']['alesaggio'] = 100.0
        self.assertAlmostEqual(df.compute_project(raw)['luci'][0]['percento_sup'], 25.0)

    def test_targets_do_not_require_current_measurements(self):
        raw = project()
        for duct in raw['luci']:
            self.assertNotIn('bordo_alto', duct)
            self.assertNotIn('target', duct)
            self.assertNotIn('modifica', duct)
        text = df.__doc__
        self.assertIn('valori obiettivo', text)

    def test_comma_decimals_are_accepted(self):
        raw = project()
        raw['cilindro']['corsa'] = '39,2'
        raw['luci'][0]['durata'] = '200,0'
        book = df.compute_project(raw)
        self.assertAlmostEqual(book['luci'][0]['durata'], 200.0)

    def test_flat_rectangle_shape(self):
        book = df.compute_project(rectangle_exhaust())
        port = book['luci'][0]
        self.assertAlmostEqual(port['area_mm2'], 2 * 25 * math.radians(30) * 10.0, delta=0.01)
        self.assertAlmostEqual(port['durata_lati'], 200.0, delta=1e-6)
        window = port['windows'][0]
        half = window['half_arc']
        self.assertAlmostEqual(df.window_top_depth(window, 0.0), port['top_y'])
        self.assertAlmostEqual(df.window_top_depth(window, half), port['top_y'])
        self.assertAlmostEqual(df.window_bottom_depth(window, 0.0), port['top_y'] + 10.0)
        points = df.window_outline(window, 96)
        self.assertEqual(len(points), 192)

    def test_rounded_corners_lower_the_side_timing_and_the_area(self):
        raw = rectangle_exhaust()
        square = df.compute_project(raw)['luci'][0]
        raw['luci'][0].update(raggio_sup=4.0, raggio_inf=3.0)
        rounded = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(rounded['durata_lati'],
                               df.duration_at_depth(rounded['top_y'] + 4.0 - DECK, STROKE, ROD),
                               places=6)
        self.assertLess(rounded['durata_lati'], square['durata_lati'])
        self.assertLess(rounded['area_mm2'], square['area_mm2'])
        window = rounded['windows'][0]
        half = window['half_arc']
        self.assertAlmostEqual(df.window_top_depth(window, half), rounded['top_y'] + 4.0)
        self.assertAlmostEqual(df.window_top_depth(window, 0.0), rounded['top_y'])
        self.assertAlmostEqual(df.window_bottom_depth(window, half), rounded['top_y'] + 10.0 - 3.0)

    def test_arched_top(self):
        raw = rectangle_exhaust()
        raw['luci'][0].update(tetto='arco', sagitta=2.0, raggio_sup=0.0, raggio_inf=2.0)
        port = df.compute_project(raw)['luci'][0]
        window = port['windows'][0]
        half = window['half_arc']
        self.assertAlmostEqual(df.window_top_depth(window, 0.0), port['top_y'])
        self.assertAlmostEqual(df.window_top_depth(window, half), port['top_y'] + 2.0)
        self.assertAlmostEqual(port['durata_lati'],
                               df.duration_at_depth(port['top_y'] + 2.0 - DECK, STROKE, ROD),
                               places=6)

    def test_two_windows_and_bridge(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4)
        port = df.compute_project(raw)['luci'][0]
        half_deg = math.degrees(math.asin(25.0 / 50.0))
        bridge_deg = math.degrees(math.asin(4.0 / 50.0))
        self.assertAlmostEqual(port['spans'][0][0], -half_deg)
        self.assertAlmostEqual(port['spans'][0][1], -bridge_deg)
        self.assertAlmostEqual(port['spans'][1][0], bridge_deg)
        self.assertAlmostEqual(port['spans'][1][1], half_deg)
        self.assertAlmostEqual(port['ponte_arco'], 2 * 25 * bridge_deg * math.pi / 180, delta=1e-6)
        self.assertAlmostEqual(port['ponte_meta'], bridge_deg)
        self.assertEqual(len(port['windows']), 2)
        self.assertAlmostEqual(port['windows'][1]['center_x'] - port['windows'][0]['center_x'],
                               2 * port['window_center_offset'])
        self.assertAlmostEqual(port['largest_finestra_corda'],
                               2 * 25 * math.sin(port['window_half_arc'] / 25), delta=1e-9)

    def test_three_windows_with_two_bridges(self):
        raw = project()
        raw['luci'][0].update(larghezza=40.0, larghezza_inf=20.0, finestre=3,
                              traversino=3.0, raggio_sup=2.0, raggio_inf=1.5)
        port = df.compute_project(raw)['luci'][0]
        half_total = 25.0 * math.asin(40.0 / 50.0)
        half_bridge = 25.0 * math.asin(3.0 / 50.0)
        half_window = (half_total - 2.0 * half_bridge) / 3.0
        spacing = 2.0 * (half_window + half_bridge)
        self.assertEqual(len(port['windows']), 3)
        self.assertEqual(len(port['bridge_spans']), 2)
        self.assertEqual(len(port['bridge_spans_bottom']), 2)
        self.assertAlmostEqual(port['window_half_arc'], half_window, places=6)
        for index, window in enumerate(port['windows']):
            offset = (index - 1) * spacing
            self.assertAlmostEqual(window['top_center_x'],
                                   port['top_center_x'] + offset, places=6)
            self.assertAlmostEqual(window['half_arc'], half_window, places=6)
        self.assertAlmostEqual(port['spans'][0][1], port['bridge_spans'][0][0], places=6)
        self.assertAlmostEqual(port['bridge_spans'][0][1], port['spans'][1][0], places=6)
        self.assertAlmostEqual(port['spans'][1][1], port['bridge_spans'][1][0], places=6)
        self.assertAlmostEqual(port['bridge_spans'][1][1], port['spans'][2][0], places=6)
        bridge_mid = (port['bridge_spans'][0][0] + port['bridge_spans'][0][1]) / 2.0
        self.assertAlmostEqual(bridge_mid,
                               math.degrees(-port['window_center_offset'] / 25.0),
                               places=6)
        self.assertAlmostEqual((port['bridge_spans'][1][0]
                                + port['bridge_spans'][1][1]) / 2.0, -bridge_mid, places=6)
        expected_chord = 2.0 * 25.0 * math.sin(half_window / 25.0)
        self.assertAlmostEqual(port['largest_finestra_corda'], expected_chord, places=6)
        self.assertAlmostEqual(port['percento_traversino'], 6.0)
        self.assertFalse(port['wrapped'])

    def test_three_windows_need_room_for_two_bridges(self):
        raw = project()
        raw['luci'][0].update(finestre=3, traversino=13.0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        message = str(caught.exception)
        self.assertIn('2 traversini', message)
        self.assertIn('12.5 mm', message)

    def test_real_window_width_accounts_for_top_radius(self):
        raw = project()
        raw['luci'][0].update(larghezza=40.0, larghezza_inf=20.0, finestre=2,
                              traversino=3.0, raggio_sup=0.0, raggio_inf=2.0)
        square = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(square['finestra_corda_reale'],
                               square['largest_finestra_corda'], delta=0.05)
        raw['luci'][0]['raggio_sup'] = 5.0
        rounded = df.compute_project(raw)['luci'][0]
        self.assertLess(rounded['finestra_corda_reale'],
                        square['finestra_corda_reale'] - 3.0)
        self.assertGreater(rounded['finestra_corda_reale'], 0.0)
        self.assertAlmostEqual(rounded['percento_finestra_reale'],
                               100.0 * rounded['finestra_corda_reale'] / BORE)

    def test_traversino_must_be_smaller_than_the_port(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=30)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        message = str(caught.exception)
        self.assertIn('25.0 mm', message)
        self.assertNotIn('{', message)

    def test_two_windows_need_a_bridge(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=0)
        with self.assertRaises(df.InputError):
            df.compute_project(raw)

    def test_radii_must_fit_the_window(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4, raggio_sup=6.0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('raggio superiore', str(caught.exception))
        raw = project()
        raw['luci'][0].update(altezza=5.0, raggio_sup=4.0, raggio_inf=3.0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('non entrano', str(caught.exception))

    def test_arched_top_needs_a_positive_sagitta_that_fits(self):
        raw = project()
        raw['luci'][0].update(tetto='arco', sagitta=0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('sagitta', str(caught.exception))
        raw = project()
        raw['luci'][0].update(tetto='arco', sagitta=19.0, raggio_inf=3.0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('sagitta', str(caught.exception))

    def test_window_below_limit_is_rejected(self):
        raw = project()
        raw['luci'][0]['altezza'] = 60
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('PMI', str(caught.exception))

    def test_short_rod_is_rejected(self):
        raw = project()
        raw['cilindro']['biella'] = 15
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('Biella', str(caught.exception))

    def test_non_finite_and_fractional_windows_are_rejected(self):
        raw = project()
        raw['luci'][0]['durata'] = 'nan'
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('finito', str(caught.exception))
        raw = project()
        raw['luci'][0]['finestre'] = 1.5
        with self.assertRaises(df.InputError):
            df.compute_project(raw)

    def test_invalid_project_shapes_are_rejected(self):
        with self.assertRaises(df.InputError):
            df.compute_project([])
        raw = project()
        raw['luci'] = []
        with self.assertRaises(df.InputError):
            df.compute_project(raw)
        raw = project()
        raw['luci'] = [dict(raw['luci'][0]) for _ in range(df.MAX_DUCTS + 1)]
        with self.assertRaises(df.InputError):
            df.compute_project(raw)
        raw = project()
        raw['luci'][0]['tipo'] = 'scarico magico'
        with self.assertRaises(df.InputError):
            df.compute_project(raw)
        raw = project()
        raw['luci'][0]['tetto'] = 'cupola'
        with self.assertRaises(df.InputError):
            df.compute_project(raw)

    def test_overlapping_windows_are_flagged(self):
        raw = project()
        extra = dict(raw['luci'][1])
        extra.update(nome='Travaso extra', angolo=100)
        raw['luci'].append(extra)
        warnings = df.compute_project(raw)['avvisi']
        self.assertTrue(any('Travaso extra' in line and 'si sovrappongono' in line
                            for line in warnings))

    def test_window_over_a_bridge_is_flagged(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4)
        extra = dict(raw['luci'][1])
        extra.update(nome='Luce sul ponte', angolo=0, larghezza=4, raggio_sup=0.0, raggio_inf=0.0)
        raw['luci'].append(extra)
        warnings = df.compute_project(raw)['avvisi']
        self.assertTrue(any('Luce sul ponte invade il traversino di Scarico' in line
                            for line in warnings))


class ArcoRadiusTests(unittest.TestCase):
    def test_arched_top_applies_top_radius_to_area_and_timing(self):
        raw = rectangle_exhaust(12.0)
        raw['luci'][0].update(tetto='arco', sagitta=2.0, raggio_inf=2.0, raggio_sup=0.0)
        sharp = df.compute_project(raw)['luci'][0]
        raw['luci'][0]['raggio_sup'] = 4.0
        rounded = df.compute_project(raw)['luci'][0]
        self.assertLess(rounded['area_mm2'], sharp['area_mm2'])
        self.assertLess(rounded['durata_lati'], sharp['durata_lati'])
        window = rounded['windows'][0]
        half = window['half_arc']
        self.assertGreater(df.window_top_depth(window, half), rounded['top_y'] + 2.0)

    def test_arched_top_radius_wider_than_window_is_rejected(self):
        raw = rectangle_exhaust(12.0)
        raw['luci'][0].update(tetto='arco', sagitta=2.0, raggio_inf=2.0, raggio_sup=40.0)
        with self.assertRaises(df.InputError) as caught:
            df.compute_project(raw)
        self.assertIn('raggio superiore', str(caught.exception))


class ProjectionTests(unittest.TestCase):
    def test_rectangle_projection_matches_chord_plane(self):
        port = df.compute_project(rectangle_exhaust(10.0))['luci'][0]
        self.assertAlmostEqual(port['area_proiezione_mm2'], 25.0 * 10.0, delta=0.5)
        self.assertLess(port['area_proiezione_mm2'], port['area_mm2'])

    def test_arched_projection_is_smaller_than_developed(self):
        raw = rectangle_exhaust(12.0)
        raw['luci'][0].update(tetto='arco', sagitta=2.0, raggio_sup=4.0, raggio_inf=2.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertLess(port['area_proiezione_mm2'], port['area_mm2'])
        self.assertGreater(port['area_proiezione_mm2'], 0.0)


class Am6RealeTests(unittest.TestCase):
    CYL = dict(alesaggio=40.5, corsa=39.2, biella=85.0, piano_cielo=0.0)
    SCARICO = dict(nome='Scarico', tipo='scarico', angolo=0.0, durata=176.0,
                   modo_larghezza='corda', larghezza=28.0, larghezza_inf=28.0,
                   spostamento_sup=0.0, spostamento_inf=0.0, altezza=12.75,
                   finestre=1, traversino=0.0, raggio_sup=4.0, raggio_inf=4.5,
                   tetto='arco', sagitta=2.5, asimmetrica=False)

    def test_scarico_reale_area_e_cinematica(self):
        port = df._port(dict(self.SCARICO), 0, dict(self.CYL))
        self.assertAlmostEqual(port['area_proiezione_mm2'], 327.0, delta=1.5)
        self.assertAlmostEqual(port['area_mm2'], 357.0, delta=2.0)
        self.assertGreater(port['area_mm2'], port['area_proiezione_mm2'])
        self.assertAlmostEqual(port['crown_top'], 22.5718, delta=0.001)
        self.assertAlmostEqual(port['larghezza'], 28.0, delta=1e-9)
        self.assertAlmostEqual(port['bottom_y'], 39.2 - 3.88, delta=0.02)

    def test_scarico_reale_max_scoperta_coincide_con_geometrica(self):
        port = df._port(dict(self.SCARICO), 0, dict(self.CYL))
        bdc = self.CYL['piano_cielo'] + self.CYL['corsa']
        self.assertAlmostEqual(df.exposed_area(port['windows'][0], bdc),
                               port['area_mm2'], delta=0.01)


class VShapeTests(unittest.TestCase):
    def test_v_port_tapers_to_a_point(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(larghezza_inf=0.0, raggio_inf=0.0)
        port = df.compute_project(raw)['luci'][0]
        rect = df.compute_project(rectangle_exhaust(10.0))['luci'][0]
        self.assertAlmostEqual(port['area_mm2'], rect['area_mm2'] / 2.0, delta=0.6)
        self.assertAlmostEqual(port['larghezza_inf'], 0.0)
        self.assertLess(port['area_mm2'], rect['area_mm2'])
        window = port['windows'][0]
        bottom = [p for p in window['outline'] if p[1] > port['top_y'] + 9.9]
        self.assertTrue(bottom)
        self.assertLess(max(x for x, _ in bottom) - min(x for x, _ in bottom), 0.2)
        self.assertAlmostEqual(window['top_max_y'], port['top_y'], delta=1e-6)

    def test_v_port_can_widen_at_the_base(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(larghezza_inf=40.0, raggio_inf=0.0)
        port = df.compute_project(raw)['luci'][0]
        rect = df.compute_project(rectangle_exhaust(10.0))['luci'][0]
        self.assertGreater(port['larghezza_inf_arco'], port['larghezza_arco'])
        self.assertGreater(port['area_mm2'], rect['area_mm2'])
        window = port['windows'][0]
        self.assertGreater(window['bottom_half_arc'], window['top_half_arc'])
        coordinates = window['outline']
        upper = max(x for x, y in coordinates if y < port['top_y'] + 0.5)
        lower = max(x for x, y in coordinates if y > port['top_y'] + 9.5)
        self.assertGreater(lower, upper)

    def test_base_can_be_shifted_for_asymmetric_v(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(larghezza_inf=12.0, spostamento_inf=5.0, raggio_inf=0.0)
        port = df.compute_project(raw)['luci'][0]
        window = port['windows'][0]
        center = df.x_of_angle(0, BORE)
        self.assertAlmostEqual(window['top_center_x'], center, delta=1e-9)
        self.assertAlmostEqual(window['bottom_center_x'], center + 5.0, delta=1e-9)

    def test_v_roof_profiles(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(tetto='v', sagitta=2.0, raggio_sup=0.0, raggio_inf=0.0)
        peak = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(peak['durata_centro'], peak['durata'], delta=0.05)
        self.assertLess(peak['durata_lati'], peak['durata'])
        window = peak['windows'][0]
        self.assertAlmostEqual(window['top_center_y'], peak['top_y'], delta=1e-6)
        self.assertAlmostEqual(window['side_left_y'], peak['top_y'] + 2.0, delta=0.02)
        self.assertAlmostEqual(window['side_right_y'], peak['top_y'] + 2.0, delta=0.02)

        raw['luci'][0]['tetto'] = 'v_rovesciato'
        valley = df.compute_project(raw)['luci'][0]
        window = valley['windows'][0]
        self.assertAlmostEqual(window['top_center_y'], valley['top_y'] + 2.0, delta=1e-6)
        self.assertAlmostEqual(window['side_left_y'], valley['top_y'], delta=1e-6)
        self.assertAlmostEqual(window['side_right_y'], valley['top_y'], delta=1e-6)
        self.assertLess(valley['durata_centro'], valley['durata'] - 0.5)
        self.assertLess(valley['durata_min'], valley['durata'] - 0.5)
        self.assertLess(valley['area_mm2'], peak['area_mm2'] + 1.0)

    def test_inclined_roof_lowers_one_side(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(tetto='inclinato', sagitta=2.0,
                              raggio_sup=0.0, raggio_inf=0.0)
        port = df.compute_project(raw)['luci'][0]
        window = port['windows'][0]
        self.assertAlmostEqual(window['side_left_y'], port['top_y'], delta=1e-6)
        self.assertAlmostEqual(window['side_right_y'], port['top_y'] + 2.0, delta=0.02)
        self.assertLess(port['durata_dx'], port['durata_sx'])
        self.assertAlmostEqual(port['durata_lati'], port['durata_dx'], places=6)
        self.assertLess(port['durata_centro'], port['durata'])

        raw['luci'][0]['sagitta'] = -2.0
        port = df.compute_project(raw)['luci'][0]
        window = port['windows'][0]
        self.assertAlmostEqual(window['side_left_y'], port['top_y'] + 2.0, delta=0.02)
        self.assertAlmostEqual(window['side_right_y'], port['top_y'], delta=1e-6)
        self.assertLess(port['durata_sx'], port['durata_dx'])

    def test_fillet_area_matches_rounded_rectangle(self):
        raw = rectangle_exhaust(10.0)
        raw['luci'][0].update(raggio_sup=4.0, raggio_inf=3.0)
        port = df.compute_project(raw)['luci'][0]
        width = 2 * 25 * math.radians(30)
        expected = width * 10.0 - 2.0 * (1.0 - math.pi / 4.0) * (4.0 ** 2 + 3.0 ** 2)
        self.assertAlmostEqual(port['area_mm2'], expected, delta=0.8)
        window = port['windows'][0]
        self.assertAlmostEqual(window['side_left_y'], port['top_y'] + 4.0, delta=0.02)
        self.assertAlmostEqual(window['side_right_y'], port['top_y'] + 4.0, delta=0.02)

    def test_two_window_v_port_keeps_the_bridge(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4.0, larghezza_inf=10.0,
                              raggio_sup=2.0, raggio_inf=0.0, tetto='piatto',
                              sagitta=0.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertEqual(len(port['windows']), 2)
        self.assertAlmostEqual(port['ponte_arco'], 4.005, delta=0.01)
        for window in port['windows']:
            self.assertLess(window['bottom_half_arc'], window['top_half_arc'])

    def test_two_window_base_reaches_requested_chord(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4.0, larghezza=25.0,
                              larghezza_inf=14.0, raggio_sup=0.0, raggio_inf=0.0,
                              tetto='piatto', sagitta=0.0)
        port = df.compute_project(raw)['luci'][0]
        left = port['spans_bottom'][0][0]
        right = port['spans_bottom'][-1][1]
        base_chord = BORE * math.sin(math.radians((right - left) / 2.0))
        self.assertAlmostEqual(base_chord, 14.0, delta=0.05)
        gap = port['spans_bottom'][1][0] - port['spans_bottom'][0][1]
        bridge_chord = BORE * math.sin(math.radians(gap / 2.0))
        self.assertAlmostEqual(bridge_chord, 4.0, delta=0.05)

    def test_two_pointy_windows_keep_the_bridge_width_at_the_base(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4.0, larghezza=25.0,
                              larghezza_inf=0.0, raggio_sup=0.0, raggio_inf=0.0,
                              tetto='piatto', sagitta=0.0)
        port = df.compute_project(raw)['luci'][0]
        left, right = port['windows']
        self.assertAlmostEqual(left['bottom_half_arc'], 0.0)
        self.assertAlmostEqual(right['bottom_half_arc'], 0.0)
        self.assertAlmostEqual(right['bottom_center_x'] - left['bottom_center_x'],
                               port['ponte_arco'], places=6)
        center = df.x_of_angle(0, BORE)
        self.assertAlmostEqual(left['bottom_center_x'],
                               center - port['ponte_arco'] / 2.0, places=6)
        self.assertAlmostEqual(right['bottom_center_x'],
                               center + port['ponte_arco'] / 2.0, places=6)


class AsymmetricTests(unittest.TestCase):
    def _one_port(self, **changes):
        raw = project()
        raw['luci'] = [dict(raw['luci'][0])]
        raw['luci'][0].update(changes)
        return raw

    def _one_transfer(self, index=1, **changes):
        raw = project()
        raw['luci'] = [dict(raw['luci'][index])]
        raw['luci'][0].update(changes)
        return raw

    def test_top_shift_moves_the_crown_and_its_spans(self):
        raw = self._one_port(asimmetrica=True, spostamento_sup=3.0)
        port = df.compute_project(raw)['luci'][0]
        center = df.x_of_angle(0.0, BORE)
        self.assertAlmostEqual(port['top_center_x'], center + 3.0, places=6)
        self.assertAlmostEqual(port['windows'][0]['top_center_x'], center + 3.0, places=6)
        self.assertAlmostEqual(port['larghezza_arco'],
                               2.0 * (BORE / 2.0) * math.radians(30.0), places=6)
        shift_deg = math.degrees(3.0 / (BORE / 2.0))
        self.assertAlmostEqual(port['spans'][0][0], -30.0 + shift_deg, places=6)
        self.assertAlmostEqual(port['spans'][0][1], 30.0 + shift_deg, places=6)

    def test_top_shift_is_ignored_without_independent_sides(self):
        raw = self._one_port(asimmetrica=False, spostamento_sup=4.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['spostamento_sup'], 0.0)
        self.assertAlmostEqual(port['top_center_x'], df.x_of_angle(0.0, BORE), places=6)

    def test_independent_top_edge_keeps_the_opposite_edge(self):
        raw = self._one_port(asimmetrica=True)
        base = df.compute_project(raw)['luci'][0]
        half = base['larghezza_arco'] / 2.0
        left = base['top_center_x'] - half
        new_half = half + 2.5
        radius = BORE / 2.0
        raw['luci'][0].update(
            larghezza=2.0 * radius * math.sin(new_half / radius),
            spostamento_sup=2.5,
        )
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['top_center_x'] - port['larghezza_arco'] / 2.0,
                               left, places=6)
        self.assertAlmostEqual(port['top_center_x'] + port['larghezza_arco'] / 2.0,
                               left + 2.0 * new_half, places=6)

    def test_independent_base_edge_keeps_the_opposite_edge(self):
        raw = self._one_port(asimmetrica=True)
        base = df.compute_project(raw)['luci'][0]
        half = base['larghezza_inf_arco'] / 2.0
        left = base['base_center_x'] - half
        new_half = half + 2.0
        radius = BORE / 2.0
        raw['luci'][0].update(
            larghezza_inf=2.0 * radius * math.sin(new_half / radius),
            spostamento_inf=2.0,
        )
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['base_center_x'] - port['larghezza_inf_arco'] / 2.0,
                               left, places=6)
        self.assertAlmostEqual(port['base_center_x'] + port['larghezza_inf_arco'] / 2.0,
                               left + 2.0 * new_half, places=6)

    def test_pulling_the_corner_away_clears_the_adjacent_overlap(self):
        raw = project()
        raw['luci'] = [dict(raw['luci'][0]), dict(raw['luci'][1])]
        raw['luci'][0].update(angolo=0.0, larghezza=45.0, larghezza_inf=45.0,
                              raggio_sup=0.0, raggio_inf=0.0)
        raw['luci'][1].update(angolo=65.0, larghezza=16.0, larghezza_inf=16.0,
                              raggio_sup=0.0, raggio_inf=0.0, asimmetrica=False)
        before = df.compute_project(raw)
        self.assertTrue(any('sovrappongono' in message for message in before['avvisi']))

        radius = BORE / 2.0
        exhaust_edge = math.degrees(df.chord_to_angle(45.0, radius))
        old_half = math.degrees(df.chord_to_angle(16.0, radius))
        right_edge = 65.0 + old_half
        new_left = exhaust_edge + 1.0
        new_half = (right_edge - new_left) / 2.0
        new_center = new_left + new_half
        shift = radius * math.radians(new_center - 65.0)
        chord = 2.0 * radius * math.sin(math.radians(new_half))
        raw['luci'][1].update(asimmetrica=True, larghezza=chord, spostamento_sup=shift,
                              larghezza_inf=chord, spostamento_inf=shift)
        after = df.compute_project(raw)
        self.assertFalse(any('sovrappongono' in message for message in after['avvisi']))
        port = after['luci'][1]
        self.assertAlmostEqual(port['spans'][0][0], new_left, places=6)
        self.assertAlmostEqual(port['spans'][0][1], right_edge, places=6)

    def test_two_window_shift_moves_the_bridge_without_changing_its_width(self):
        raw = self._one_transfer(1, finestre=2, traversino=2.0, larghezza=20.0,
                                 larghezza_inf=20.0, raggio_sup=0.0, raggio_inf=0.0,
                                 asimmetrica=True, spostamento_sup=3.0,
                                 spostamento_inf=-2.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertEqual(len(port['windows']), 2)
        self.assertAlmostEqual(port['ponte_arco'], 2.0, delta=0.01)
        top_mid = (port['bridge_span'][0] + port['bridge_span'][1]) / 2.0
        bottom_mid = (port['bridge_span_bottom'][0] + port['bridge_span_bottom'][1]) / 2.0
        self.assertAlmostEqual(top_mid, port['angolo']
                               + math.degrees(3.0 / (BORE / 2.0)), places=6)
        self.assertAlmostEqual(bottom_mid, port['angolo']
                               - math.degrees(2.0 / (BORE / 2.0)), places=6)
        self.assertAlmostEqual(port['windows'][0]['top_center_x'] + port['windows'][1]['top_center_x'],
                               2.0 * port['top_center_x'], places=6)

    def test_roof_styles_stay_active_with_independent_sides(self):
        raw = self._one_port(asimmetrica=True, spostamento_sup=2.0,
                             tetto='v', sagitta=2.0, raggio_sup=0.0, raggio_inf=0.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertEqual(port['tetto'], 'v')
        self.assertAlmostEqual(port['sagitta'], 2.0)
        window = port['windows'][0]
        self.assertAlmostEqual(window['top_center_y'], port['top_y'], places=6)
        self.assertAlmostEqual(window['side_left_y'], port['top_y'] + 2.0, delta=0.02)
        self.assertAlmostEqual(window['side_right_y'], port['top_y'] + 2.0, delta=0.02)

    def test_base_shift_stays_active_without_independent_sides(self):
        raw = self._one_port(asimmetrica=False, spostamento_inf=3.0)
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['spostamento_inf'], 3.0)
        self.assertAlmostEqual(port['base_center_x'],
                               df.x_of_angle(0.0, BORE) + 3.0, places=6)

    def test_symmetric_port_reports_the_actual_flank_durations(self):
        raw = self._one_port()
        port = df.compute_project(raw)['luci'][0]
        self.assertAlmostEqual(port['durata_sx'], port['durata_fianco_sx'], places=9)
        self.assertAlmostEqual(port['durata_dx'], port['durata_fianco_dx'], places=9)
        self.assertLess(port['durata_lati'], port['durata'])

        flat = rectangle_exhaust(10.0)
        flat_port = df.compute_project(flat)['luci'][0]
        self.assertAlmostEqual(flat_port['durata_sx'], flat_port['durata'], places=6)
        self.assertAlmostEqual(flat_port['durata_dx'], flat_port['durata'], places=6)

    def test_shift_out_of_range_is_rejected(self):
        raw = self._one_port(asimmetrica=True, spostamento_sup=60.0)
        with self.assertRaises(df.InputError):
            df.compute_project(raw)

    def test_asymmetric_flag_accepts_text_values(self):
        raw = self._one_port(asimmetrica='sì', spostamento_sup=2.0)
        self.assertTrue(df.compute_project(raw)['luci'][0]['asimmetrica'])
        raw = self._one_port(asimmetrica='no')
        self.assertFalse(df.compute_project(raw)['luci'][0]['asimmetrica'])


class SeamWrapTests(unittest.TestCase):
    def _one_port(self, **changes):
        raw = project()
        raw['luci'] = [dict(raw['luci'][0])]
        raw['luci'][0].update(changes)
        return raw

    def test_port_at_180_is_drawn_in_two_halves(self):
        raw = self._one_port(angolo=180.0, larghezza=12.0)
        book = df.compute_project(raw)
        port = book['luci'][0]
        self.assertTrue(port['wrapped'])
        self.assertGreater(port['spans'][0][1], 180.0)
        drawing = df.build_drawing(book)
        parts = [item for item in drawing['items']
                 if item.get('role') == 'port' and item.get('duct') == 0]
        self.assertEqual(len(parts), 2)
        self.assertTrue(any(min(x for x, _ in item['points']) < 1.0 for item in parts))
        self.assertTrue(any(max(x for x, _ in item['points']) > drawing['width'] - 1.0
                            for item in parts))
        tags = [item for item in drawing['items']
                if item.get('role') == 'tag' and item.get('duct') == 0]
        self.assertEqual(len(tags), 2)
        texts = [item['text'] for item in drawing['items'] if item['kind'] == 'text']
        self.assertTrue(any('avvolge la giunzione' in text.lower() for text in texts))
        raw_zero = self._one_port(angolo=0.0, larghezza=12.0)
        area_zero = df.compute_project(raw_zero)['luci'][0]['area_mm2']
        self.assertAlmostEqual(port['area_mm2'], area_zero, delta=0.01)

    def test_two_window_port_at_seam_splits_the_bridge(self):
        raw = self._one_port(angolo=180.0, larghezza=25.0, finestre=2, traversino=4.0,
                             tetto='arco', sagitta=1.5, raggio_inf=2.0)
        book = df.compute_project(raw)
        port = book['luci'][0]
        self.assertTrue(port['wrapped'])
        drawing = df.build_drawing(book)
        parts = [item for item in drawing['items']
                 if item.get('role') == 'port' and item.get('duct') == 0]
        self.assertEqual(len(parts), 2)
        self.assertTrue(any(max(x for x, _ in item['points']) < drawing['width'] / 2
                            for item in parts))
        self.assertTrue(any(min(x for x, _ in item['points']) > drawing['width'] / 2
                            for item in parts))
        zones = [item for item in drawing['items']
                 if item.get('role') == 'bridge_zone' and item.get('duct') == 0]
        self.assertEqual(len(zones), 2)
        bounds = sorted((min(x for x, _ in zone['points']),
                         max(x for x, _ in zone['points'])) for zone in zones)
        self.assertAlmostEqual(bounds[0][0], 0.0, delta=0.01)
        self.assertAlmostEqual(bounds[1][1], drawing['width'], delta=0.01)
        tags = [item for item in drawing['items']
                if item.get('role') == 'tag' and item.get('duct') == 0]
        self.assertEqual(len(tags), 2)

    def test_overlap_across_the_seam_is_flagged(self):
        raw = project()
        first = dict(raw['luci'][1])
        first.update(nome='Travaso destro', angolo=175.0, larghezza=12.0,
                     raggio_sup=0.0, raggio_inf=0.0)
        second = dict(raw['luci'][1])
        second.update(nome='Travaso sinistro', angolo=-175.0, larghezza=12.0,
                      raggio_sup=0.0, raggio_inf=0.0)
        raw['luci'] = [first, second]
        warnings = df.compute_project(raw)['avvisi']
        self.assertTrue(any('Travaso destro' in line and 'Travaso sinistro' in line
                            and 'si sovrappongono' in line for line in warnings))


class OpeningLawTests(unittest.TestCase):
    def test_rectangle_area_against_analytic_values(self):
        port = df.compute_project(rectangle_exhaust())['luci'][0]
        width = 2 * 25 * math.radians(30)
        self.assertAlmostEqual(port['area_mm2'], width * 10.0, delta=0.01)
        self.assertAlmostEqual(df.open_area_at_depth(port, DECK + STROKE), width * 10.0, delta=0.01)
        self.assertAlmostEqual(df.open_area_at_depth(port, port['top_y'] + 5.0), width * 5.0, delta=0.01)
        self.assertAlmostEqual(df.open_area_at_depth(port, port['top_y']), 0.0, delta=1e-9)

    def test_law_is_symmetric_and_zero_outside_the_port(self):
        book = df.compute_project(rectangle_exhaust())
        port = book['luci'][0]
        law = df.opening_law(port, book['cilindro'], step=1.0)
        self.assertEqual(len(law['angoli']), 361)
        self.assertEqual(law['angoli'][-1], 360.0)
        self.assertAlmostEqual(law['aree'][180], port['area_mm2'], delta=0.01)
        self.assertAlmostEqual(law['aree'][80], 0.0, delta=0.01)
        self.assertAlmostEqual(law['aree'][280], 0.0, delta=0.01)
        self.assertGreater(law['aree'][81], 0.0)
        self.assertGreater(law['aree'][279], 0.0)
        self.assertEqual(law['aree'][79], 0.0)
        self.assertEqual(law['aree'][281], 0.0)
        for left, right in ((85, 275), (100, 260), (120, 240)):
            self.assertAlmostEqual(law['aree'][left], law['aree'][right], delta=1e-6)
        self.assertAlmostEqual(law['apertura'], 80.0)
        self.assertAlmostEqual(law['chiusura'], 280.0)

    def test_rounded_shape_opens_more_gently(self):
        raw = rectangle_exhaust()
        square = df.compute_project(raw)['luci'][0]
        raw['luci'][0].update(raggio_sup=4.0, raggio_inf=3.0)
        rounded = df.compute_project(raw)['luci'][0]
        depth = rounded['top_y'] + 1.0
        self.assertLess(df.open_area_at_depth(rounded, depth), df.open_area_at_depth(square, depth))
        self.assertLess(df.open_area_at_depth(rounded, DECK + STROKE),
                        df.open_area_at_depth(square, DECK + STROKE))

    def test_law_reports_center_extremes_and_area_integral(self):
        book = computed()
        port = book['luci'][0]
        law = df.opening_law(port, book['cilindro'], step=1.0)
        self.assertEqual(law['durata_max'], port['durata'])
        self.assertAlmostEqual(law['durata_centro'], port['durata_centro'], places=6)
        self.assertAlmostEqual(law['durata_lati'], port['durata_lati'], places=6)
        self.assertLessEqual(law['durata_min'], law['durata_centro'] + 1e-9)
        self.assertGreater(law['area_integrale'], 0.0)
        self.assertAlmostEqual(law['area_media'], law['area_integrale'] / 360.0, places=6)
        self.assertLess(law['area_media'], law['area_max'])
        expected = 0.0
        for angle, area in zip(law['angoli'], law['aree']):
            expected += area
        self.assertAlmostEqual(law['area_integrale'], expected - law['aree'][0] / 2.0
                               - law['aree'][-1] / 2.0, delta=0.5)

    def test_v_shape_opens_more_slowly_than_rectangle(self):
        raw = rectangle_exhaust(10.0)
        rectangle = df.compute_project(raw)['luci'][0]
        raw['luci'][0]['larghezza_inf'] = 0.0
        triangle = df.compute_project(raw)['luci'][0]
        law_rect = df.opening_law(rectangle, df.compute_project(raw)['cilindro'], step=1.0)
        law_tri = df.opening_law(triangle, df.compute_project(raw)['cilindro'], step=1.0)
        self.assertLess(max(law_tri['aree']), max(law_rect['aree']))
        self.assertLess(law_tri['area_integrale'], law_rect['area_integrale'])


class JsonTests(unittest.TestCase):
    def test_roundtrip_saves_only_target_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'progetto.json')
            book = computed()
            df.save_project(project(), path)
            with open(path, encoding='utf-8') as handle:
                payload = json.load(handle)
            self.assertEqual(payload['versione'], 7)
            self.assertEqual(len(payload['luci']), 3)
            self.assertEqual(set(payload['luci'][0]),
                             {'nome', 'tipo', 'angolo', 'durata', 'larghezza',
                              'larghezza_inf', 'spostamento_sup', 'spostamento_inf',
                              'altezza', 'finestre', 'traversino', 'raggio_sup',
                              'raggio_inf', 'tetto', 'sagitta', 'asimmetrica',
                              'modo_larghezza'})
            self.assertFalse(payload['luci'][0]['asimmetrica'])
            self.assertAlmostEqual(payload['luci'][0]['spostamento_sup'], 0.0)
            self.assertAlmostEqual(payload['luci'][0]['spostamento_inf'], 0.0)
            for legacy in ('durata_sx', 'durata_dx', 'lato_angolo', 'rampa_pct'):
                self.assertNotIn(legacy, payload['luci'][0])
            self.assertNotIn('area_mm2', payload['luci'][0])
            self.assertNotIn('durata_lati', payload['luci'][0])
            loaded = df.load_project(path)
            again = df.compute_project(loaded)
            for old, new in zip(book['luci'], again['luci']):
                self.assertEqual(old['nome'], new['nome'])
                self.assertAlmostEqual(old['durata'], new['durata'], places=9)
                self.assertAlmostEqual(old['larghezza'], new['larghezza'], places=9)
                self.assertAlmostEqual(old['area_mm2'], new['area_mm2'], places=6)

    def test_v1_project_is_migrated(self):
        legacy = {
            'versione': 1,
            'cilindro': {'alesaggio': 50, 'corsa': 39.2, 'biella': 85, 'offset_piano': 0.8},
            'condotti': [
                {'nome': 'Scarico', 'tipo': 'scarico', 'angolo': 0, 'larghezza': 60,
                 'altezza': 19.73, 'bordo_alto': 20.27, 'target': 200, 'finestre': 2,
                 'traversino': 4, 'modifica': True},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'vecchio.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(legacy, handle)
            loaded = df.load_project(path)
        self.assertAlmostEqual(loaded['cilindro']['piano_cielo'], 0.8)
        self.assertAlmostEqual(loaded['luci'][0]['durata'], 200.0)
        self.assertAlmostEqual(loaded['luci'][0]['larghezza'], 25.0, delta=1e-9)
        self.assertAlmostEqual(loaded['luci'][0]['traversino'], 3.9975, delta=0.002)
        self.assertEqual(loaded['luci'][0]['tetto'], 'piatto')
        book = df.compute_project(loaded)
        self.assertAlmostEqual(book['luci'][0]['top_y'], 19.2171, delta=0.002)
        self.assertEqual(len(book['luci'][0]['windows']), 2)

    def test_v2_project_gets_shape_defaults(self):
        legacy = {
            'versione': 2,
            'cilindro': {'alesaggio': 50, 'corsa': 39.2, 'biella': 85, 'piano_cielo': 0.8},
            'luci': [
                {'nome': 'Scarico', 'tipo': 'scarico', 'angolo': 0, 'durata': 200,
                 'larghezza': 25.0, 'altezza': 19.73, 'finestre': 1, 'traversino': 0,
                 'raggio_sup': 4.0, 'raggio_inf': 3.0, 'tetto': 'piatto', 'sagitta': 0},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'v2.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(legacy, handle)
            loaded = df.load_project(path)
        self.assertAlmostEqual(loaded['luci'][0]['larghezza_inf'], 25.0)
        self.assertAlmostEqual(loaded['luci'][0]['spostamento_inf'], 0.0)
        book = df.compute_project(loaded)
        self.assertAlmostEqual(book['luci'][0]['area_mm2'], 505.7, delta=4.0)

    def test_v3_shape_roundtrip(self):
        raw = project()
        raw['luci'][0].update(larghezza_inf=8.0, spostamento_inf=2.5,
                              tetto='v', sagitta=2.0)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'v3.json')
            df.save_project(raw, path)
            loaded = df.load_project(path)
        self.assertEqual(loaded['luci'][0]['tetto'], 'v')
        self.assertAlmostEqual(loaded['luci'][0]['larghezza_inf'], 8.0)
        self.assertAlmostEqual(loaded['luci'][0]['spostamento_inf'], 2.5)
        self.assertAlmostEqual(df.compute_project(loaded)['luci'][0]['area_mm2'],
                               df.compute_project(raw)['luci'][0]['area_mm2'], places=6)

    def test_v6_independent_sides_roundtrip_keeps_shifts(self):
        raw = project()
        raw['luci'] = [dict(raw['luci'][0])]
        raw['luci'][0].update(asimmetrica=True, spostamento_sup=3.0,
                              spostamento_inf=-2.0, tetto='v', sagitta=2.0,
                              raggio_sup=0.0, raggio_inf=0.0)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'v6.json')
            df.save_project(raw, path)
            with open(path, encoding='utf-8') as handle:
                payload = json.load(handle)
            self.assertEqual(payload['versione'], 7)
            self.assertTrue(payload['luci'][0]['asimmetrica'])
            self.assertAlmostEqual(payload['luci'][0]['spostamento_sup'], 3.0)
            self.assertAlmostEqual(payload['luci'][0]['spostamento_inf'], -2.0)
            self.assertEqual(payload['luci'][0]['tetto'], 'v')
            self.assertAlmostEqual(payload['luci'][0]['sagitta'], 2.0)
            loaded = df.load_project(path)
        self.assertTrue(loaded['luci'][0]['asimmetrica'])
        self.assertAlmostEqual(loaded['luci'][0]['spostamento_sup'], 3.0)
        original = df.compute_project(raw)
        book = df.compute_project(loaded)
        for key in ('top_center_x', 'base_center_x', 'area_mm2', 'durata_sx',
                    'durata_dx', 'durata_lati'):
            self.assertAlmostEqual(book['luci'][0][key], original['luci'][0][key],
                                   places=6)
        self.assertEqual(book['luci'][0]['spans'], original['luci'][0]['spans'])

    def test_v5_legacy_asymmetric_fields_are_dropped(self):
        legacy = {
            'versione': 5,
            'cilindro': {'alesaggio': 50, 'corsa': 39.2, 'biella': 85, 'piano_cielo': 0.8},
            'luci': [
                {'nome': 'Scarico', 'tipo': 'scarico', 'angolo': 0, 'durata': 200,
                 'larghezza': 25.0, 'larghezza_inf': 25.0, 'spostamento_inf': 0.0,
                 'altezza': 19.73, 'finestre': 1, 'traversino': 0,
                 'raggio_sup': 4.0, 'raggio_inf': 3.0, 'tetto': 'piatto', 'sagitta': 0.0,
                 'asimmetrica': True, 'durata_sx': 200.0, 'durata_dx': 190.0,
                 'lato_angolo': 'sx', 'rampa_pct': 100.0},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'v5.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(legacy, handle)
            loaded = df.load_project(path)
        for legacy_key in ('durata_sx', 'durata_dx', 'lato_angolo', 'rampa_pct'):
            self.assertNotIn(legacy_key, loaded['luci'][0])
        self.assertTrue(loaded['luci'][0]['asimmetrica'])
        self.assertAlmostEqual(loaded['luci'][0]['spostamento_sup'], 0.0)
        port = df.compute_project(loaded)['luci'][0]
        self.assertEqual(port['tetto'], 'piatto')
        self.assertAlmostEqual(port['durata'], 200.0)
        self.assertAlmostEqual(port['durata_sx'], port['durata_fianco_sx'], places=9)

    def test_failed_replace_keeps_the_previous_file_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'progetto.json')
            with open(path, 'wb') as handle:
                handle.write(b'OLD')
            with mock.patch.object(df.os, 'replace', side_effect=OSError('bloccato')):
                with self.assertRaises(OSError):
                    df.save_project(project(), path)
            with open(path, 'rb') as handle:
                self.assertEqual(handle.read(), b'OLD')
            self.assertFalse(glob.glob(os.path.join(folder, '.tmp_*')))

    def test_successful_save_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'progetto.json')
            df.save_project(project(), path)
            self.assertTrue(os.path.exists(path))
            self.assertFalse(glob.glob(os.path.join(folder, '.tmp_*')))

    def test_invalid_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'rotto.json')
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write('{rotto')
            with self.assertRaises(df.InputError):
                df.load_project(path)
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'cilindro': df.DEFAULT_CYLINDER, 'luci': []}, handle)
            with self.assertRaises(df.InputError):
                df.load_project(path)
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'versione': 9, 'cilindro': df.DEFAULT_CYLINDER, 'luci': []}, handle)
            with self.assertRaises(df.InputError):
                df.load_project(path)


class DrawingTests(unittest.TestCase):
    def test_strip_geometry_and_reference_lines(self):
        drawing = df.build_drawing(computed())
        self.assertAlmostEqual(drawing['width'], math.pi * BORE)
        expected_strip = max(DECK + STROKE + 10.0,
                             max(port['bottom_y'] for port in computed()['luci']) + 6.0)
        self.assertAlmostEqual(drawing['strip_h'], expected_strip)
        lines = [i for i in drawing['items'] if i['kind'] == 'line' and i['y1'] < drawing['strip_h']]
        self.assertTrue([i for i in lines if i['y1'] == 0 and i['y2'] == 0 and i['color'] == 'deck'])
        self.assertTrue([i for i in lines if abs(i['y1'] - (DECK + STROKE)) < 1e-9 and i['color'] == 'bdc'])
        seams = [t for t in drawing['items'] if t['kind'] == 'text' and t['text'] == 'giunzione']
        self.assertEqual(len(seams), 2)
        self.assertAlmostEqual(sorted(t['x'] for t in seams)[0], 1.0)
        self.assertAlmostEqual(sorted(t['x'] for t in seams)[1], drawing['width'] - 1.0)
        angle_labels = [t['text'] for t in drawing['items'] if t['kind'] == 'text']
        self.assertIn('0\u00b0', angle_labels)
        self.assertIn('-180\u00b0', angle_labels)
        self.assertIn('180\u00b0', angle_labels)
        self.assertGreater(drawing['height'], drawing['strip_h'])
        self.assertFalse([t for t in drawing['items'] if t['kind'] == 'text'
                          and ('SCAVARE' in t['text'] or 'AGGIUNGERE' in t['text'])])

    def test_each_port_is_a_target_shape(self):
        book = computed()
        drawing = df.build_drawing(book)
        outlines = [i for i in drawing['items'] if i.get('role') == 'port']
        self.assertEqual(len(outlines), 3)
        exhaust = outlines[0]
        self.assertGreaterEqual(len(exhaust['points']), 200)
        self.assertEqual(exhaust['fill'], df.TYPE_FILLS['scarico'])
        xs = [p[0] for p in exhaust['points']]
        ys = [p[1] for p in exhaust['points']]
        self.assertAlmostEqual(min(ys), book['luci'][0]['top_y'], delta=0.02)
        self.assertAlmostEqual(max(ys), book['luci'][0]['bottom_y'], delta=0.02)
        self.assertLess(min(xs), df.x_of_angle(0, BORE))
        self.assertGreater(max(xs), df.x_of_angle(0, BORE))
        tags = [i for i in drawing['items'] if i.get('role') == 'tag' and i['kind'] == 'rect']
        self.assertEqual(len(tags), 3)

    def test_two_windows_with_arched_top_and_bridge(self):
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4, tetto='arco', sagitta=1.5,
                              raggio_sup=0.0, raggio_inf=2.0)
        book = df.compute_project(raw)
        drawing = df.build_drawing(book)
        outlines = [i for i in drawing['items'] if i.get('role') == 'port']
        self.assertEqual(len(outlines), 4)
        exhaust_outlines = [i for i in outlines if i['duct'] == 0]
        self.assertEqual(len(exhaust_outlines), 2)
        center = df.x_of_angle(0, BORE)
        self.assertTrue(any(abs((sum(p[0] for p in item['points']) / len(item['points'])) - center) < 12
                            for item in exhaust_outlines))
        bridge_lines = [i for i in drawing['items'] if i.get('role') == 'bridge']
        self.assertEqual(len(bridge_lines), 1)
        self.assertAlmostEqual(bridge_lines[0]['x1'], center)
        zones = [i for i in drawing['items'] if i.get('role') == 'bridge_zone']
        self.assertEqual(len(zones), 1)
        points = zones[0]['points']
        self.assertEqual(len(points), 4)
        top_x = [x for x, y in points if abs(y - book['luci'][0]['top_y']) < 1e-9]
        self.assertAlmostEqual(max(top_x) - min(top_x), 4.0, delta=0.01)
        self.assertAlmostEqual(sum(x for x, _ in points) / len(points), center,
                               delta=0.01)
        self.assertEqual(zones[0]['fill'], 'bridge')
        texts = [t['text'] for t in drawing['items'] if t['kind'] == 'text']
        joined = ' '.join(texts).lower()
        self.assertTrue(any('1. Scarico' in t for t in texts))
        self.assertIn('traversino 4', joined)
        self.assertIn('fasce verdi', joined)
        self.assertIn('tetto arco 1.5', joined)
        side = f"{book['luci'][0]['durata_lati']:.1f}"
        self.assertTrue(any(side in t for t in texts))

    def test_legend_reports_target_values(self):
        drawing = df.build_drawing(computed())
        texts = [t['text'] for t in drawing['items'] if t['kind'] == 'text']
        title = [t for t in texts if 'SAGOMA OBIETTIVO' in t]
        self.assertTrue(title)
        row = [t for t in texts if t.startswith('1. Scarico')]
        self.assertTrue(row)
        self.assertIn('200', row[0])
        self.assertIn('corda 25.0 mm', row[0])
        second = [t for t in texts if 'area' in t and 'scarico' in t]
        self.assertTrue(second)
        self.assertFalse(any('SCAVARE' in t or 'AGGIUNGERE' in t or 'TENERE' in t for t in texts))
        self.assertTrue(any('stampare al 100%' in t for t in texts))


    def test_asymmetric_legend_reports_sides_and_shifts(self):
        raw = project()
        raw['luci'] = [dict(raw['luci'][0])]
        raw['luci'][0].update(asimmetrica=True, spostamento_sup=3.0,
                              spostamento_inf=-2.0)
        book = df.compute_project(raw)
        port = book['luci'][0]
        drawing = df.build_drawing(book)
        texts = [t['text'] for t in drawing['items'] if t['kind'] == 'text']
        joined = ' '.join(texts)
        self.assertIn(f"SX {port['durata_sx']:.1f}", joined)
        self.assertIn(f"DX {port['durata_dx']:.1f}", joined)
        self.assertIn('50.0% Ø', joined)
        self.assertIn('corda sup. spostata +3.0 mm', joined)
        self.assertIn('base spostata -2.0 mm', joined)
        self.assertIn('Luci con lati indipendenti', joined)
        self.assertNotIn('rampa', joined.lower())


def _pdf_open(path):
    try:
        import pymupdf
        return pymupdf.open(path)
    except ImportError:
        import fitz
        return fitz.open(path)


def _pdf_line_lengths(page):
    lengths = []
    for path in page.get_drawings():
        for item in path['items']:
            if item[0] == 'l':
                p1, p2 = item[1], item[2]
                lengths.append(math.hypot(p2.x - p1.x, p2.y - p1.y))
    return lengths


class PdfTests(unittest.TestCase):
    def test_example_fits_one_landscape_page_at_scale(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'fasature.pdf')
            df.export_pdf(project(), path)
            self.assertGreater(os.path.getsize(path), 2000)
            doc = _pdf_open(path)
            self.assertEqual(len(doc), 1)
            page = doc[0]
            self.assertAlmostEqual(page.rect.width, 841.89, delta=0.5)
            self.assertAlmostEqual(page.rect.height, 595.28, delta=0.5)
            text = page.get_text()
            self.assertIn('foglio 1/1', text)
            self.assertIn('50 mm', text)
            self.assertIn('SAGOMA OBIETTIVO', text)
            self.assertIn('1. Scarico', text)
            self.assertNotIn('SCAVARE', text)
            lengths = _pdf_line_lengths(page)
            self.assertTrue(any(abs(length - 50 * df.MM) < 0.2 for length in lengths))
            strip_width = math.pi * BORE * df.MM
            self.assertTrue(any(abs(length - strip_width) < 0.2 for length in lengths))
            doc.close()

    def test_wide_cylinder_is_tiled_in_columns(self):
        raw = project()
        raw['cilindro'] = dict(alesaggio=100.0, corsa=60.0, biella=120.0, piano_cielo=0.8)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'large.pdf')
            df.export_pdf(raw, path)
            doc = _pdf_open(path)
            self.assertEqual(len(doc), 2)
            for index, page in enumerate(doc, start=1):
                text = page.get_text()
                self.assertIn(f'foglio {index}/2', text)
                self.assertIn('colonna', text)
                self.assertIn('50 mm', text)
                self.assertTrue(any(abs(length - 50 * df.MM) < 0.2
                                    for length in _pdf_line_lengths(page)))
            doc.close()

    def test_tall_drawing_is_tiled_in_rows(self):
        raw = project()
        base = dict(raw['luci'][0])
        raw['luci'] = []
        for index in range(20):
            item = dict(base)
            item['nome'] = f'Luce {index + 1:02d}'
            raw['luci'].append(item)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'tall.pdf')
            df.export_pdf(raw, path)
            doc = _pdf_open(path)
            try:
                pages = len(doc)
                self.assertGreaterEqual(pages, 2)
                texts = [page.get_text() for page in doc]
                self.assertIn(f'riga 1/{pages}', texts[0])
                self.assertIn(f'riga {pages}/{pages}', texts[-1])
                for text in texts:
                    self.assertIn('colonna 1/1', text)
                for page in doc:
                    self.assertIn('50 mm', page.get_text())
                    self.assertTrue(any(abs(length - 50 * df.MM) < 0.2
                                        for length in _pdf_line_lengths(page)))
            finally:
                doc.close()


class DxfTests(unittest.TestCase):
    def test_target_outlines_only_and_millimetres(self):
        import ezdxf
        raw = project()
        raw['luci'][0].update(finestre=2, traversino=4, tetto='arco', sagitta=1.5,
                              raggio_sup=0.0, raggio_inf=2.0)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'fasature.dxf')
            df.export_dxf(raw, path)
            doc = ezdxf.readfile(path)
            self.assertEqual(doc.header['$INSUNITS'], 4)
            layers = {layer.dxf.name for layer in doc.layers}
            self.assertTrue({'TAGLIO', 'RIFERIMENTO', 'TESTO'} <= layers)
            self.assertFalse({'SCARTO', 'AGGIUNGERE', 'TENERE'} & layers)
            msp = doc.modelspace()
            polylines = list(msp.query('LWPOLYLINE'))
            cut = [p for p in polylines if p.dxf.layer == 'TAGLIO']
            self.assertEqual(len(cut), 4)
            self.assertTrue(all(len(p) >= 200 for p in cut))
            texts = [t.dxf.text for t in msp.query('TEXT')]
            joined = ' '.join(texts).lower()
            self.assertTrue(any(t.startswith('1. Scarico') for t in texts))
            self.assertIn('traversino 4', joined)
            self.assertTrue(any('SAGOMA OBIETTIVO' in t for t in texts))
            self.assertTrue(all(line.dxf.start.y <= 0 for line in msp.query('LINE')))
            doc.close() if hasattr(doc, 'close') else None


if __name__ == '__main__':
    unittest.main(verbosity=2)


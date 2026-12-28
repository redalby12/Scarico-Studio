import unittest

import master as M
from test_master import calculate, TPR77


class NumericDomainTests(unittest.TestCase):
    def test_nonfinite_inputs_are_rejected(self):
        for key in ('cc', 'stroke', 'rod_len', 'ex_dur', 'tr_dur', 'ex_area',
                    'flange_d', 'int_duct', 'target_rpm', 'egt_meas', 'egt_meas2', 'egt_meas2_pos'):
            for value in ('nan', 'inf', '-inf'):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(M.InputError):
                        calculate(**dict(TPR77, **{key: value}))

    def test_impossible_rod_and_timing_are_rejected(self):
        for values in (dict(rod_len=30), dict(rod_len=19.6), dict(tr_dur=194),
                       dict(ex_dur=100, tr_dur=128), dict(cc=0), dict(flange_d=0),
                       dict(target_rpm=0)):
            with self.subTest(values=values):
                with self.assertRaises(M.InputError):
                    calculate(**dict(TPR77, **values))

    def test_incomplete_probe_pair_is_rejected_not_silently_defaulted(self):
        for values in (dict(egt_meas2=400), dict(egt_meas2_pos=200),
                       dict(egt_meas=700, egt_meas2_pos=200)):
            with self.subTest(values=values):
                with self.assertRaisesRegex(M.InputError, 'sonda'):
                    calculate(**TPR77, **values)

    def test_second_probe_without_position_defaults_to_the_stinger_start(self):
        data = calculate(**TPR77, egt_meas=700, egt_meas2=400)
        self.assertTrue(data['derived']['heat_calibrated'])
        self.assertGreater(data['derived']['heat_mult'], 0.0)

    def test_zero_probe_distance_is_rejected_before_division(self):
        with self.assertRaises(M.InputError):
            calculate(**TPR77, egt_meas=700, egt_meas2=400, egt_meas2_pos=0)

    def test_probe_beyond_finished_pipe_is_rejected(self):
        with self.assertRaisesRegex(M.InputError, 'sonda'):
            calculate(**TPR77, egt_meas=700, egt_meas2=400, egt_meas2_pos=2000)

    def test_internal_duct_is_measured_from_the_port_top(self):
        # v9: il condotto inserito parte dal bordo alto della luce, non dal cielo del pistone
        data = calculate(**TPR77)
        d = data['derived']
        self.assertAlmostEqual(d['port_height'], 19.732494, delta=1e-6)
        self.assertAlmostEqual(d['leg_piston'], d['port_height'] + 40, places=6)

    def test_impossible_geometry_is_rejected_not_exported_as_steep_cones(self):
        q = (500 / 77) ** (1 / 3)
        with self.assertRaisesRegex(M.InputError, 'accordata'):
            calculate(cc=500, stroke=39.2 * q, rod_len=85 * q, ex_dur=194, tr_dur=128,
                      ex_area=690 * q * q, flange_d=28 * q, int_duct=40 * q, target_rpm=12500)

    def test_decimal_comma_has_same_numeric_result(self):
        data = calculate(**dict(TPR77, stroke='39,2'))
        self.assertAlmostEqual(data['derived']['bore'], 50.01006102, places=6)

    def test_temperature_outside_the_input_range_is_rejected(self):
        for temp in (-273.15, -10, 1500):
            with self.subTest(temp=temp):
                with self.assertRaises(M.InputError):
                    calculate(**TPR77, egt_meas=temp)

    def test_higher_measured_egt_gives_a_longer_hotter_pipe(self):
        cold = calculate(**TPR77, egt_meas=500)['derived']
        hot = calculate(**TPR77, egt_meas=800)['derived']
        self.assertLess(cold['a_mean'], hot['a_mean'])
        self.assertLess(cold['l_tuned'], hot['l_tuned'])

    def test_unknown_parameters_are_not_silently_accepted(self):
        with self.assertRaisesRegex(M.InputError, 'ex_arrea'):
            calculate(**TPR77, ex_arrea=690)

    def test_missing_engine_measurements_do_not_use_example_defaults(self):
        for key in TPR77:
            with self.subTest(key=key):
                parameters = dict(TPR77)
                del parameters[key]
                with self.assertRaises(M.InputError):
                    M.compute_exhaust(parameters)

    def test_never_issued_version_is_rejected_by_the_migration(self):
        with self.assertRaisesRegex(M.InputError, 'non supportata'):
            M.upgrade_params(dict(TPR77), version=7)

    def test_legacy_typo_is_not_discarded_as_a_retired_parameter(self):
        with self.assertRaisesRegex(M.InputError, 'ex_arrea'):
            M.upgrade_params(dict(TPR77, ex_arrea=910), version=5)

    def test_retired_overrides_are_dropped_and_engine_measurements_kept(self):
        params = M.upgrade_params(dict(TPR77, belly_d=999, calib=30), version=5)
        self.assertNotIn('belly_d', params)
        self.assertNotIn('calib', params)
        data = M.compute_exhaust(params)
        self.assertNotIn('belly_d', data['parameters'])
        self.assertEqual(data['parameters']['int_duct'], 40.0)
        # il condotto legacy (bordo luce -> flangia) non viene toccato: nessuna conversione forzata
        self.assertAlmostEqual(data['derived']['leg_piston'], data['derived']['port_height'] + 40, places=6)


if __name__ == '__main__':
    unittest.main(verbosity=2)

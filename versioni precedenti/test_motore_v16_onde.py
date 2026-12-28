"""Test del motore v16 a onde: formule, area-tempo, geometria e contratto dati."""
import json
import unittest

import master_v13_chiarezza_quote as base
import motore_v16_onde as motore

BASE = dict(motore.DEFAULTS)


def case(**over):
    params = dict(BASE)
    params.update({key: str(value) for key, value in over.items()})
    return params


def pista72(**over):
    values = dict(cc=72, stroke=39, rod_len=80, ex_dur=196, tr_dur=130, ex_area=690,
                  target_rpm=12000, flange_d=32, int_duct=35)
    values.update(over)
    return case(**values)


class TunedLengthTests(unittest.TestCase):
    def test_formula_uses_effective_wave_speed(self):
        data = motore.compute_exhaust(pista72())
        d = data["derived"]
        expected = 196 * d["a_mean"] * 1000.0 / (12.0 * 12000.0)
        self.assertAlmostEqual(data["results"]["tuned_length_theory"], expected, places=6)
        self.assertAlmostEqual(d["l_tuned"], expected, places=6)

    def test_calibration_scales_length(self):
        plain = motore.compute_exhaust(pista72())
        tuned = motore.compute_exhaust(pista72(calib=6))
        ratio = tuned["derived"]["l_tuned"] / plain["derived"]["l_tuned"]
        self.assertAlmostEqual(ratio, 1.06, places=6)

    def test_temperature_and_sound_speed(self):
        data = motore.compute_exhaust(pista72())
        d = data["derived"]
        self.assertAlmostEqual(d["egt_auto"], 580.0, places=6)
        self.assertAlmostEqual(d["t_wave_c"], 490.0, places=6)
        a_gas = (motore.GAMMA_GAS * motore.R_GAS * (d["t_wave_c"] + 273.15)) ** 0.5
        self.assertAlmostEqual(d["a_gas"], a_gas, places=6)
        self.assertAlmostEqual(d["a_mean"], a_gas * (1.0 - motore.WAVE_FRICTION), places=6)
        self.assertLess(d["a_mean"], a_gas)

    def test_egt_measurement_overrides_preset(self):
        data = motore.compute_exhaust(pista72(egt_meas=620))
        d = data["derived"]
        self.assertFalse(d["egt_estimated"])
        self.assertAlmostEqual(d["egt_auto"], 620.0, places=6)
        self.assertAlmostEqual(d["egt"], 640.0, places=6)
        self.assertAlmostEqual(d["t_wave_c"], 530.0, places=6)

    def test_second_probe_calibrates_cooling(self):
        data = motore.compute_exhaust(pista72(egt_meas=600, egt_meas2=450,
                                              egt_meas2_pos=500))
        d = data["derived"]
        self.assertTrue(d["heat_calibrated"])
        self.assertLess(d["egt_stinger"], d["egt"])
        self.assertGreater(d["egt_stinger"], 20.0)


class FlangeTests(unittest.TestCase):
    def test_ideal_flange_formula(self):
        data = motore.compute_exhaust(pista72())
        d = data["derived"]
        expected = 20.0 * (72.0 * 12000.0 / 450000.0) ** 0.5
        self.assertAlmostEqual(d["header_ideal_d"], expected, places=6)
        self.assertAlmostEqual(d["header_ideal_ratio"], 32.0 / expected, places=6)
        self.assertAlmostEqual(data["results"]["flange_ideal_diameter"], expected, places=6)

    def test_flange_warning_when_far_from_ideal(self):
        wide = motore.compute_exhaust(pista72(flange_d=40))
        texts = [text for _, text in wide["warnings"]]
        self.assertTrue(any("\u00d8 flangia 40.0 mm vs ideale" in text for text in texts))
        narrow = motore.compute_exhaust(pista72(flange_d=28))
        texts = [text for _, text in narrow["warnings"]]
        self.assertFalse(any("vs ideale" in text for text in texts))

    def test_header_auto_scales_with_flange(self):
        small = motore.compute_exhaust(pista72(flange_d=26))
        big = motore.compute_exhaust(pista72(flange_d=36))
        self.assertGreater(big["derived"]["header_ext"], small["derived"]["header_ext"])
        self.assertTrue(small["derived"]["header_auto"])
        self.assertTrue(big["derived"]["header_auto"])


class TimeAreaTests(unittest.TestCase):
    def test_known_values(self):
        data = motore.compute_exhaust(pista72())
        d = data["derived"]
        self.assertAlmostEqual(d["ta_ex"], 1.700e-4, delta=2.0e-6)
        self.assertAlmostEqual(d["ta_bd"], 1.214e-5, delta=2.0e-7)
        self.assertAlmostEqual(d["ta_tr"], 8.260e-5, delta=1.0e-6)
        self.assertAlmostEqual(d["ta_tr_target"], 0.5 * d["ta_ex_target"], places=12)

    def test_time_area_falls_with_rpm(self):
        low = motore.compute_exhaust(pista72(target_rpm=12000))
        high = motore.compute_exhaust(pista72(target_rpm=14000))
        ratio = high["derived"]["ta_ex"] / low["derived"]["ta_ex"]
        self.assertAlmostEqual(ratio, 12000.0 / 14000.0, delta=0.02)

    def test_blowdown_area_increases_with_blowdown(self):
        short = motore.compute_exhaust(pista72(tr_dur=120))
        long = motore.compute_exhaust(pista72(tr_dur=140))
        self.assertAlmostEqual(short["derived"]["blowdown"], 38.0, places=6)
        self.assertAlmostEqual(long["derived"]["blowdown"], 28.0, places=6)
        self.assertGreater(short["derived"]["ta_bd"], long["derived"]["ta_bd"])

    def test_transfer_must_be_shorter_than_exhaust(self):
        with self.assertRaises(base.InputError):
            motore.compute_exhaust(pista72(tr_dur=196))

    def test_short_rod_rejected(self):
        with self.assertRaises(base.InputError):
            motore.compute_exhaust(pista72(stroke=80, rod_len=70))


class GeometryTests(unittest.TestCase):
    def test_section_contract(self):
        data = motore.compute_exhaust(pista72())
        names = [section["name"] for section in data["sections"]]
        self.assertEqual(names, list(base.DEFAULT_TARGET_LEN))
        for previous, section in zip(data["sections"], data["sections"][1:]):
            self.assertAlmostEqual(previous["d2"], section["d1"], places=9)
        for section in data["sections"]:
            self.assertGreater(section["len"], 0.0)
            self.assertIn("angle", section)
            self.assertGreater(section["sound_speed"], 0.0)

    def test_profile_starts_at_piston_and_is_monotonic(self):
        data = motore.compute_exhaust(pista72())
        profile = data["profile"]
        self.assertGreater(len(profile), 50)
        self.assertAlmostEqual(profile[0][0], 0.0, places=6)
        for previous, point in zip(profile, profile[1:]):
            self.assertGreater(point[0], previous[0])
        self.assertAlmostEqual(profile[0][1], data["derived"]["d_port_eq"], delta=0.005)

    def test_mode_lengths_and_belly_order(self):
        strada = motore.compute_exhaust(case(
            cc=72, stroke=39, rod_len=80, ex_dur=196, tr_dur=130, ex_area=690,
            flange_d=32, int_duct=35, mode="Strada Sportiva", target_rpm=10000))
        pista = motore.compute_exhaust(pista72())
        drag = motore.compute_exhaust(case(
            cc=72, stroke=39, rod_len=80, ex_dur=196, tr_dur=130, ex_area=690,
            flange_d=32, int_duct=35, mode="Pista Extreme / Drag", target_rpm=14000))
        l_strada = strada["derived"]["l_tuned"]
        l_pista = pista["derived"]["l_tuned"]
        l_drag = drag["derived"]["l_tuned"]
        self.assertGreater(l_strada, l_pista)
        self.assertGreater(l_pista, l_drag)
        self.assertGreater(drag["derived"]["belly_d"], pista["derived"]["belly_d"])
        self.assertGreater(pista["derived"]["belly_d"], strada["derived"]["belly_d"])

    def test_extreme_with_large_belly_reduces_diameter(self):
        data = motore.compute_exhaust(case(
            cc=250, stroke=66, rod_len=125, ex_dur=198, tr_dur=134, ex_area=2400,
            flange_d=46, int_duct=50, mode="Pista Extreme / Drag",
            target_rpm=14500))
        d = data["derived"]
        expected_belly = d["d_port_eq"] * 3.25
        self.assertLess(d["belly_d"], expected_belly)
        self.assertLessEqual(d["diff_angle"], motore.MAX_DIFF_ANGLE + 1e-9)
        self.assertTrue(any("Pancia ridotta" in text for _, text in data["warnings"]))
        self.assertGreaterEqual(d["belly_len"], 40.0)

    def test_manual_geometry_overrides(self):
        data = motore.compute_exhaust(pista72(
            hdr_angle=1.5, belly_d=70, baffle_angle=9, belly_len=100, stinger_len=200))
        d = data["derived"]
        self.assertAlmostEqual(d["header_angle"], 1.5, places=9)
        self.assertAlmostEqual(d["belly_d"], 70.0, places=9)
        self.assertAlmostEqual(d["baffle_angle"], 9.0, places=9)
        self.assertAlmostEqual(d["belly_len"], 100.0, places=9)
        self.assertAlmostEqual(d["stinger_len"], 200.0, places=9)

    def test_manual_header_from_piston(self):
        data = motore.compute_exhaust(pista72(hdr_len=160))
        d = data["derived"]
        self.assertAlmostEqual(d["header_len"], 160.0 - d["leg_piston"], places=6)
        with self.assertRaises(base.InputError):
            motore.compute_exhaust(pista72(hdr_len=70))


class StingerTests(unittest.TestCase):
    def test_stinger_independent_of_flange(self):
        small = motore.compute_exhaust(pista72(flange_d=24))
        big = motore.compute_exhaust(pista72(flange_d=32))
        self.assertAlmostEqual(small["derived"]["stinger_d"],
                               big["derived"]["stinger_d"], delta=0.2)
        self.assertAlmostEqual(small["derived"]["pipe_dp"], 0.115, delta=0.004)
        self.assertAlmostEqual(big["derived"]["pipe_dp"], 0.115, delta=0.004)

    def test_manual_stinger_is_sovereign(self):
        data = motore.compute_exhaust(pista72(stinger_d=22, pipe_dp=0.20))
        d = data["derived"]
        self.assertAlmostEqual(d["stinger_d"], 22.0, places=9)
        self.assertFalse(d["stinger_auto"])
        self.assertIsNone(d["pipe_dp_target"])
        self.assertNotAlmostEqual(d["pipe_dp"], 0.20, places=3)

    def test_auto_parameters_stay_blank(self):
        data = motore.compute_exhaust(pista72())
        parameters = data["parameters"]
        for key in ("hdr_len", "hdr_angle", "belly_d", "belly_len", "pipe_dp",
                    "stinger_d", "stinger_len", "baffle_angle"):
            self.assertEqual(parameters[key], "", key)
        self.assertTrue(data["derived"]["stinger_auto"])
        self.assertTrue(data["derived"]["belly_auto"])


class BandAndDataTests(unittest.TestCase):
    def test_band_matches_tuned_length(self):
        data = motore.compute_exhaust(pista72())
        band = data["derived"]["band"]
        self.assertAlmostEqual(band["rpm_peak"], 12000.0, places=6)
        self.assertLess(band["rpm_lo"], band["rpm_peak"])
        self.assertGreater(band["rpm_hi"], band["rpm_peak"])
        self.assertGreater(len(band["rows"]), 5)
        row = band["rows"][0]
        for key in ("rpm", "factor", "suction_start", "suction_end", "plug_start",
                    "plug_mid", "plug_end", "index", "suction_ok"):
            self.assertIn(key, row)
        timing = data["timing"]
        self.assertAlmostEqual(timing["plug_mid"], 196.0, delta=0.1)
        self.assertLess(timing["suction_start"], timing["suction_end"])

    def test_json_and_report_contract(self):
        data = motore.compute_exhaust(pista72())
        text = json.dumps(data, ensure_ascii=False, allow_nan=False)
        self.assertIn("v16_onde", text)
        report = motore.format_report(data)
        self.assertIn("MOTORE A ONDE v16", report)
        self.assertIn("Area-tempo scarico", report)
        for key in ("volume_l", "volume_total_l", "total_len", "l_tuned", "l_build",
                    "belly_d", "stinger_d", "pipe_dp", "d_port_eq", "a_mean",
                    "egt", "egt_stinger", "header_len", "belly_len", "diff_angle"):
            self.assertIn(key, data["derived"])

    def test_recalculate_project_roundtrip(self):
        data = motore.compute_exhaust(pista72())
        original = base.compute_exhaust
        base.compute_exhaust = motore.compute_exhaust
        try:
            rebuilt = base.recalculate_project(json.loads(json.dumps(data)))
        finally:
            base.compute_exhaust = original
        self.assertEqual([s["name"] for s in rebuilt["sections"]],
                         [s["name"] for s in data["sections"]])
        self.assertEqual(len(rebuilt["sections"]), 8)

    def test_report_survives_all_modes(self):
        for mode, rpm in (("Strada Sportiva", 9500), ("Pista / Racing", 12000),
                          ("Pista Extreme / Drag", 14000)):
            data = motore.compute_exhaust(pista72(mode=mode, target_rpm=rpm))
            self.assertIn("CASCATA FISICA", motore.format_report(data))

    def test_squish_warning(self):
        data = motore.compute_exhaust(pista72(squish=0.3))
        self.assertTrue(any("Squish 0.30 mm" in text for _, text in data["warnings"]))


if __name__ == "__main__":
    unittest.main()

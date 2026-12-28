"""Test per motore_v18_avanzato. Solo unittest stdlib."""
import json
import math
import os
import tempfile
import unittest

import motore_v18_avanzato as m


class SkeletonTests(unittest.TestCase):
    def test_presets_present(self):
        self.assertEqual(set(m.PRESETS), {"TROFEO_PISTA", "STRADA_SPORTIVA", "COPPIA_MEDI"})

    def test_preset_monotonic_belly(self):
        t, s, c = (m.PRESETS[k] for k in ("TROFEO_PISTA", "STRADA_SPORTIVA", "COPPIA_MEDI"))
        self.assertGreater(t.k_belly, s.k_belly)
        self.assertGreater(s.k_belly, c.k_belly)
        self.assertLess(t.hdr_mult, s.hdr_mult)
        self.assertLess(s.hdr_mult, c.hdr_mult)
        self.assertLess(t.belly_frac, s.belly_frac)
        self.assertLess(s.belly_frac, c.belly_frac)

    def test_num_comma_and_range(self):
        self.assertEqual(m._num("32,5", "x", 0, 100), 32.5)
        with self.assertRaises(m.InputError):
            m._num("200", "x", 0, 100)
        with self.assertRaises(m.InputError):
            m._num("abc", "x", 0, 100)


class PhysicsTests(unittest.TestCase):
    def test_diffuser_cap(self):
        for mean in (2.0, 3.5, 5.0, 5.5):
            ang = m.diffuser_stage_angles(mean)
            self.assertLessEqual(max(ang), m.MAX_STAGE_ANGLE + 1e-9)

    def test_diffuser_mean_preserved(self):
        mean = 4.0
        ang = m.diffuser_stage_angles(mean)
        w = sum(f * math.tan(math.radians(a)) for f, a in zip(m.STAGE_FRAC, ang))
        self.assertAlmostEqual(w, math.tan(math.radians(mean)), places=6)

    def test_wave_roundtrip(self):
        lt = m.lunghezza_accordata(200, 12500, 560)
        rpm = 200 * m.em.sound_speed(560 + 273.15 - 90) * (1 - 0.04) * 1000 / (12 * lt)
        self.assertAlmostEqual(rpm, 12500, delta=1)

    def test_orifice_raises_above_5bar(self):
        with self.assertRaises(m.InputError):
            m.orifice_dp(10.0, 700, 1e-6)

    def test_stinger_area_positive(self):
        a = m.stinger_effective_area(20, 240, 0.02, 700)
        self.assertGreater(a, 0)


class FasatureTests(unittest.TestCase):
    def test_bridge_example(self):
        inp = m.InputMotore()
        inp.fasature_path = ""
        d = m.dati_fasature(inp)
        self.assertAlmostEqual(d["ed"], 200.0)

    def test_bridge_from_project(self):
        proj = m.fas.example_project()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(proj, fh)
            path = fh.name
        try:
            inp = m.InputMotore(fasature_path=path)
            d = m.dati_fasature(inp)
            self.assertAlmostEqual(d["ed"], 200.0, delta=0.5)
            self.assertAlmostEqual(d["ex_area"], 505.7, delta=1.0)
            self.assertIsNotNone(d["law_ex"])
        finally:
            os.unlink(path)

    def test_area_tempo_positive(self):
        proj = m.fas.compute_project(m.fas.example_project())
        ex = next(p for p in proj["luci"] if p["tipo"] == "scarico")
        law = m.fas.opening_law(ex, proj["cilindro"])
        ta = m.area_tempo(law, 80, 280, 12500, 77)
        self.assertGreater(ta, 0)


class ChainTests(unittest.TestCase):
    def _calc(self, **kw):
        return m.calcola(m.InputMotore(**kw))

    def test_all_stages_under_cap(self):
        for cc in (50, 77, 125, 250):
            for name in m.PRESETS:
                r = self._calc(cc=cc, preset=name, flange_d=32)
                for s in r.sezioni:
                    if s.nome.startswith("Diffusore"):
                        self.assertLessEqual(s.angolo_lato_deg, 5.5 + 1e-6)

    def test_k_belly_ratio(self):
        r = self._calc(cc=77, preset="STRADA_SPORTIVA", flange_d=32)
        self.assertAlmostEqual(r.totali["belly_d_mm"], 2.8 * 32, delta=0.5)

    def test_stinger_dp_near_target(self):
        r = self._calc(cc=77, preset="TROFEO_PISTA")
        self.assertAlmostEqual(r.checks["dp_bar"], 0.12, delta=0.01)

    def test_belly_reduced_warning(self):
        r = self._calc(cc=77, preset="TROFEO_PISTA", rpm=14000)
        self.assertTrue(any("pancia" in w.lower() for w in r.warnings))

    def test_manual_belly_impossible_raises(self):
        with self.assertRaises(m.InputError):
            self._calc(cc=77, preset="TROFEO_PISTA", rpm=14000,
                       overrides={"belly_d": 120})

    def test_section_continuity(self):
        r = self._calc(cc=77)
        for a, b in zip(r.sezioni, r.sezioni[1:]):
            self.assertAlmostEqual(a.d_out_mm, b.d_in_mm, places=4)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.res = m.calcola(m.InputMotore())

    def test_json_roundtrip(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as fh:
            p = fh.name
        try:
            m.export_json(self.res, p)
            d = json.load(open(p, encoding="utf-8"))
            self.assertEqual(d["versione"], 18)
            self.assertEqual(len(d["sezioni"]), len(self.res.sezioni))
        finally:
            os.unlink(p)

    def test_txt_labels(self):
        txt = m.export_txt(self.res, None)
        for lab in ("[VINCOLO]", "[STIMA]", "[CORRELAZIONE]"):
            self.assertIn(lab, txt)

    def test_csv_separator(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as fh:
            p = fh.name
        try:
            m.export_csv(self.res, p)
            raw = open(p, encoding="utf-8-sig").read()
            self.assertIn(";", raw)
            self.assertIn(",", raw)
        finally:
            os.unlink(p)


class CliTests(unittest.TestCase):
    def test_calc_json(self):
        import subprocess
        import sys
        r = subprocess.run([sys.executable, m.__file__, "--calc", "--cc", "77",
                            "--preset", "TROFEO_PISTA", "--json"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        d = json.loads(r.stdout)
        self.assertEqual(d["versione"], 18)

    def test_bad_preset_exit2(self):
        import subprocess
        import sys
        r = subprocess.run([sys.executable, m.__file__, "--calc", "--preset", "NO"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class GuiTests(unittest.TestCase):
    def test_smoke(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception:
            self.skipTest("no display")
        try:
            app = m.AppV18(root)
            app.compute()
            app.draw_profile()
            root.update()
        finally:
            root.destroy()


class ScalabilityTests(unittest.TestCase):
    def _calc(self, **kw):
        return m.calcola(m.InputMotore(**kw))

    def test_scale_factor_unity_at_ref(self):
        self.assertEqual(m.scala_cilindrata(77), 1.0)
        self.assertGreater(m.scala_cilindrata(500), 1.0)
        self.assertLess(m.scala_cilindrata(50), 1.0)

    def test_header_absolute_ceiling_scaled(self):
        r = self._calc(cc=500, preset="TROFEO_PISTA", flange_d=60, rpm=6000)
        self.assertGreater(r.sezioni[0].len_mm, 160.0)

    def test_stinger_ceiling_scaled(self):
        r = self._calc(cc=2000, preset="TROFEO_PISTA", flange_d=150, rpm=6000)
        self.assertGreater(r.totali["stinger_d_mm"], 60.0)

    def test_large_cc_no_feasibility_error(self):
        for cc, fl in ((750, 100), (1000, 115)):
            r = self._calc(cc=cc, preset="TROFEO_PISTA", flange_d=fl)
            for a, b in zip(r.sezioni, r.sezioni[1:]):
                self.assertAlmostEqual(a.d_out_mm, b.d_in_mm, places=4)
            for sez in r.sezioni:
                if sez.nome.startswith("Diffusore"):
                    self.assertLessEqual(sez.angolo_lato_deg, 5.5 + 1e-6)

    def test_manual_belly_still_raises_large_cc(self):
        with self.assertRaises(m.InputError):
            self._calc(cc=750, preset="TROFEO_PISTA", flange_d=100,
                       overrides={"belly_d": 300})

    def test_coherence_warn_only(self):
        r = self._calc(cc=500, preset="TROFEO_PISTA", flange_d=32)
        self.assertTrue(any("incoerente" in w.lower() for w in r.warnings))

    def test_no_coherence_warn_at_sweetspot(self):
        for cc in (50, 77, 125):
            r = self._calc(cc=cc, preset="TROFEO_PISTA", flange_d=32)
            self.assertFalse(any("incoerente" in w.lower() for w in r.warnings),
                             msg=f"Coerenza non deve avvisare a {cc} cc")

    def test_suggested_rpm_outside_band_only(self):
        r = self._calc(cc=500, preset="TROFEO_PISTA", flange_d=100)
        self.assertTrue(any("accord" in w.lower() and "rpm" in w.lower()
                            for w in r.warnings))
        r77 = self._calc(cc=77, preset="TROFEO_PISTA", flange_d=32)
        self.assertFalse(any("accord" in w.lower() and "rpm" in w.lower()
                             for w in r77.warnings))


class LevaPistaTests(unittest.TestCase):
    ROTAX = dict(cc=124.8, preset="TROFEO_PISTA", flange_d=36,
                 ex_dur=192, tr_dur=124, ex_area=1000)

    def _calc(self, **kw):
        return m.calcola(m.InputMotore(**kw))

    def test_rotax_blend_preserves_diameter(self):
        r = self._calc(**self.ROTAX)
        self.assertGreater(r.totali["belly_d_mm"], 100.0)
        self.assertLessEqual(r.totali["belly_d_mm"], 111.6 + 1e-6)
        self.assertLess(r.totali["belly_len_mm"], 100.0)
        self.assertTrue(any("leva pista" in w.lower() for w in r.warnings))
        angs = [s.angolo_lato_deg for s in r.sezioni if s.nome.startswith("Diffusore")]
        self.assertLessEqual(max(angs), 5.5 + 1e-6)
        for a, b in zip(r.sezioni, r.sezioni[1:]):
            self.assertAlmostEqual(a.d_out_mm, b.d_in_mm, places=4)

    def test_small_trim_stays_historical(self):
        for cc in (50, 77):
            r = self._calc(cc=cc, preset="TROFEO_PISTA", flange_d=32)
            self.assertFalse(any("leva pista" in w.lower() for w in r.warnings))
            self.assertLess(r.totali["belly_d_mm"], 99.2)

    def test_street_severe_keeps_diameter_cut(self):
        r = self._calc(cc=500, preset="STRADA_SPORTIVA", flange_d=80)
        self.assertFalse(any("leva pista" in w.lower() for w in r.warnings))
        self.assertGreater(r.totali["belly_len_mm"], 150.0)
        self.assertLess(r.totali["belly_d_mm"], 2.8 * 80)

    def test_blend_respects_floor_and_cap(self):
        for kw in (self.ROTAX, dict(cc=500, preset="TROFEO_PISTA", flange_d=80)):
            r = self._calc(**kw)
            s = m.scala_cilindrata(kw["cc"])
            self.assertGreaterEqual(r.totali["belly_len_mm"], 40 * s - 1e-6)
            self.assertGreaterEqual(r.totali["belly_d_mm"], 20 * s - 1e-6)
            angs = [s_.angolo_lato_deg for s_ in r.sezioni
                    if s_.nome.startswith("Diffusore")]
            self.assertLessEqual(max(angs), 5.5 + 1e-6)


class GoldenMasterTests(unittest.TestCase):
    def test_sweetspot_byte_identical(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "golden_sweetspot_v18.json"), encoding="utf-8") as fh:
            golden = json.load(fh)
        self.assertEqual(len(golden), 9)
        for key, expected in golden.items():
            cc_s, preset = key.split("_", 1)
            res = m.calcola(m.InputMotore(cc=int(cc_s), preset=preset, flange_d=32))
            actual = json.dumps(res.to_dict(), sort_keys=True, ensure_ascii=False)
            self.assertEqual(actual, json.dumps(expected, sort_keys=True, ensure_ascii=False),
                             msg=f"Regressione sweet spot: {key}")


if __name__ == "__main__":
    unittest.main()
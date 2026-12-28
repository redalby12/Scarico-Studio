"""Test del motore a cascata della scheda 1 (interfaccia_scheda1.py)."""
import math
import unittest

import diagramma_fasature as fas
import interfaccia_scheda1 as ui


def params(**over):
    p = {spec.key: spec.default for spec in ui.PARAM_SPECS}
    p.update({k: str(v) for k, v in over.items()})
    return p


def map77(**over):
    return ui.build_map_from_params(params(**over))


class CascadeTests(unittest.TestCase):
    def test_map_seed_is_valid(self):
        book = fas.compute_project(map77())
        kinds = [p["tipo"] for p in book["luci"]]
        self.assertEqual(kinds.count("scarico"), 1)
        self.assertEqual(kinds.count("travaso"), 2)

    def test_map_is_mandatory(self):
        with self.assertRaises(ui.InputError):
            ui.compute_scarico(params(), None)

    def test_map_without_exhaust_rejected(self):
        m = map77()
        m["luci"] = [p for p in m["luci"] if p["tipo"] != "scarico"]
        with self.assertRaises(ui.InputError):
            ui.compute_scarico(params(), m)

    def test_tuned_length_formula(self):
        d = ui.compute_scarico(params(target_rpm=12000), map77())
        r = d["results"]
        expected = d["timing"]["ex"]["durata_max"] * r["wave_speed"] * 1000.0 / (12.0 * 12000.0)
        self.assertAlmostEqual(r["tuned_length_theory"], expected, places=6)

    def test_build_and_total_convention(self):
        d = ui.compute_scarico(params(), map77())
        r = d["results"]
        self.assertAlmostEqual(r["tuned_length_build"],
                               r["tuned_length_theory"] - d["derived"]["leg"], places=6)
        baffle = next(s for s in d["sections"] if s["name"] == "Controcono")
        stinger = next(s for s in d["sections"] if s["name"] == "Spillo")
        self.assertAlmostEqual(r["total_length"],
                               r["tuned_length_build"] + 0.5 * baffle["len"] + stinger["len"],
                               places=6)
        self.assertLess(r["tuned_length_build"], r["tuned_length_theory"])

    def test_time_area_scales_with_rpm(self):
        a = ui.compute_scarico(params(target_rpm=10000), map77())["results"]
        b = ui.compute_scarico(params(target_rpm=20000), map77())["results"]
        self.assertAlmostEqual(a["time_area_exhaust"] / 2.0, b["time_area_exhaust"], places=9)

    def test_blowdown_from_map(self):
        d = ui.compute_scarico(params(), map77())
        ex_open = d["timing"]["ex"]["apertura"]
        tr_open = min(l["apertura"] for l in d["timing"]["tr"])
        self.assertAlmostEqual(d["results"]["blowdown_deg"], tr_open - ex_open, places=6)

    def test_precompression_drives_flow_and_pressure(self):
        low = ui.compute_scarico(params(crank_comp="Bassa / Originale (~1.25:1)"), map77())["results"]
        high = ui.compute_scarico(params(crank_comp="Alta / Spalle Piene (~1.50:1)"), map77())["results"]
        self.assertGreater(high["mdot_gs"], low["mdot_gs"])
        self.assertGreater(high["p_to_bar"], low["p_to_bar"])
        self.assertAlmostEqual(high["ccr"], 1.50, places=6)

    def test_usage_presets_change_target(self):
        street = ui.compute_scarico(params(mode="Strada Sportiva"), map77())["results"]
        drag = ui.compute_scarico(params(mode="Pista Extreme / Drag"), map77())["results"]
        self.assertEqual(street["tuned_rpm"], 10000)
        self.assertEqual(drag["tuned_rpm"], 14000)
        self.assertGreater(street["tuned_length_theory"], drag["tuned_length_theory"])
        self.assertGreater(drag["egt_flange"], street["egt_flange"])

    def test_sections_continuous(self):
        d = ui.compute_scarico(params(), map77())
        secs = d["sections"]
        for prev, nxt in zip(secs, secs[1:]):
            self.assertAlmostEqual(prev["d2"], nxt["d1"], places=6)
            self.assertAlmostEqual(prev["pos"] + prev["len"], nxt["pos"], places=6)

    def test_profile_monotonic(self):
        prof = ui.compute_scarico(params(), map77())["profile"]
        xs = [p[0] for p in prof]
        self.assertEqual(xs, sorted(xs))
        self.assertTrue(all(b > a for a, b in zip(xs, xs[1:])))

    def test_stinger_scales_with_displacement(self):
        small = ui.compute_scarico(params(cc=50, stroke=41.8, ex_area=480),
                                   ui.build_map_from_params(params(cc=50, stroke=41.8, ex_area=480)))
        big = ui.compute_scarico(params(cc=250, stroke=61.5, ex_area=2000),
                                 ui.build_map_from_params(params(cc=250, stroke=61.5, ex_area=2000)))
        self.assertGreater(big["results"]["stinger_diameter"], small["results"]["stinger_diameter"])
        self.assertGreater(big["results"]["belly_diameter"], small["results"]["belly_diameter"])

    def test_report_and_warnings_present(self):
        d = ui.compute_scarico(params(), map77())
        text = ui.format_report(d)
        self.assertIn("Time-area", text)
        self.assertIn("Sezioni", text)
        self.assertTrue(any(lvl == "warn" for lvl, _ in d["warnings"]))


if __name__ == "__main__":
    unittest.main()

import json
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exhaust_model as em
import motore_v19_perfect as v19


def base_params(**over):
    p = dict(em.DEFAULTS)
    p.update(dict(cc=77, stroke=39.2, rod_len=85, comp_ratio=13.0,
                  ex_dur=194, tr_dur=128, ex_area=690, target_rpm=12500,
                  flange_d=28, int_duct=40, mode="Pista / Racing"))
    p.update(over)
    return p


class ComputeTests(unittest.TestCase):
    def test_reference_case_computes(self):
        data = v19.compute(base_params())
        d = data["derived"]
        self.assertGreater(d["l_tuned"], 400)
        self.assertGreater(d["belly_d"], d["flange_d"] * 2)
        self.assertLess(d["stinger_d"], d["belly_d"] * 0.6)
        self.assertEqual(data["motore"]["versione"], 19)

    def test_scaling_monotonic(self):
        small = v19.compute(base_params(cc=50, stroke=40, ex_area=400,
                                        flange_d=24, target_rpm=13000))
        big = v19.compute(base_params(cc=250, stroke=60, ex_area=1600,
                                      flange_d=45, target_rpm=10000,
                                      rod_len=120))
        self.assertGreater(big["derived"]["l_tuned"], small["derived"]["l_tuned"])
        self.assertGreater(big["derived"]["belly_d"], small["derived"]["belly_d"])

    def test_sections_contiguous(self):
        data = v19.compute(base_params())
        total = sum(s["len"] for s in data["sections"])
        self.assertAlmostEqual(total, data["derived"]["total_len"], places=6)
        for s in data["sections"]:
            self.assertGreater(s["len"], 0)
            self.assertGreater(s["d2"], 0)

    def test_fasature_bridge(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "tpr77_am6_fasature.json")
        if not os.path.exists(path):
            self.skipTest("progetto fasature non presente")
        params, info = v19.fasature_to_params(path, {})
        self.assertAlmostEqual(params["ex_dur"], info["ed"])
        self.assertGreater(info["ex_area"], 0)
        self.assertAlmostEqual(params["cc"],
                               math.pi / 4 * 50.0 ** 2 * 39.2 / 1000.0,
                               places=3)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.data = v19.compute(base_params())
        self.tmp = tempfile.mkdtemp()

    def test_exports(self):
        for fn, ext in ((v19.export_json, ".json"), (v19.export_txt, ".txt"),
                        (v19.export_csv, ".csv")):
            p = os.path.join(self.tmp, "out" + ext)
            fn(self.data, p)
            self.assertTrue(os.path.getsize(p) > 0)
        if _has_ezdxf():
            p = os.path.join(self.tmp, "out.dxf")
            v19.export_dxf(self.data, p)
            self.assertTrue(os.path.getsize(p) > 0)


def _has_ezdxf():
    try:
        import ezdxf  # noqa
        return True
    except ImportError:
        return False


if __name__ == "__main__":
    unittest.main()

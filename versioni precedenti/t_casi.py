import sys, math
sys.path.insert(0, ".")
import master as M

CASES = [
    ("77 Pista (default)", {}),
    ("77 Pista hdr 6.9x", {"hdr_len": 176}),
    ("Rotax 122 Pista", dict(cc=122.0, stroke=57.0, rod_len=112.0, ex_dur=184, tr_dur=126, ex_area=900,
                             target_rpm=12000, flange_d=35.0, int_duct=40.0, mode="Pista / Racing")),
    ("Rotax 122 hdr 6.9x", dict(cc=122.0, stroke=57.0, rod_len=112.0, ex_dur=184, tr_dur=126, ex_area=900,
                                 target_rpm=12000, flange_d=35.0, int_duct=40.0, mode="Pista / Racing",
                                 hdr_len=round(6.9 * math.sqrt(4 * 900 / math.pi)))),
    ("125 Bell Strada", dict(cc=125.0, stroke=57.6, rod_len=112.0, ex_dur=196, tr_dur=128, ex_area=1134,
                             target_rpm=11000, flange_d=40.0, int_duct=45.0, mode="Strada Sportiva")),
    ("125 Bell family", dict(cc=125.0, stroke=57.6, rod_len=112.0, ex_dur=196, tr_dur=128, ex_area=1134,
                             target_rpm=11000, flange_d=40.0, int_duct=45.0, mode="Strada Sportiva",
                             belly_d=100, hdr_len=258)),
]
for label, extra in CASES:
    p = dict(M.DEFAULTS)
    p.update({k: str(v) for k, v in extra.items()})
    d = M.compute_exhaust(p)
    dv = d["derived"]
    s = {x["name"]: x for x in d["sections"]}
    dif = sum(s[k]["len"] for k in ("Header Trans", "Diffuser A", "Diffuser B", "Diffuser C"))
    print(f"{label:>20} | Lt {dv['l_tuned']:>6.1f} (da flangia {dv['l_build']:>6.1f}) | Bell {dv['l_jennings']:>6.1f} "
          f"{dv['l_tuned'] / dv['l_jennings'] - 1:>+6.2%} | colm {s['Header']['len']:>5.1f} "
          f"coef {(dv['leg_piston'] + s['Header']['len']) / dv['d_port_eq']:>4.2f} | diff {dif:>5.1f} "
          f"{dv['diff_angle']:>5.2f}\u00b0 | pancia \u00d8{dv['belly_d']:>5.1f} L{dv['belly_len']:>5.1f} "
          f"| ctcone {dv['baffle_angle']:>5.2f}\u00b0 L{dv['baffle_len']:>5.1f} | spillo \u00d8{dv['stinger_d']:>4.1f} "
          f"L{dv['stinger_len']:>5.1f} | onda {dv['a_mean']:>3.0f}")
    wn = [w for lvl, w in d["warnings"] if lvl == "warn"]
    for w in wn:
        print(f"{'':>20} ! {w[:150]}")

import sys, time, math
sys.path.insert(0, ".")
import master as M


def go(label, **kw):
    p = dict(M.DEFAULTS)
    p.update({k: str(v) for k, v in kw.items()})
    t0 = time.time()
    try:
        d = M.compute_exhaust(p)
    except M.InputError as e:
        print(f"{label:>16}  ERRORE ({time.time() - t0:.1f} s): {e}")
        return
    dv = d["derived"]
    s = {x["name"]: x for x in d["sections"]}
    dif = sum(s[k]["len"] for k in ("Header Trans", "Diffuser A", "Diffuser B", "Diffuser C"))
    print(f"{label:>16}  LHcono={s['Header']['len']:6.1f}  coef={dv['leg_piston'] + s['Header']['len']:6.1f}/{dv['d_port_eq']:.1f}"
          f"={dv['hdr_coeff'] if 'hdr_coeff' in dv else (dv['leg_piston'] + s['Header']['len']) / dv['d_port_eq']:.2f}"
          f"  ldif={dif:6.1f} diff={dv['diff_angle']:5.2f}  belly={dv['belly_d']:6.1f}/{dv['belly_len']:6.1f}"
          f"  baf={dv['baffle_angle']:5.2f}/{dv['baffle_len']:5.1f}  st={dv['stinger_d']:5.1f}"
          f"  Lt={dv['l_tuned']:6.1f} jen={dv['jennings_pct']:+5.2f}  build={dv['l_build']:6.1f}  ({time.time() - t0:.1f} s)")
    for lvl, w in d["warnings"]:
        if lvl in ("warn", "err"):
            print(" " * 16 + f"{lvl}: {w[:170]}")


dp77 = math.sqrt(4 * 510 / math.pi)
print("77 cc: d_port_eq=%.2f  leg_piston=%.1f  -> 6.9x=%.0f 8.0x=%.0f" % (dp77, 40 + 0, 6.9 * dp77, 8.0 * dp77))
go("vuoto")
go("6.9x=176", hdr_len=round(6.9 * dp77))
go("8.0x=204", hdr_len=round(8.0 * dp77))
go("55 (sotto min)", hdr_len=55)
go("300 (troppo)", hdr_len=300)
go("600 (assurdo)", hdr_len=600)
go("6.9x + pancia 2.5xl", hdr_len=round(6.9 * dp77), belly_d=round(2.5 * dp77))
go("6.9x + belly_len 200", hdr_len=round(6.9 * dp77), belly_len=200)

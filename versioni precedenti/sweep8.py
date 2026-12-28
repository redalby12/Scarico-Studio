import math
import sys
import time

import master as M


BASE50 = dict(cc=50, stroke=39.2, rod_len=85, ex_dur=152, tr_dur=104,
              ex_area=300, int_duct=35, flange_d=25)
BASE77 = dict(cc=77, stroke=39.2, rod_len=85, ex_dur=194, tr_dur=128,
              ex_area=510, int_duct=40, flange_d=28)
BASE125 = dict(cc=125, stroke=50, rod_len=105, ex_dur=186, tr_dur=124,
               ex_area=760, int_duct=42, flange_d=32)
BASE250 = dict(cc=250, stroke=60, rod_len=105, ex_dur=184, tr_dur=120,
               ex_area=1180, int_duct=45, flange_d=38)
BASES = [('50', BASE50, [10500, 12000, 13500]),
         ('77', BASE77, [11000, 12500, 14000]),
         ('125', BASE125, [10500, 11800, 13000]),
         ('250', BASE250, [8800, 9800, 10800])]


def run(values):
    params = dict(M.DEFAULTS)
    params.update({k: str(v) for k, v in values.items()})
    return M.compute_exhaust(params)


def sweep(header_override=False):
    rejected, accepted = [], 0
    start = time.monotonic()
    print('Matrice di casi ipotetici: verifica numerica, NON validazione di scarichi reali.')
    for label, base, rpms in BASES:
        count = 0
        for mode in M.MODES:
            for character in M.CHARACTERS:
                for silencer in M.SILENCERS:
                    for rpm in rpms:
                        values = dict(base, mode=mode, character=character, silencer=silencer, target_rpm=rpm)
                        if header_override:
                            values['hdr_len'] = 6.9 * math.sqrt(4 * base['ex_area'] / math.pi)
                        try:
                            data = run(values)
                        except M.InputError as error:
                            rejected.append((label, mode, character, silencer, rpm, str(error)))
                            continue
                        sections, r = data['sections'], data['derived']
                        assert all(s['len'] > 0 and math.isfinite(s['len']) for s in sections), values
                        assert all(abs(a['d2'] - b['d1']) < 1e-7 for a, b in zip(sections, sections[1:])), values
                        assert abs(sum(s['len'] for s in sections) - r['total_len']) < 1e-7, values
                        assert max(r['stage_angles']) <= M.MAX_STAGE_ANGLE + .05, (values, r['stage_angles'])
                        assert abs(data['timing']['rpm_tuned'] / r['rpm_eff'] - 1) < .001, values
                        count += 1
        accepted += count
        print(f'{label} cc: {count}/81 geometrie calcolate; {81 - count} combinazioni rifiutate')
    print(f'Totale: {accepted} calcolate, {len(rejected)} rifiutate, {time.monotonic() - start:.1f} s')
    for case in rejected:
        print('FUORI CAMPO', case)


if __name__ == '__main__':
    sweep(len(sys.argv) > 1 and sys.argv[1] == 'hdr')

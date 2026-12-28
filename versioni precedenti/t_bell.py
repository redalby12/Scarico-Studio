import math

import master as M


REFERENCE = dict(duct=70.0, header=190.0, diffuser=204.0, belly_len=171.0,
                 baffle_len=189.0, stinger_len=240.0, belly_d=100.0, stinger_d=23.0,
                 duct_d=40.0, virtual_half_cone=123.0, tuned=758.0)
PARAMS = dict(cc=125.0, stroke=57.6, rod_len=112.0, ex_dur=196, tr_dur=128,
              ex_area=1134, target_rpm=11000, flange_d=40.0, int_duct=45.0,
              mode=M.MODES[0], character=M.CHARACTERS[1], silencer=M.SILENCERS[0])


def compare(overrides):
    params = dict(M.DEFAULTS)
    params.update({k: str(v) for k, v in dict(PARAMS, **overrides).items()})
    data = M.compute_exhaust(params)
    r = data['derived']
    model = dict(duct=r['leg_piston'], header=r['header_len'], diffuser=r['diff_len'],
                 belly_len=r['belly_len'], baffle_len=r['baffle_len'],
                 stinger_len=r['stinger_len'], belly_d=r['belly_d'], stinger_d=r['stinger_d'],
                 duct_d=r['flange_d'], virtual_half_cone=r['belly_d'] / (4 * math.tan(math.radians(r['baffle_angle']))),
                 tuned=r['l_bell_refl'])
    for key, value in REFERENCE.items():
        print(f'{key:>18} | Bell {value:7.1f} | modello {model[key]:7.1f} | differenza {model[key] - value:+7.1f}')
    print('Baricentro del modello distinto dal riferimento Bell:', round(r['l_tuned'], 1))


if __name__ == '__main__':
    print('Bell, fig.4.8: esempio progettuale 125 road race, 196 gradi, 11000 RPM; non prova al banco.')
    print('Gli altri dati motore (area finestra, travasi, corsa, biella, DR, EGT) sono ipotesi del confronto.')
    print('Il punto Bell e\' meta\' del cono virtuale completo, non meta\' del tronco costruito.')
    print('\nPreset automatici (metodo misto, non riproduzione del metodo Bell)')
    compare({})
    print('\nPancia e collettore Bell imposti; le altre quote restano calcolate')
    compare(dict(belly_d=100, hdr_len=260, hdr_angle=1.5,
                 baffle_angle=math.degrees(math.atan(100 / (2 * 246))),
                 stinger_d=23, stinger_len=240))

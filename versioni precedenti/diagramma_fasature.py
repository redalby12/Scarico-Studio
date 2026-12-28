"""Fasature 2T - progetto e sviluppo 1:1 delle luci (v3).

Strumento autonomo, separato dal programma principale. Si inseriscono
direttamente i valori obiettivo (non le misure attuali): durata massima,
corda superiore e corda di base, altezza, raccordi, tetto e traversino.
Ogni luce puo' essere divisa in una, due o tre finestre uguali.
Il programma calcola la sagoma nello sviluppo del cilindro, la fasatura al
centro, ai lati e nel punto piu' basso del tetto, e la legge di apertura.

Forme disponibili: luce trapezoidale o a V (base piu' stretta, a punta o
allargata), base spostata lateralmente, tetto piatto, ad arco, a V, a V
rovesciato o inclinato. Una luce a 180 gradi (opposta allo scarico) viene
accettata e disegnata in due meta' sui bordi dello sviluppo.

La cinematica del pistone e' esatta; la forma reale delle luci e' quella che
descrivi con i parametri.

Uso: senza argomenti apre l'editor grafico; con --pdf/--dxf esporta e chiude.
"""
import argparse
import json
import math
import os
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

PI = math.pi
MM = 72.0 / 25.4  # punti tipografici per millimetro
DUCT_TYPES = ('scarico', 'travaso', 'booster', 'ausiliario')
TETTO_TYPES = ('piatto', 'arco', 'v', 'v_rovesciato', 'inclinato')
TETTO_ALIASES = {
    'piatto': 'piatto', 'dritto': 'piatto',
    'arco': 'arco', 'arcuato': 'arco',
    'v': 'v', 'v_rovesciato': 'v_rovesciato', 'v rovesciato': 'v_rovesciato',
    'v_rovesciata': 'v_rovesciato', 'v rovesciata': 'v_rovesciato',
    'inclinato': 'inclinato', 'inclinata': 'inclinato',
}
TETTO_LABELS = {
    'piatto': 'piatto', 'arco': 'arco', 'v': 'V',
    'v_rovesciato': 'V rovesciato', 'inclinato': 'inclinato',
}
TETTO_CHOICES = tuple(TETTO_LABELS[value] for value in TETTO_TYPES)
MAX_DUCTS = 40
STRIP_BOTTOM_MARGIN = 10.0
PORT_EXTRA_BELOW_BDC = 30.0
WINDOW_OUTLINE_SAMPLES = 240
BRIDGE_MIN_WIDTH = 0.05

TYPE_COLORS = {
    'scarico': '#B03A2E',
    'travaso': '#1F618D',
    'booster': '#1E8449',
    'ausiliario': '#6C3483',
}
TYPE_FILLS = {
    'scarico': '#F7E4E1',
    'travaso': '#E3EEF6',
    'booster': '#E3F2E8',
    'ausiliario': '#EFE6F5',
}
COLORS = dict(
    ink='#1F2933', dim='#6B7280', deck='#111827', bdc='#111827',
    seam='#9CA3AF', paper='#FFFFFF', accent='#D35400', bridge='#DDEFD5',
)

DEFAULT_CYLINDER = {'alesaggio': 50.0, 'corsa': 39.2, 'biella': 85.0, 'piano_cielo': 0.8}
# Esempio (riferimento TPR77): sostituisci con i valori che vuoi ottenere.
DEFAULT_DUCTS = [
    dict(nome='Scarico', tipo='scarico', angolo=0.0, durata=200.0, larghezza=25.0,
         larghezza_inf=25.0, spostamento_inf=0.0, altezza=19.73, finestre=1,
         traversino=0.0, raggio_sup=4.0, raggio_inf=3.0, tetto='piatto', sagitta=0.0),
    dict(nome='Travaso DX', tipo='travaso', angolo=110.0, durata=132.0, larghezza=11.25,
         larghezza_inf=11.25, spostamento_inf=0.0, altezza=15.0, finestre=1,
         traversino=0.0, raggio_sup=2.5, raggio_inf=2.0, tetto='piatto', sagitta=0.0),
    dict(nome='Travaso SX', tipo='travaso', angolo=-110.0, durata=132.0, larghezza=11.25,
         larghezza_inf=11.25, spostamento_inf=0.0, altezza=15.0, finestre=1,
         traversino=0.0, raggio_sup=2.5, raggio_inf=2.0, tetto='piatto', sagitta=0.0),
]


class InputError(Exception):
    pass


# ---------------------------------------------------------------- utilita numeriche
def _num(value, label, lo, hi):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise InputError(f'{label}: valore richiesto.')
    if isinstance(value, str):
        value = value.strip().replace(',', '.')
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InputError(f'{label}: numero richiesto.')
    if not math.isfinite(number):
        raise InputError(f'{label}: valore finito richiesto.')
    if not lo <= number <= hi:
        raise InputError(f'{label}: fuori intervallo ({lo:g}-{hi:g}).')
    return number


def _as_bool(value, label):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or '').strip().lower()
    if text in ('1', 'true', 'si', 'sì', 'yes', 'on'):
        return True
    if text in ('0', 'false', 'no', 'off', ''):
        return False
    raise InputError(f'{label}: scegli si o no.')


def piston_x(theta_deg, stroke, rod_len):
    """Distanza (mm) del cielo del pistone dal PMS a theta gradi dopo il PMS."""
    r = stroke / 2.0
    th = math.radians(theta_deg)
    s = r * math.sin(th)
    return r * (1.0 - math.cos(th)) + rod_len - math.sqrt(max(rod_len * rod_len - s * s, 0.0))


def open_angle_for_duration(duration):
    return (360.0 - duration) / 2.0


def duration_for_open_angle(open_angle):
    return 360.0 - 2.0 * open_angle


def crown_height_for_duration(duration, stroke, rod_len):
    """Altezza del bordo (mm sotto il cielo pistone al PMS) per la fasatura data."""
    return piston_x(open_angle_for_duration(duration), stroke, rod_len)


def duration_for_crown_height(height, stroke, rod_len):
    """Fasatura (gradi) a cui il cielo pistone scopre un bordo a 'height' mm dal PMS."""
    if not 0.0 < height < stroke:
        raise InputError('Il bordo superiore deve cadere dentro la corsa (0-%.2f mm dal PMS).' % stroke)
    lo, hi = 0.0, 180.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if piston_x(mid, stroke, rod_len) < height:
            lo = mid
        else:
            hi = mid
    return duration_for_open_angle((lo + hi) / 2.0)


def duration_at_depth(depth_from_tdc, stroke, rod_len):
    """Durata di apertura per un bordo a 'depth_from_tdc' mm sotto il PMS."""
    if depth_from_tdc <= 0.0:
        return 360.0
    if depth_from_tdc >= stroke:
        return 0.0
    return duration_for_crown_height(depth_from_tdc, stroke, rod_len)


def normalized_angle(angle_deg):
    angle = angle_deg % 360.0
    if angle > 180.0:
        angle -= 360.0
    return angle


def x_of_angle(angle_deg, bore):
    """Ascissa (mm) nello sviluppo: 0 = giunzione, centro = scarico."""
    return PI * bore / 2.0 + (bore / 2.0) * math.radians(normalized_angle(angle_deg))


def x_of_angle_offset(center_x, angle_offset_deg, bore):
    return center_x + (bore / 2.0) * math.radians(angle_offset_deg)


def chord_to_angle(chord, radius):
    if not 0.0 < chord <= 2.0 * radius + 1e-12:
        raise InputError('La corda deve stare tra 0 e il diametro del cilindro.')
    return math.asin(min(chord / (2.0 * radius), 1.0))


MISURA_TYPES = ('corda', 'arco')


def normalize_misura(value):
    key = str(value if value is not None else 'corda').strip().lower()
    if key in ('', 'corda', 'chord'):
        return 'corda'
    if key in ('arco', 'arc'):
        return 'arco'
    raise InputError(f'Misura larghezza non valida ({value}); scegli corda o arco.')


def max_misura(radius, misura):
    """Larghezza piena massima: diametro per la corda, mezza circonferenza per l'arco."""
    return PI * radius if misura == 'arco' else 2.0 * radius


def chord_from_misura(width, radius, misura):
    """Corda reale (mm) da una larghezza piena espressa come corda o arco."""
    if misura == 'arco':
        return 2.0 * radius * math.sin(min(width / (2.0 * radius), 1.0))
    return width


def misura_from_chord(chord, radius, misura):
    """Larghezza nel modo scelto (corda o arco) a partire dalla corda reale."""
    if misura == 'arco':
        return 2.0 * radius * math.asin(min(max(chord / (2.0 * radius), 0.0), 1.0))
    return chord


# ---------------------------------------------------------------- geometria della sagoma
def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def normalize_tetto(value):
    key = str(value or '').strip().lower().replace('-', '_')
    key = ' '.join(key.split())
    if key not in TETTO_ALIASES:
        raise InputError(f'Tetto non valido ({value}); scegli tra {", ".join(TETTO_TYPES)}.')
    return TETTO_ALIASES[key]


def profile_drop(tetto, sagitta, u, half_width):
    """Caduta (mm) del bordo superiore rispetto al punto piu' alto della luce."""
    u = _clamp(u, -1.0, 1.0)
    if tetto == 'piatto':
        return 0.0
    if tetto == 'arco':
        if sagitta <= 0.0 or abs(u) <= 1e-12:
            return 0.0
        radius = (half_width * half_width + sagitta * sagitta) / (2.0 * sagitta)
        x = u * half_width
        return radius - math.sqrt(max(radius * radius - x * x, 0.0))
    if tetto == 'v':
        return sagitta * abs(u)
    if tetto == 'v_rovesciato':
        return sagitta * (1.0 - abs(u))
    if tetto == 'inclinato':
        return sagitta * (u + 1.0) / 2.0 - min(0.0, sagitta)
    return 0.0


def _distance(first, second):
    return math.hypot(second[0] - first[0], second[1] - first[1])


def _unit(first, second):
    dx = second[0] - first[0]
    dy = second[1] - first[1]
    length = math.hypot(dx, dy)
    if length <= 1e-12:
        return None
    return dx / length, dy / length


def _dedupe(points):
    result = []
    for point in points:
        if not result or _distance(result[-1], point) > 1e-9:
            result.append(point)
    return result


def _trim_start(points, distance):
    if distance <= 1e-12:
        return list(points)
    remaining = distance
    for index in range(len(points) - 1):
        first, second = points[index], points[index + 1]
        segment = _distance(first, second)
        if segment <= 1e-12:
            continue
        if remaining <= segment:
            ratio = remaining / segment
            start = (first[0] + ratio * (second[0] - first[0]),
                     first[1] + ratio * (second[1] - first[1]))
            return [start] + points[index + 1:]
        remaining -= segment
    return [points[-1]]


def _trim_end(points, distance):
    return _trim_start(list(reversed(points)), distance)[::-1]


def _fillet_arc(corner, previous_dir, next_dir, radius, segments=12):
    """Arco tangente fra due lati; restituisce tangenti e punti dell'arco."""
    if radius <= 1e-9:
        return corner, corner, [corner], 0.0
    u = _unit(corner, previous_dir)
    v = _unit(corner, next_dir)
    if u is None or v is None:
        return corner, corner, [corner], 0.0
    dot = _clamp(u[0] * v[0] + u[1] * v[1], -1.0, 1.0)
    angle = math.acos(dot)
    if angle < 1e-6 or angle > math.pi - 1e-6:
        return corner, corner, [corner], 0.0
    tangent_distance = radius / math.tan(angle / 2.0)
    bisector = (u[0] + v[0], u[1] + v[1])
    bisector_len = math.hypot(*bisector)
    if bisector_len <= 1e-12:
        return corner, corner, [corner], 0.0
    center = (corner[0] + bisector[0] / bisector_len * radius / math.sin(angle / 2.0),
              corner[1] + bisector[1] / bisector_len * radius / math.sin(angle / 2.0))
    start = (corner[0] + u[0] * tangent_distance, corner[1] + u[1] * tangent_distance)
    end = (corner[0] + v[0] * tangent_distance, corner[1] + v[1] * tangent_distance)
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    delta = (end_angle - start_angle + math.pi) % (2.0 * math.pi) - math.pi
    count = max(4, int(segments * max(1.0, abs(delta) / (math.pi / 2.0))))
    arc = []
    for index in range(count + 1):
        theta = start_angle + delta * index / count
        arc.append((center[0] + radius * math.cos(theta),
                    center[1] + radius * math.sin(theta)))
    if _distance(arc[0], start) > 1e-7:
        arc.insert(0, start)
    if _distance(arc[-1], end) > 1e-7:
        arc.append(end)
    return start, end, arc, tangent_distance


def _append_points(target, points):
    for point in points:
        if not target or _distance(target[-1], point) > 1e-9:
            target.append(point)


def _build_window_outline(name, top_center_x, top_half, bottom_center_x, bottom_half,
                          top_y, bottom_y, tetto, sagitta, raggio_sup, raggio_inf,
                          samples, top_left_y=None, top_right_y=None, top_break=None):
    if top_half <= 1e-9:
        raise InputError(f'{name}: la finestra e\' troppo stretta.')
    if bottom_y <= top_y + 1e-9:
        raise InputError(f'{name}: altezza della finestra non valida.')
    linear_top = top_left_y is not None and top_right_y is not None
    count = max(8, int(samples))
    us = [-1.0 + 2.0 * index / (count - 1) for index in range(count)]
    top_left_x = top_center_x - top_half
    top_right_x = top_center_x + top_half
    break_point = None
    if linear_top and top_break is not None:
        break_x, break_y = top_break
        if top_left_x + 1e-9 < break_x < top_right_x - 1e-9:
            break_point = (break_x, break_y)
    if linear_top:
        if break_point is not None:
            break_x, break_y = break_point
            top_edge = []
            for u in us:
                x = top_center_x + u * top_half
                if x <= break_x:
                    span = break_x - top_left_x
                    ratio = (x - top_left_x) / span if span > 1e-12 else 1.0
                    y = top_left_y + ratio * (break_y - top_left_y)
                else:
                    span = top_right_x - break_x
                    ratio = (x - break_x) / span if span > 1e-12 else 1.0
                    y = break_y + ratio * (top_right_y - break_y)
                top_edge.append((x, y))
            top_edge.append(break_point)
            top_edge.sort(key=lambda point: point[0])
            top_edge = _dedupe(top_edge)
        else:
            top_edge = [(top_center_x + u * top_half,
                         top_left_y + (top_right_y - top_left_y) * (u + 1.0) / 2.0)
                        for u in us]
    else:
        top_edge = [(top_center_x + u * top_half,
                     top_y + profile_drop(tetto, sagitta, u, top_half)) for u in us]
    if linear_top:
        if break_point is not None:
            break_x, break_y = break_point
            if top_center_x <= break_x:
                span = break_x - top_left_x
                ratio = (top_center_x - top_left_x) / span if span > 1e-12 else 1.0
                top_center_y_value = top_left_y + ratio * (break_y - top_left_y)
            else:
                span = top_right_x - break_x
                ratio = (top_center_x - break_x) / span if span > 1e-12 else 1.0
                top_center_y_value = break_y + ratio * (top_right_y - break_y)
        else:
            top_center_y_value = (top_left_y + top_right_y) / 2.0
    else:
        top_center_y_value = top_y + profile_drop(tetto, sagitta, 0.0, top_half)
    pointy = bottom_half <= 1e-9
    if pointy:
        bottom_edge = None
        bottom_left = bottom_right = (bottom_center_x, bottom_y)
    else:
        bottom_edge = [(bottom_center_x + u * bottom_half, bottom_y) for u in us]
        bottom_left, bottom_right = bottom_edge[0], bottom_edge[-1]

    top_left, top_right = top_edge[0], top_edge[-1]
    top_radius = raggio_sup
    top_right_start, top_right_end, top_right_arc, top_right_t = _fillet_arc(
        top_right, top_edge[-2], bottom_right, top_radius)
    top_left_start, top_left_end, top_left_arc, top_left_t = _fillet_arc(
        top_left, bottom_left, top_edge[1], top_radius)

    if pointy:
        bottom_start, bottom_end, bottom_arc, bottom_t = _fillet_arc(
            bottom_left, top_right, top_left, raggio_inf)
        bottom_right_start = bottom_start
        bottom_right_end = bottom_end
        bottom_left_start = bottom_left_end = bottom_end
        bottom_right_t = bottom_left_t = bottom_t
        bottom_left_arc = []
        bottom_edge_length = 0.0
    else:
        bottom_right_start, bottom_right_end, bottom_arc, bottom_right_t = _fillet_arc(
            bottom_right, top_right, bottom_edge[-2], raggio_inf)
        bottom_left_start, bottom_left_end, bottom_left_arc, bottom_left_t = _fillet_arc(
            bottom_left, bottom_edge[1], top_left, raggio_inf)
        bottom_edge_length = sum(_distance(bottom_edge[index], bottom_edge[index + 1])
                                 for index in range(len(bottom_edge) - 1))

    top_edge_length = sum(_distance(top_edge[index], top_edge[index + 1])
                          for index in range(len(top_edge) - 1))
    if top_left_t + top_right_t >= top_edge_length - 1e-9:
        raise InputError(f'{name}: raggio superiore {top_radius:g} mm troppo grande '
                         f'per la forma della luce.')
    right_side_length = _distance(top_right, bottom_right)
    left_side_length = _distance(top_left, bottom_left)
    if top_right_t + bottom_right_t >= right_side_length - 1e-9:
        raise InputError(f'{name}: raggio superiore {top_radius:g} mm e inferiore '
                         f'{raggio_inf:g} mm non entrano nell\'altezza {bottom_y - top_y:g} mm.')
    if top_left_t + bottom_left_t >= left_side_length - 1e-9:
        raise InputError(f'{name}: raggio superiore {top_radius:g} mm e inferiore '
                         f'{raggio_inf:g} mm non entrano nell\'altezza {bottom_y - top_y:g} mm.')
    if not pointy and bottom_right_t + bottom_left_t >= bottom_edge_length - 1e-9:
        raise InputError(f'{name}: raggio inferiore {raggio_inf:g} mm troppo grande '
                         f'per la base della luce.')

    trimmed_top = _trim_end(_trim_start(top_edge, top_left_t), top_right_t)
    right_side = _trim_end(_trim_start([top_right, bottom_right], top_right_t),
                           bottom_right_t)
    if pointy:
        trimmed_bottom = []
        left_side = _trim_end(_trim_start([bottom_left, top_left], bottom_left_t),
                              top_left_t)
    else:
        reversed_bottom = list(reversed(bottom_edge))
        trimmed_bottom = _trim_end(_trim_start(reversed_bottom, bottom_right_t),
                                   bottom_left_t)
        left_side = _trim_end(_trim_start([bottom_left, top_left], bottom_left_t),
                              top_left_t)

    outline = []
    _append_points(outline, trimmed_top)
    _append_points(outline, top_right_arc)
    _append_points(outline, right_side)
    _append_points(outline, bottom_arc)
    _append_points(outline, trimmed_bottom)
    _append_points(outline, bottom_left_arc)
    _append_points(outline, left_side)
    _append_points(outline, top_left_arc)
    outline = _dedupe(outline)
    if len(outline) > 1 and _distance(outline[0], outline[-1]) <= 1e-9:
        outline.pop()
    if len(outline) < 3:
        raise InputError(f'{name}: geometria della finestra non valida.')

    top_boundary = []
    _append_points(top_boundary, top_left_arc)
    _append_points(top_boundary, trimmed_top)
    _append_points(top_boundary, top_right_arc)
    top_boundary = _dedupe(top_boundary)

    return dict(
        outline=outline,
        top_boundary=top_boundary,
        top_min_y=min(point[1] for point in top_boundary),
        top_max_y=max(point[1] for point in top_boundary),
        top_center_y=top_center_y_value,
        top_left_y=top_left_y,
        top_right_y=top_right_y,
        top_break_x=(break_point[0] if break_point is not None else None),
        top_break_y=(break_point[1] if break_point is not None else None),
        side_left_y=top_left_start[1],
        side_right_y=top_right_end[1],
        side_left_x=top_left_start[0],
        side_right_x=top_right_end[0],
        bottom_left_y=bottom_left_end[1],
        bottom_right_y=bottom_right_start[1],
        bottom_left_x=bottom_left_end[0],
        bottom_right_x=bottom_right_start[0],
        area=polygon_area(outline),
    )


def window_outline(window, samples=96):
    top_break = None
    if window.get('top_break_x') is not None and window.get('top_break_y') is not None:
        top_break = (window['top_break_x'], window['top_break_y'])
    data = _build_window_outline(
        window.get('nome', 'Luce'), window['top_center_x'], window['top_half_arc'],
        window['bottom_center_x'], window['bottom_half_arc'], window['top_y'],
        window['top_y'] + window['height'], window['tetto'], window['sagitta'],
        window['raggio_sup'], window['raggio_inf'], samples,
        top_left_y=window.get('top_left_y'), top_right_y=window.get('top_right_y'),
        top_break=top_break,
    )
    return data['outline']


def window_top_depth(window, u):
    half = window['top_half_arc']
    if abs(abs(u) - half) <= 1e-6:
        return window['side_right_y'] if u > 0 else window['side_left_y']
    ratio = _clamp(u / half, -1.0, 1.0)
    if window.get('top_left_y') is not None and window.get('top_right_y') is not None:
        break_x = window.get('top_break_x')
        if break_x is not None:
            x = window['top_center_x'] + u
            left_x = window['top_center_x'] - half
            right_x = window['top_center_x'] + half
            if x <= break_x:
                span = break_x - left_x
                t = (x - left_x) / span if span > 1e-12 else 1.0
                return (window['top_left_y']
                        + t * (window['top_break_y'] - window['top_left_y']))
            span = right_x - break_x
            t = (x - break_x) / span if span > 1e-12 else 1.0
            return (window['top_break_y']
                    + t * (window['top_right_y'] - window['top_break_y']))
        return (window['top_left_y']
                + (window['top_right_y'] - window['top_left_y']) * (ratio + 1.0) / 2.0)
    return window['top_y'] + profile_drop(window['tetto'], window['sagitta'], ratio, half)


def window_bottom_depth(window, u):
    half = window['top_half_arc']
    if abs(abs(u) - half) <= 1e-6:
        return window['bottom_right_y'] if u > 0 else window['bottom_left_y']
    return window['top_y'] + window['height']


def polygon_area(points):
    if len(points) < 3:
        return 0.0
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _clip_vertical(points, limit, keep_greater):
    if not points:
        return []
    result = []
    previous = points[-1]
    previous_inside = (previous[0] >= limit) if keep_greater else (previous[0] <= limit)
    for point in points:
        inside = (point[0] >= limit) if keep_greater else (point[0] <= limit)
        if inside != previous_inside:
            dx = point[0] - previous[0]
            ratio = 0.0 if abs(dx) <= 1e-12 else (limit - previous[0]) / dx
            result.append((limit, previous[1] + ratio * (point[1] - previous[1])))
        if inside:
            result.append(point)
        previous, previous_inside = point, inside
    return _dedupe(result)


def clip_outline_x(points, width):
    clipped = _clip_vertical(points, 0.0, True)
    clipped = _clip_vertical(clipped, width, False)
    return clipped if len(clipped) >= 3 else []


def split_outline(points, width):
    """Spezza una sagoma sui bordi dello sviluppo; le parti oltre il bordo rientrano dall'altro."""
    parts = []
    for shift in (-width, 0.0, width):
        shifted = [(x + shift, y) for x, y in points]
        clipped = clip_outline_x(shifted, width)
        if polygon_area(clipped) > 1e-6:
            parts.append(clipped)
    return parts


def wrap_delta(value, width):
    return value - width * round(value / width)


def wrap_interval(start, end, width):
    """Intervallo [start, end] riportato dentro lo sviluppo [0, width]."""
    length = end - start
    if length <= 1e-9:
        return []
    left = start % width
    right = left + length
    if right <= width:
        return [(left, right)]
    return [(left, width), (0.0, min(right - width, width))]


def _clip_below(points, y_limit):
    if not points:
        return []
    result = []
    previous = points[-1]
    previous_inside = previous[1] <= y_limit
    for point in points:
        inside = point[1] <= y_limit
        if inside != previous_inside:
            dy = point[1] - previous[1]
            ratio = 0.0 if abs(dy) <= 1e-12 else (y_limit - previous[1]) / dy
            result.append((previous[0] + ratio * (point[0] - previous[0]), y_limit))
        if inside:
            result.append(point)
        previous, previous_inside = point, inside
    return _dedupe(result)


def exposed_area(window, depth):
    return polygon_area(_clip_below(window['outline'], depth))


def chord_projection_area(port, radius):
    """Area (mm²) della sagoma proiettata sul piano della corda.

    L'area geometrica e' misurata nello sviluppo del cilindro (superficie reale
    del foro, usata per l'area-tempo di Blair); questa e' la stessa sagoma vista
    sul piano frontale passante per la corda, per confrontare misure CAD/calibro.

    Il piano di proiezione e' quello della corda nominale della luce (centro
    all'angolo di riferimento, parallelo all'asse dello spinotto): non segue lo
    spostamento della corda superiore ne' il centro delle singole finestre,
    altrimenti con lati indipendenti o traversini il piano ruoterebbe.
    """
    center_x = port.get('center_x')
    if center_x is None:
        center_x = port['top_center_x']
    total = 0.0
    for window in port['windows']:
        projected = [(center_x + radius * math.sin((x - center_x) / radius), y)
                     for x, y in window['outline']]
        total += polygon_area(projected)
    return total


# ---------------------------------------------------------------- modello del progetto
def _port(raw, index, cylinder):
    if not isinstance(raw, dict):
        raise InputError(f'Luce {index + 1}: dati non validi.')
    bore = cylinder['alesaggio']
    stroke = cylinder['corsa']
    rod_len = cylinder['biella']
    deck = cylinder['piano_cielo']
    radius = bore / 2.0

    name = str(raw.get('nome', '')).strip() or f'Luce {index + 1}'
    tipo = str(raw.get('tipo', 'travaso')).strip().lower()
    if tipo not in DUCT_TYPES:
        raise InputError(f'{name}: tipo luce non valido ({" / ".join(DUCT_TYPES)}).')
    angolo = normalized_angle(_num(raw.get('angolo', 0), name + ' / angolo', -360, 360))
    asimmetrica = _as_bool(raw.get('asimmetrica', False), name + ' / asimmetrica')
    durata = _num(raw.get('durata'), name + ' / durata', 1.0, 359.9)
    misura = normalize_misura(raw.get('modo_larghezza', 'corda'))
    max_width = max_misura(radius, misura)
    larghezza_in = _num(raw.get('larghezza'), name + f' / larghezza {misura}', 0.5, max_width)
    larghezza_inf_in = _num(raw.get('larghezza_inf', larghezza_in), name + f' / {misura} base',
                            0.0, max_width)
    spostamento_sup = _num(raw.get('spostamento_sup', 0.0),
                           name + ' / spostamento superiore',
                           -2.0 * radius, 2.0 * radius)
    spostamento_inf = _num(raw.get('spostamento_inf', 0.0), name + ' / spostamento base',
                           -2.0 * radius, 2.0 * radius)
    if not asimmetrica:
        spostamento_sup = 0.0
    altezza = _num(raw.get('altezza'), name + ' / altezza', 0.5, 200.0)
    finestre_value = _num(raw.get('finestre', 1), name + ' / finestre', 1, 3)
    if abs(finestre_value - round(finestre_value)) > 1e-9:
        raise InputError(f'{name}: il numero di finestre deve essere 1, 2 o 3.')
    finestre = int(round(finestre_value))
    traversino_in = _num(raw.get('traversino', 0), name + ' / traversino', 0.0, max_width)
    raggio_sup = _num(raw.get('raggio_sup', 0), name + ' / raggio superiore', 0.0, 100.0)
    raggio_inf = _num(raw.get('raggio_inf', 0), name + ' / raggio inferiore', 0.0, 100.0)
    tetto = normalize_tetto(raw.get('tetto', 'piatto'))
    sagitta = _num(raw.get('sagitta', 0), name + ' / sagitta', -100.0, 100.0)
    if tetto == 'piatto':
        sagitta = 0.0
    elif tetto in ('v', 'v_rovesciato'):
        if sagitta < 0.0:
            raise InputError(f'{name}: per il tetto a V la sagitta deve essere positiva.')
    elif tetto == 'arco' and sagitta <= 0.0:
        raise InputError(f'{name}: tetto arcuato con sagitta nulla; '
                         f'metti una sagitta maggiore di zero.')

    larghezza = chord_from_misura(larghezza_in, radius, misura)
    larghezza_inf = chord_from_misura(larghezza_inf_in, radius, misura)
    traversino = chord_from_misura(traversino_in, radius, misura)

    half_angle = chord_to_angle(larghezza, radius)
    half_deg = math.degrees(half_angle)
    bottom_angle = chord_to_angle(larghezza_inf, radius) if larghezza_inf > 1e-9 else 0.0
    bottom_deg = math.degrees(bottom_angle)

    center_x = x_of_angle(angolo, bore)
    top_center_x = center_x + spostamento_sup
    base_center_x = center_x + spostamento_inf
    strip_center = PI * bore / 2.0

    def angle_of(x):
        return math.degrees((x - strip_center) / radius)

    bridge_centers_top = []
    bridge_centers_bottom = []
    bridge_spans = []
    bridge_spans_bottom = []
    if finestre > 1:
        bridges = finestre - 1
        if traversino <= 0.0:
            raise InputError(f'{name}: {finestre} finestre richiedono la larghezza del traversino.')
        if bridges * traversino >= larghezza - 1e-9:
            bridge_label = ('il traversino' if bridges == 1
                            else f'ciascuno dei {bridges} traversini')
            raise InputError(f'{name}: traversino {traversino:g} mm non valido: con '
                             f'{finestre} finestre {bridge_label} deve essere meno di '
                             f'{larghezza / bridges:.1f} mm (corda {larghezza:.1f} mm).')
        if larghezza_inf > 1e-9 and bridges * traversino >= larghezza_inf - 1e-9:
            raise InputError(f'{name}: la corda di base {larghezza_inf:g} mm deve essere '
                             f'maggiore di {bridges} traversini '
                             f'({bridges * traversino:g} mm in totale).')
        bridge_half_angle = chord_to_angle(traversino, radius)
        bridge_half_arc = radius * bridge_half_angle
        bridge_half_deg = math.degrees(bridge_half_angle)
        half_total_arc = radius * half_angle
        window_half_arc = (half_total_arc - bridges * bridge_half_arc) / finestre
        window_center_offset = window_half_arc + bridge_half_arc
        offsets = [window_center_offset * (2 * index - (finestre - 1))
                   for index in range(finestre)]
        top_centers = [top_center_x + offset for offset in offsets]
        bottom_window_half_arc = ((radius * bottom_angle
                                   - bridges * bridge_half_arc) / finestre
                                  if larghezza_inf > 1e-9 else 0.0)
        bottom_center_offset = bottom_window_half_arc + bridge_half_arc
        bottom_offsets = [bottom_center_offset * (2 * index - (finestre - 1))
                          for index in range(finestre)]
        bottom_centers = [base_center_x + offset for offset in bottom_offsets]
        bridge_offsets = [window_center_offset * (2 * index + 2 - finestre)
                          for index in range(bridges)]
        bridge_centers_top = [top_center_x + offset for offset in bridge_offsets]
        bridge_offsets_bottom = [bottom_center_offset * (2 * index + 2 - finestre)
                                 for index in range(bridges)]
        bridge_centers_bottom = [base_center_x + offset for offset in bridge_offsets_bottom]
        spans = [(angle_of(top_center - window_half_arc),
                  angle_of(top_center + window_half_arc)) for top_center in top_centers]
        bridge_spans = [(angle_of(center - bridge_half_arc),
                         angle_of(center + bridge_half_arc))
                        for center in bridge_centers_top]
        bridge_spans_bottom = [(angle_of(center - bridge_half_arc),
                                angle_of(center + bridge_half_arc))
                               for center in bridge_centers_bottom]
        bridge_span = bridge_spans[0]
        bridge_span_bottom = bridge_spans_bottom[0]
    else:
        bridge_half_arc = 0.0
        bridge_half_deg = 0.0
        window_half_arc = radius * half_angle
        window_center_offset = 0.0
        top_centers = [top_center_x]
        bottom_window_half_arc = radius * bottom_angle
        bottom_centers = [base_center_x]
        spans = [(angle_of(top_center_x - window_half_arc),
                  angle_of(top_center_x + window_half_arc))]
        bridge_span = None
        bridge_span_bottom = None

    if window_half_arc <= 0.2:
        raise InputError(f'{name}: finestra troppo stretta ({2.0 * window_half_arc:.2f} mm di arco).')
    if bottom_window_half_arc > 1e-9 and bottom_window_half_arc <= 0.2:
        raise InputError(f'{name}: base della finestra troppo stretta '
                         f'({2.0 * bottom_window_half_arc:.2f} mm di arco).')
    if bottom_window_half_arc > 1e-9 and raggio_inf > bottom_window_half_arc + 1e-9:
        raise InputError(f'{name}: raggio inferiore {raggio_inf:g} mm piu largo della '
                         f'base della finestra ({2.0 * bottom_window_half_arc:.1f} mm).')
    if raggio_sup > window_half_arc + 1e-9:
        raise InputError(f'{name}: raggio superiore {raggio_sup:g} mm piu largo della '
                         f'finestra ({2.0 * window_half_arc:.1f} mm).')
    if tetto == 'arco':
        if sagitta + raggio_inf >= altezza - 1e-9:
            raise InputError(f'{name}: sagitta {sagitta:g} mm e raggio inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
        if raggio_sup + raggio_inf > altezza + 1e-9:
            raise InputError(f'{name}: raggio superiore {raggio_sup:g} mm e inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
    elif tetto in ('v', 'v_rovesciato'):
        if sagitta + raggio_inf >= altezza - 1e-9:
            raise InputError(f'{name}: sagitta {sagitta:g} mm e raggio inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
        if raggio_sup + raggio_inf > altezza + 1e-9:
            raise InputError(f'{name}: raggio superiore {raggio_sup:g} mm e inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
    elif tetto == 'inclinato':
        if abs(sagitta) + raggio_inf >= altezza - 1e-9:
            raise InputError(f'{name}: sagitta {abs(sagitta):g} mm e raggio inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
        if raggio_sup + raggio_inf > altezza + 1e-9:
            raise InputError(f'{name}: raggio superiore {raggio_sup:g} mm e inferiore {raggio_inf:g} mm '
                             f'non entrano nell\'altezza {altezza:g} mm.')
    elif raggio_sup + raggio_inf > altezza + 1e-9:
        raise InputError(f'{name}: raggio superiore {raggio_sup:g} mm e inferiore {raggio_inf:g} mm '
                         f'non entrano nell\'altezza {altezza:g} mm.')

    crown_top = crown_height_for_duration(durata, stroke, rod_len)
    top_y = deck + crown_top
    bottom_y = top_y + altezza
    if bottom_y > deck + stroke + PORT_EXTRA_BELOW_BDC:
        raise InputError(f'{name}: la luce scende {bottom_y - (deck + stroke):.1f} mm sotto il PMI; '
                         f'riduci l\'altezza.')
    windows = []
    for top_center, bottom_center in zip(top_centers, bottom_centers):
        built = _build_window_outline(
            name, top_center, window_half_arc, bottom_center, bottom_window_half_arc,
            top_y, bottom_y, tetto, sagitta, raggio_sup, raggio_inf,
            WINDOW_OUTLINE_SAMPLES,
        )
        window = dict(
            center_x=top_center, top_center_x=top_center, top_half_arc=window_half_arc,
            bottom_center_x=bottom_center, bottom_half_arc=bottom_window_half_arc,
            half_arc=window_half_arc, top_y=top_y, height=altezza,
            raggio_sup=raggio_sup, raggio_inf=raggio_inf, tetto=tetto, sagitta=sagitta,
        )
        window.update(built)
        windows.append(window)
    top_center_y = windows[0]['top_center_y']

    side_left_y = windows[0]['side_left_y']
    side_right_y = windows[-1]['side_right_y']
    durata_centro = duration_at_depth(top_center_y - deck, stroke, rod_len)
    durata_fianco_sx = duration_at_depth(side_left_y - deck, stroke, rod_len)
    durata_fianco_dx = duration_at_depth(side_right_y - deck, stroke, rod_len)
    durata_min = duration_at_depth(max(window['top_max_y'] for window in windows) - deck,
                                   stroke, rod_len)
    durata_sx = durata_fianco_sx
    durata_dx = durata_fianco_dx
    durata_lati = min(durata_fianco_sx, durata_fianco_dx)
    area_mm2 = sum(window['area'] for window in windows)
    area_proiezione_mm2 = chord_projection_area(
        dict(center_x=center_x, windows=windows), radius)

    bottom_half_deg = math.degrees(bottom_window_half_arc / radius)
    spans_bottom = []
    for bottom_center in bottom_centers:
        angle = angle_of(bottom_center)
        spans_bottom.append((angle - bottom_half_deg, angle + bottom_half_deg))
    wrapped = any(abs(value) > 180.0 + 1e-9
                  for span in spans + spans_bottom for value in span)

    larghezza_arco = 2.0 * radius * half_angle
    larghezza_inf_arco = 2.0 * radius * bottom_angle
    percento_sup = 100.0 * larghezza / bore
    percento_inf = 100.0 * larghezza_inf / bore
    percento_sup_arco = 100.0 * larghezza_arco / bore
    percento_inf_arco = 100.0 * larghezza_inf_arco / bore
    percento_traversino = 100.0 * traversino / bore if finestre > 1 else 0.0
    largest_finestra_corda = 2.0 * radius * math.sin(window_half_arc / radius)
    finestra_corda_reale = None
    percento_finestra_reale = None
    reali = []
    for window in windows:
        xs = [point[0] for point in window['top_boundary']]
        extent = max(xs) - min(xs)
        if extent > 1e-9:
            reali.append(2.0 * radius * math.sin(extent / (2.0 * radius)))
    if reali:
        finestra_corda_reale = max(reali)
        percento_finestra_reale = 100.0 * finestra_corda_reale / bore

    return dict(
        nome=name, tipo=tipo, angolo=angolo, durata=durata,
        asimmetrica=asimmetrica,
        modo_larghezza=misura,
        larghezza=larghezza, larghezza_inf=larghezza_inf,
        larghezza_input=larghezza_in, larghezza_inf_input=larghezza_inf_in,
        traversino_input=traversino_in,
        spostamento_sup=spostamento_sup, spostamento_inf=spostamento_inf,
        top_center_x=top_center_x, base_center_x=base_center_x,
        altezza=altezza, finestre=finestre, traversino=traversino,
        raggio_sup=raggio_sup, raggio_inf=raggio_inf, tetto=tetto, sagitta=sagitta,
        top_y=top_y, bottom_y=bottom_y, crown_top=crown_top, rise_top=side_left_y - top_y,
        half_arc=window_half_arc * (2 if finestre == 2 else 1),
        half_angle_deg=half_deg, window_half_arc=window_half_arc,
        window_center_offset=window_center_offset,
        larghezza_arco=larghezza_arco,
        larghezza_inf_arco=larghezza_inf_arco,
        largest_finestra_corda=largest_finestra_corda,
        percento_sup=percento_sup, percento_inf=percento_inf,
        percento_sup_arco=percento_sup_arco, percento_inf_arco=percento_inf_arco,
        percento_traversino=percento_traversino,
        percento_finestra=100.0 * largest_finestra_corda / bore,
        finestra_corda_reale=finestra_corda_reale,
        percento_finestra_reale=percento_finestra_reale,
        durata_centro=durata_centro, durata_sx=durata_sx, durata_dx=durata_dx,
        durata_fianco_sx=durata_fianco_sx, durata_fianco_dx=durata_fianco_dx,
        durata_lati=durata_lati, durata_min=durata_min,
        area_mm2=area_mm2, area_proiezione_mm2=area_proiezione_mm2, wrapped=wrapped,
        spans=spans, spans_bottom=spans_bottom, bridge_span=bridge_span,
        bridge_span_bottom=bridge_span_bottom, bridge_spans=bridge_spans,
        bridge_spans_bottom=bridge_spans_bottom,
        bridge_centers_top=bridge_centers_top,
        bridge_centers_bottom=bridge_centers_bottom,
        ponte_arco=2.0 * bridge_half_arc, ponte_meta=bridge_half_deg,
        windows=windows,
    )


def _circular_overlap(first, second):
    best = 0.0
    for shift in (-360.0, 0.0, 360.0):
        overlap = min(first[1], second[1] + shift) - max(first[0], second[0] + shift)
        if overlap > best:
            best = overlap
    return best


def _overlap_warnings(luci):
    warnings = []
    for i in range(len(luci)):
        for j in range(i + 1, len(luci)):
            first, second = luci[i], luci[j]
            top = max((_circular_overlap(a, b) for a in first['spans']
                       for b in second['spans']), default=0.0)
            bottom = max((_circular_overlap(a, b) for a in first['spans_bottom']
                          for b in second['spans_bottom']), default=0.0)
            if top > 0.05:
                warnings.append(f'Attenzione: {first["nome"]} e {second["nome"]} '
                                f'si sovrappongono ({top:.1f} gradi).')
            elif bottom > 0.05:
                warnings.append(f'Attenzione: {first["nome"]} e {second["nome"]} '
                                f'si sovrappongono alla base ({bottom:.1f} gradi).')
            for owner, other in ((first, second), (second, first)):
                bridges = list(owner.get('bridge_spans') or [])
                bridges += list(owner.get('bridge_spans_bottom') or [])
                if not bridges:
                    continue
                overlap = max((_circular_overlap(bridge, span) for bridge in bridges
                               for span in other['spans']), default=0.0)
                if overlap > 0.05:
                    warnings.append(f'Attenzione: {other["nome"]} invade il traversino di {owner["nome"]}.')
    return warnings


def compute_project(data):
    """Valida un progetto grezzo e calcola geometria, fasature e aree."""
    if not isinstance(data, dict):
        raise InputError('Il progetto deve essere un oggetto JSON.')
    cylinder = data.get('cilindro') or {}
    if not isinstance(cylinder, dict):
        raise InputError('Dati cilindro non validi.')
    bore = _num(cylinder.get('alesaggio'), 'Alesaggio', 10.0, 300.0)
    stroke = _num(cylinder.get('corsa'), 'Corsa', 10.0, 200.0)
    rod_len = _num(cylinder.get('biella'), 'Biella', 20.0, 400.0)
    if rod_len <= stroke / 2.0:
        raise InputError('Biella troppo corta rispetto alla corsa.')
    deck = _num(cylinder.get('piano_cielo', 0.0), 'Piano-cielo', 0.0, 50.0)
    normalized_cylinder = dict(alesaggio=bore, corsa=stroke, biella=rod_len, piano_cielo=deck)

    raw_luci = data.get('luci')
    if not isinstance(raw_luci, list) or not raw_luci:
        raise InputError('Serve almeno una luce.')
    if len(raw_luci) > MAX_DUCTS:
        raise InputError(f'Troppe luci (massimo {MAX_DUCTS}).')
    luci = [_port(raw, i, normalized_cylinder) for i, raw in enumerate(raw_luci)]
    return dict(cilindro=normalized_cylinder, luci=luci, avvisi=_overlap_warnings(luci))


def example_project():
    return {'cilindro': dict(DEFAULT_CYLINDER), 'luci': [dict(d) for d in DEFAULT_DUCTS]}


# ---------------------------------------------------------------- legge di apertura
def open_area_at_depth(port, depth_below_deck, samples=160):
    """Area (mm^2) della luce scoperta dal cielo pistone a una data profondita'."""
    return sum(exposed_area(window, depth_below_deck) for window in port['windows'])


def opening_law(port, cylinder, step=1.0, samples=160):
    """Curva area aperta (mm^2) in funzione dell'angolo di manovella dopo il PMS."""
    step = _num(step, 'Passo grafico', 0.1, 90.0)
    count = int(math.floor(360.0 / step + 1e-9))
    angoli = [i * step for i in range(count + 1)]
    if abs(angoli[-1] - 360.0) > 1e-9:
        angoli.append(360.0)
    aree = []
    for theta in angoli:
        depth = cylinder['piano_cielo'] + piston_x(theta, cylinder['corsa'], cylinder['biella'])
        aree.append(open_area_at_depth(port, depth))
    area_integrale = 0.0
    for index in range(len(angoli) - 1):
        area_integrale += ((aree[index] + aree[index + 1]) / 2.0
                           * (angoli[index + 1] - angoli[index]))
    open_angle = open_angle_for_duration(port['durata'])
    return dict(
        angoli=angoli, aree=aree, area_max=max(aree),
        area_integrale=area_integrale, area_media=area_integrale / 360.0,
        apertura=open_angle, chiusura=360.0 - open_angle,
        durata_max=port['durata'], durata_centro=port['durata_centro'],
        durata_sx=port['durata_sx'], durata_dx=port['durata_dx'],
        durata_lati=port['durata_lati'], durata_min=port['durata_min'],
    )


# ---------------------------------------------------------------- disegno (mm, y verso il basso)
def _wrap_text(text, max_width, size):
    if not text:
        return ['']
    max_chars = max(12, int(max_width / (size * 0.52)))
    lines = []
    current = ''
    for word in text.split():
        candidate = word if not current else current + ' ' + word
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) >= 2 and len(lines[-1]) < max_chars * 0.35:
        words = lines[-2].split() + lines[-1].split()
        best = None
        for split in range(1, len(words)):
            first = ' '.join(words[:split])
            second = ' '.join(words[split:])
            if len(first) <= max_chars and len(second) <= max_chars:
                score = max(len(first), len(second))
                if best is None or score < best[0]:
                    best = (score, first, second)
        if best is not None:
            lines[-2], lines[-1] = best[1], best[2]
    return lines


def build_drawing(project):
    """Costruisce le primitive in mm: x 0..piD, y 0..altezza (dall'alto verso il basso)."""
    cylinder = project['cilindro']
    luci = project['luci']
    bore = cylinder['alesaggio']
    stroke = cylinder['corsa']
    deck = cylinder['piano_cielo']
    radius = bore / 2.0
    width = PI * bore
    bdc_y = deck + stroke
    strip_h = max(bdc_y + STRIP_BOTTOM_MARGIN, max(port['bottom_y'] for port in luci) + 6.0)
    items = []

    def line(x1, y1, x2, y2, color='ink', w=0.25, dash=None, role='reference', duct=None):
        items.append(dict(kind='line', x1=x1, y1=y1, x2=x2, y2=y2,
                          color=color, w=w, dash=dash, role=role, duct=duct))

    def rect(x, y, w, h, stroke='ink', fill=None, dash=None, lw=0.3, role='reference', duct=None):
        items.append(dict(kind='rect', x=x, y=y, w=w, h=h, stroke=stroke, fill=fill,
                          dash=dash, lw=lw, role=role, duct=duct))

    def poly(points, stroke='ink', fill=None, lw=0.4, closed=True, role='reference', duct=None):
        items.append(dict(kind='poly', points=list(points), stroke=stroke, fill=fill,
                          lw=lw, closed=closed, role=role, duct=duct))

    def text(x, y, s, size=2.6, color='ink', anchor='w', bold=False, role='legend'):
        items.append(dict(kind='text', x=x, y=y, text=s, size=size, color=color,
                          anchor=anchor, bold=bold, role=role))

    rect(0, 0, width, strip_h, stroke='dim', dash=(4, 3), lw=0.25)
    line(0, 0, width, 0, 'deck', 0.5)
    line(0, bdc_y, width, bdc_y, 'bdc', 0.45, (3, 2))
    text(width - 1.0, bdc_y - 3.2, f'PMI ({bdc_y:.1f} mm)', 2.5, 'bdc', 'e', role='reference')
    for angle in range(-180, 181, 10):
        x = 0.0 if angle == -180 else x_of_angle(angle, bore)
        major = angle % 30 == 0
        line(x, 1.6, x, 4.4 if major else 3.0, 'dim', 0.25)
        if angle == -180:
            text(1.0, 5.6, f'{angle}\u00b0', 2.2, 'dim', 'w', role='reference')
        elif angle == 180:
            text(width - 1.0, 5.6, f'{angle}\u00b0', 2.2, 'dim', 'e', role='reference')
        elif major:
            text(x, 5.6, f'{angle}\u00b0', 2.2, 'dim', 'c', role='reference')
    text(1.0, strip_h - 1.5, 'giunzione', 2.2, 'seam', 'w', role='reference')
    text(width - 1.0, strip_h - 1.5, 'giunzione', 2.2, 'seam', 'e', role='reference')

    for index, duct in enumerate(luci, start=1):
        top_center = duct['top_center_x']
        base_center = duct['base_center_x']
        color = TYPE_COLORS[duct['tipo']]
        fill = TYPE_FILLS[duct['tipo']]
        if duct['finestre'] > 1:
            half_bridge = radius * math.radians(duct['ponte_meta'])
            for top_bridge, base_bridge in zip(duct['bridge_centers_top'],
                                               duct['bridge_centers_bottom']):
                bridge_outline = [
                    (top_bridge - half_bridge, duct['top_y']),
                    (top_bridge + half_bridge, duct['top_y']),
                    (base_bridge + half_bridge, duct['bottom_y']),
                    (base_bridge - half_bridge, duct['bottom_y']),
                ]
                for part in split_outline(bridge_outline, width):
                    poly(part, stroke='bridge', fill='bridge', lw=0.2, role='bridge_zone',
                         duct=index - 1)
        for window in duct['windows']:
            for part in split_outline(window['outline'], width):
                poly(part, stroke='ink', fill=fill, lw=0.45, role='port', duct=index - 1)
        if duct['finestre'] > 1 and not duct['wrapped']:
            for top_bridge, base_bridge in zip(duct['bridge_centers_top'],
                                               duct['bridge_centers_bottom']):
                axis_end = top_bridge + wrap_delta(base_bridge - top_bridge, width)
                line(top_bridge, duct['top_y'], axis_end, duct['bottom_y'], 'dim', 0.3,
                     (2, 1.5), role='bridge', duct=index - 1)
        top_edge = min(window['top_y'] for window in duct['windows'])
        tag_y = max(top_edge - 3.4, 8.2)
        tag_positions = [4.0, width - 4.0] if duct['wrapped'] else [top_center]
        for tag_x in tag_positions:
            rect(tag_x - 2.2, tag_y - 2.0, 4.4, 4.0, stroke=color, fill='paper',
                 lw=0.4, role='tag', duct=index - 1)
            text(tag_x, tag_y + 0.85, str(index), 2.4, 'ink', 'c', True, role='tag')

    legend_top = strip_h + 4.0
    text(1.0, legend_top, 'FASATURE 2T - SAGOMA OBIETTIVO 1:1', 3.1, 'ink', bold=True)
    text(1.0, legend_top + 4.3,
         f'Alesaggio {bore:g} mm \u00b7 corsa {stroke:g} mm \u00b7 biella {cylinder["biella"]:g} mm'
         f' \u00b7 piano-cielo {deck:g} mm',
         2.4, 'dim')
    text(1.0, legend_top + 8.7,
         "LUCI - VALORI OBIETTIVO (il numero e' stampato sulla luce)", 2.6, 'ink', bold=True)
    line(1.0, legend_top + 10.7, width - 1.0, legend_top + 10.7, 'dim', 0.25)

    cursor = legend_top + 15.0
    wrapped_names = []
    asymmetric_names = []
    for index, duct in enumerate(luci, start=1):
        name = duct['nome'] if len(duct['nome']) <= 24 else duct['nome'][:21] + '...'
        if duct['wrapped']:
            wrapped_names.append(f'{index}. {name}')
        if duct['asimmetrica']:
            asymmetric_names.append(f'{index}. {name}')
            timing_head = (f"SX {duct['durata_sx']:.1f}\u00b0 / DX {duct['durata_dx']:.1f}\u00b0 "
                           f"(max tetto {duct['durata']:.1f}\u00b0)")
        else:
            timing_head = f"{duct['durata']:g}\u00b0 max / {duct['durata_lati']:.1f}\u00b0 lati"
        row = (f"{index}. {name} - {timing_head} - "
               f"corda {duct['larghezza']:.1f} mm ({duct['percento_sup']:.1f}% \u00d8)")
        text(1.0, cursor, row, 2.6, 'ink')
        cursor += 3.4
        parts = [f"h {duct['altezza']:.1f} mm", duct['tipo'],
                 f"arco {duct['larghezza_arco']:.1f} mm ({2.0 * duct['half_angle_deg']:.1f}\u00b0, "
                 f"{duct['percento_sup_arco']:.1f}% \u00d8)"]
        if duct['tetto'] == 'arco':
            parts.append(f"tetto arco {duct['sagitta']:.1f} mm")
            parts.append(f"R {duct['raggio_sup']:.1f}/{duct['raggio_inf']:.1f}")
        elif duct['tetto'] == 'piatto':
            parts.append(f"R {duct['raggio_sup']:.1f}/{duct['raggio_inf']:.1f}")
            parts.append('tetto piatto')
        else:
            labels = {'v': 'tetto a V', 'v_rovesciato': 'tetto V rovesciato',
                      'inclinato': 'tetto inclinato'}
            value = (f"{duct['sagitta']:+.1f}" if duct['tetto'] == 'inclinato'
                     else f"{duct['sagitta']:.1f}")
            parts.append(f"{labels[duct['tetto']]} {value} mm")
            parts.append(f"R {duct['raggio_sup']:.1f}/{duct['raggio_inf']:.1f}")
        parts.append(f"area geom. {duct['area_mm2']:.0f} mm\u00b2")
        for line in _wrap_text(' \u00b7 '.join(parts), width - 2.0, 2.3):
            text(1.0, cursor, line, 2.3, 'dim')
            cursor += 3.0
        timing = [f"fasatura max {duct['durata']:.1f}\u00b0",
                  f"SX {duct['durata_sx']:.1f}\u00b0 / DX {duct['durata_dx']:.1f}\u00b0",
                  f"centro {duct['durata_centro']:.1f}\u00b0",
                  f"lati {duct['durata_lati']:.1f}\u00b0",
                  f"min {duct['durata_min']:.1f}\u00b0"]
        timing.append(f"corda base {duct['larghezza_inf']:.1f} mm ({duct['percento_inf']:.1f}% \u00d8)")
        timing.append(f"arco base {duct['larghezza_inf_arco']:.1f} mm ({duct['percento_inf_arco']:.1f}% \u00d8)")
        if abs(duct['spostamento_sup']) > 1e-9:
            timing.append(f"corda sup. spostata {duct['spostamento_sup']:+.1f} mm")
        if abs(duct['spostamento_inf']) > 1e-9:
            timing.append(f"base spostata {duct['spostamento_inf']:+.1f} mm")
        for line in _wrap_text(' \u00b7 '.join(timing), width - 2.0, 2.3):
            text(1.0, cursor, line, 2.3, 'dim')
            cursor += 3.0
        if duct['finestre'] > 1:
            bridge_word = 'traversino' if duct['finestre'] == 2 else 'traversini'
            extra = (f"{duct['finestre']} finestre: reale "
                     f"{duct['finestra_corda_reale']:.1f} mm "
                     f"({duct['percento_finestra_reale']:.1f}% \u00d8), nominale "
                     f"{duct['largest_finestra_corda']:.1f} mm \u00b7 "
                     f"{bridge_word} {duct['traversino']:.1f} mm "
                     f"({duct['percento_traversino']:.1f}% \u00d8"
                     f"{' ciascuno' if duct['finestre'] > 2 else ''})")
            for line in _wrap_text(extra, width - 2.0, 2.3):
                text(1.0, cursor, line, 2.3, 'dim')
                cursor += 3.0
        cursor += 1.8

    notes = [
        "Sagoma obiettivo: le linee nere sono il bordo finale delle luci. "
        "Non ci sono quote di asportazione.",
        "0\u00b0 = centro scarico; \u00b1180\u00b0 = giunzione. Avvolgere sul cilindro e stampare al 100%.",
        "La durata e' la massima (prima apertura). Centro, lati e minima descrivono "
        "come tetto, raccordi e base anticipano o ritardano l'apertura.",
        "La linea tratteggiata PMI e' il cielo del pistone al punto morto inferiore. "
        "Con piu' finestre il traversino e' lo spazio non tagliato tra le sagome; "
        "la durata ai lati tiene conto di raccordi e tetto.",
        "Le fasce verdi tra le finestre sono i traversini: non vanno tagliate; "
        "la linea tratteggiata ne segna l'asse.",
    ]
    if wrapped_names:
        notes.append(
            "La luce " + ", ".join(wrapped_names) + " avvolge la giunzione a 180\u00b0: "
            "nello sviluppo compare in due meta' sui bordi del foglio; unisci i due "
            "lembi al montaggio."
        )
    if asymmetric_names:
        notes.append(
            "Luci con lati indipendenti (" + ", ".join(asymmetric_names) + "): "
            "SX e DX sono le durate misurate sui due bordi; corda superiore e base "
            "possono essere spostate dal centro nominale per allontanare i bordi "
            "dalle luci vicine. Tetto e sagitta restano quelli indicati."
        )
    for note in notes:
        for line in _wrap_text(note, width - 2.0, 2.2):
            text(1.0, cursor, line, 2.2, 'dim')
            cursor += 3.0
        cursor += 1.0

    def bottom_of(item):
        if item['kind'] == 'rect':
            return item['y'] + item['h']
        if item['kind'] == 'line':
            return max(item['y1'], item['y2'])
        if item['kind'] == 'poly':
            return max(y for _, y in item['points'])
        return item['y'] + item['size'] * 0.45

    height = max(strip_h + 20.0, max(bottom_of(item) for item in items) + 3.0)
    return dict(width=width, height=height, strip_h=strip_h, cilindro=cylinder,
                luci=luci, items=items)


# ---------------------------------------------------------------- export PDF 1:1
def _pdf_color(hex_color):
    from reportlab.lib.colors import HexColor
    return HexColor(COLORS.get(hex_color, hex_color))


def render_pdf(drawing, filepath):
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.pdfgen import canvas as pdf_canvas
    except ImportError:
        raise InputError('Per il PDF serve reportlab: pip install reportlab')
    page_w, page_h = landscape(A4)
    margin = 10.0 * MM
    footer = 20.0 * MM
    content_w = page_w - 2 * margin
    content_h = page_h - 2 * margin - footer
    cols = max(1, math.ceil(drawing['width'] * MM / content_w))
    rows = max(1, math.ceil(drawing['height'] * MM / content_h))
    total = cols * rows
    canvas = pdf_canvas.Canvas(filepath, pagesize=landscape(A4))
    for row in range(rows):
        for col in range(cols):
            if row or col:
                canvas.showPage()
            left = margin
            top = page_h - margin
            bottom = top - content_h
            ox = col * content_w / MM
            oy = row * content_h / MM

            def pt(x, y, ox=ox, oy=oy):
                return left + (x - ox) * MM, top - (y - oy) * MM

            canvas.saveState()
            clip = canvas.beginPath()
            clip.rect(left, bottom, content_w, content_h)
            canvas.clipPath(clip, stroke=0, fill=0)
            for item in drawing['items']:
                kind = item['kind']
                if kind == 'line':
                    x1, y1 = pt(item['x1'], item['y1'])
                    x2, y2 = pt(item['x2'], item['y2'])
                    canvas.setStrokeColor(_pdf_color(item['color']))
                    canvas.setLineWidth(max(item['w'], 0.05) * MM)
                    canvas.setDash([d * MM for d in item['dash']] if item['dash'] else [])
                    canvas.line(x1, y1, x2, y2)
                elif kind in ('rect', 'poly'):
                    if kind == 'rect':
                        points = [(item['x'], item['y']), (item['x'] + item['w'], item['y']),
                                  (item['x'] + item['w'], item['y'] + item['h']),
                                  (item['x'], item['y'] + item['h'])]
                    else:
                        points = item['points']
                    path = canvas.beginPath()
                    first = True
                    for x, y in points:
                        px, py = pt(x, y)
                        if first:
                            path.moveTo(px, py)
                            first = False
                        else:
                            path.lineTo(px, py)
                    if item.get('closed', True):
                        path.close()
                    canvas.setLineWidth(max(item['lw'], 0.05) * MM)
                    canvas.setDash([d * MM for d in item.get('dash', None)] if item.get('dash') else [])
                    has_stroke = bool(item.get('stroke'))
                    has_fill = bool(item.get('fill'))
                    if has_fill:
                        canvas.setFillColor(_pdf_color(item['fill']))
                    if has_stroke:
                        canvas.setStrokeColor(_pdf_color(item['stroke']))
                    canvas.drawPath(path, stroke=1 if has_stroke else 0, fill=1 if has_fill else 0)
                else:
                    tx, ty = pt(item['x'], item['y'])
                    ty -= item['size'] * MM * 0.35
                    canvas.setFillColor(_pdf_color(item['color']))
                    canvas.setFont('Helvetica-Bold' if item['bold'] else 'Helvetica', item['size'] * MM)
                    canvas.setDash([])
                    if item['anchor'] == 'c':
                        canvas.drawCentredString(tx, ty, item['text'])
                    elif item['anchor'] == 'e':
                        canvas.drawRightString(tx, ty, item['text'])
                    else:
                        canvas.drawString(tx, ty, item['text'])
            canvas.restoreState()

            base = margin + 6.0 * MM
            canvas.setStrokeColor(_pdf_color('ink'))
            canvas.setLineWidth(0.6)
            canvas.setDash([])
            canvas.line(margin, base, margin + 50 * MM, base)
            canvas.line(margin, base - 2 * MM, margin, base + 2 * MM)
            canvas.line(margin + 50 * MM, base - 2 * MM, margin + 50 * MM, base + 2 * MM)
            canvas.setFillColor(_pdf_color('ink'))
            canvas.setFont('Helvetica', 8)
            canvas.drawCentredString(margin + 25 * MM, base + 3 * MM, '50 mm')
            label = f'foglio {row * cols + col + 1}/{total}'
            if rows > 1 or cols > 1:
                label += f' \u00b7 riga {row + 1}/{rows}, colonna {col + 1}/{cols}'
            label += ' \u00b7 scala 1:1 \u00b7 barra 50 mm'
            canvas.drawCentredString(page_w / 2.0, base, label)
    canvas.save()


def export_pdf(project, path):
    drawing = build_drawing(compute_project(project))
    _atomic_write(path, lambda tmp: render_pdf(drawing, tmp))


# ---------------------------------------------------------------- export DXF
def render_dxf(drawing, filepath):
    try:
        import ezdxf
    except ImportError:
        raise InputError('Per il DXF serve ezdxf: pip install ezdxf')
    doc = ezdxf.new('R2010', setup=True)
    doc.header['$INSUNITS'] = 4
    for layer, color in (('TAGLIO', 7), ('RIFERIMENTO', 8), ('TESTO', 2)):
        if layer not in doc.layers:
            doc.layers.add(layer, color=color)
    msp = doc.modelspace()
    for item in drawing['items']:
        kind = item['kind']
        if kind == 'line':
            msp.add_line((item['x1'], -item['y1']), (item['x2'], -item['y2']),
                         dxfattribs={'layer': 'RIFERIMENTO'})
        elif kind == 'poly':
            layer = 'TAGLIO' if item.get('role') == 'port' else 'RIFERIMENTO'
            msp.add_lwpolyline([(x, -y) for x, y in item['points']],
                               close=bool(item.get('closed', True)),
                               dxfattribs={'layer': layer})
        elif kind == 'rect':
            layer = 'TAGLIO' if item.get('role') == 'port' else 'RIFERIMENTO'
            x, y, w, h = item['x'], item['y'], item['w'], item['h']
            msp.add_lwpolyline([(x, -y), (x + w, -y), (x + w, -(y + h)), (x, -(y + h))],
                               close=True, dxfattribs={'layer': layer})
        else:
            msp.add_text(item['text'], height=max(item['size'], 1.5),
                         dxfattribs={'layer': 'TESTO'}).set_placement((item['x'], -item['y']))
    doc.saveas(filepath)


def export_dxf(project, path):
    drawing = build_drawing(compute_project(project))
    _atomic_write(path, lambda tmp: render_dxf(drawing, tmp))


# ---------------------------------------------------------------- salvataggio progetto
RAW_KEYS = ('nome', 'tipo', 'angolo', 'durata', 'larghezza', 'larghezza_inf',
            'spostamento_sup', 'spostamento_inf', 'altezza', 'finestre', 'traversino',
            'raggio_sup', 'raggio_inf', 'tetto', 'sagitta', 'asimmetrica')


def _raw_luci(project):
    result = []
    for duct in project['luci']:
        raw = {key: duct[key] for key in RAW_KEYS}
        raw['larghezza'] = duct['larghezza_input']
        raw['larghezza_inf'] = duct['larghezza_inf_input']
        raw['traversino'] = duct['traversino_input']
        raw['modo_larghezza'] = duct['modo_larghezza']
        raw['asimmetrica'] = bool(duct.get('asimmetrica'))
        result.append(raw)
    return result


def save_project(project, path):
    """Salva solo i dati inseriti (non i valori calcolati)."""
    book = compute_project(project)
    payload = {
        'versione': 7,
        'cilindro': {key: book['cilindro'][key]
                     for key in ('alesaggio', 'corsa', 'biella', 'piano_cielo')},
        'luci': _raw_luci(book),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)

    def writer(tmp):
        with open(tmp, 'w', encoding='utf-8') as handle:
            handle.write(text)

    _atomic_write(path, writer)


def _migrate_v1(data):
    cylinder = dict(data.get('cilindro') or {})
    cylinder['piano_cielo'] = cylinder.get('piano_cielo', cylinder.get('offset_piano', 0.0))
    radius = float(cylinder.get('alesaggio')) / 2.0
    luci = []
    for raw in data.get('condotti') or []:
        larghezza_deg = float(raw.get('larghezza', 0.0))
        traversino_arc = float(raw.get('traversino', 0.0) or 0.0)
        larghezza = 2.0 * radius * math.sin(math.radians(larghezza_deg) / 2.0)
        luci.append(dict(
            nome=raw.get('nome', ''), tipo=raw.get('tipo', 'travaso'),
            angolo=raw.get('angolo', 0.0), durata=raw.get('target', 0.0),
            larghezza=larghezza, larghezza_inf=larghezza, spostamento_inf=0.0,
            altezza=raw.get('altezza', 0.0), finestre=raw.get('finestre', 1),
            traversino=2.0 * radius * math.sin(traversino_arc / (2.0 * radius)),
            raggio_sup=0.0, raggio_inf=0.0, tetto='piatto', sagitta=0.0,
        ))
    return {'cilindro': cylinder, 'luci': luci}


def load_project(path):
    try:
        with open(path, encoding='utf-8-sig') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        raise InputError(f'Impossibile leggere il progetto: {error}')
    if not isinstance(data, dict):
        raise InputError('Il progetto deve essere un oggetto JSON.')
    if 'luci' not in data and 'condotti' in data:
        data = _migrate_v1(data)
    version = data.get('versione', 2)
    if version not in (1, 2, 3, 4, 5, 6, 7):
        raise InputError(f'Versione progetto non supportata: {version}.')
    if version <= 5:
        for raw in data.get('luci') or []:
            if not isinstance(raw, dict):
                continue
            for legacy in ('durata_sx', 'durata_dx', 'lato_angolo', 'rampa_pct'):
                raw.pop(legacy, None)
            raw.setdefault('spostamento_sup', 0.0)
    book = compute_project(data)
    return {
        'cilindro': {key: book['cilindro'][key]
                     for key in ('alesaggio', 'corsa', 'biella', 'piano_cielo')},
        'luci': _raw_luci(book),
    }


def _atomic_write(path, writer):
    path = os.path.abspath(os.fspath(path))
    directory = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.tmp_', suffix='.part')
    os.close(fd)
    try:
        writer(tmp)
        with open(tmp, 'rb+') as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- interfaccia grafica
STATUS_COLORS = {
    'ok': '#1E7F3C',
    'error': '#B42318',
    'warn': '#B45309',
    'info': '#6B7280',
}
CYLINDER_KEYS = ('alesaggio', 'corsa', 'biella', 'piano_cielo')
FIELD_KEYS = ('nome', 'tipo', 'angolo', 'durata', 'modo_larghezza', 'larghezza', 'spostamento_sup',
              'larghezza_inf', 'spostamento_inf', 'altezza', 'finestre', 'traversino',
              'raggio_sup', 'raggio_inf', 'tetto', 'sagitta')


def _display(value):
    if isinstance(value, str):
        return value
    try:
        return f'{float(value):g}'
    except (TypeError, ValueError):
        return str(value)


def _nice_ceiling(value):
    if value <= 0.0:
        return 1.0
    exponent = 10.0 ** math.floor(math.log10(value))
    for factor in (1.0, 2.0, 2.5, 5.0, 10.0):
        if value <= factor * exponent:
            return factor * exponent
    return 10.0 * exponent


class FasatureApp:
    """Editor grafico della sagoma obiettivo e della legge di apertura."""

    def __init__(self, root, project=None):
        self.root = root
        self.book = None
        self.drawing = None
        self.laws = []
        self.luci_raw = []
        self.current_index = 0
        self.warnings = []
        self._loading = False
        self._applying = False
        self._pending = None
        self._dirty = False
        self._modo_prev = 'corda'
        self._drag = None
        self._pan = None
        self._handle_px = []
        self._canvas_port_ids = {}
        self._polar_port_ids = {}
        self._jet_port_ids = {}
        self._polar_geometry = None
        self._jet_geometry = None
        self._fit = 1.0
        self._scale = 1.0
        self._zoom = 1.0
        self._auto_fit = True
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._fit_width = None
        self._fit_strip = None
        self.show_legend = None
        self._make_variables()
        self._build_ui()
        self._bind_events()
        self._load_initial(project if project is not None else example_project())
        self.root.after(150, self._first_layout)

    # ------------------------------------------------------------ costruzione interfaccia
    def _make_variables(self):
        self.cylinder_vars = {key: tk.StringVar() for key in CYLINDER_KEYS}
        self.field_vars = {key: tk.StringVar() for key in FIELD_KEYS}
        self.asym_var = tk.BooleanVar(value=False)
        for variable in list(self.cylinder_vars.values()) + list(self.field_vars.values()):
            variable.trace_add('write', self._schedule_apply)
        self.asym_var.trace_add('write', self._schedule_apply)
        self.jet_angle_var = tk.DoubleVar(value=180.0)
        self.jet_angle_text = tk.StringVar(value='180°')
        self.jet_flow_var = tk.BooleanVar(value=True)
        self.jet_phase_var = tk.StringVar(value='')
        self.jet_detail_var = tk.StringVar(value='')
        self.status_var = tk.StringVar(value='Avvio...')
        self.warning_var = tk.StringVar(value='')
        self.info_var = tk.StringVar(value='')
        self.hint_var = tk.StringVar(value='')

    def _build_ui(self):
        self.root.title('Fasature 2T - sagoma obiettivo 1:1')
        self.root.minsize(1120, 720)
        width, height = 1280, 860
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        left = max(0, (screen_w - width) // 2)
        top = max(0, (screen_h - height) // 3)
        self.root.geometry(f'{width}x{height}+{left}+{top}')
        style = ttk.Style(self.root)
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        style.configure('Bold.TLabel', font=('Segoe UI', 10, 'bold'))
        style.configure('Title.TLabel', font=('Segoe UI', 13, 'bold'))
        style.configure('Summary.Treeview', font=('Segoe UI', 8), rowheight=22)
        style.configure('Summary.Treeview.Heading', font=('Segoe UI', 8, 'bold'))
        self._build_menu()
        self.root.columnconfigure(0, weight=0, minsize=440)
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(1, weight=1)

        header = ttk.Frame(self.root, padding=(10, 8, 10, 2))
        header.grid(row=0, column=0, columnspan=2, sticky='ew')
        ttk.Label(header, text='Cilindro', style='Bold.TLabel').pack(side='left', padx=(0, 8))
        for key, label in (('alesaggio', 'Alesaggio'), ('corsa', 'Corsa'),
                           ('biella', 'Biella'), ('piano_cielo', 'Piano-cielo')):
            ttk.Label(header, text=label).pack(side='left', padx=(0, 3))
            ttk.Entry(header, textvariable=self.cylinder_vars[key], width=7).pack(
                side='left', padx=(0, 2))
            ttk.Label(header, text='mm', foreground=STATUS_COLORS['info']).pack(
                side='left', padx=(0, 9))
        ttk.Label(header, text='angoli in gradi', foreground=STATUS_COLORS['info']).pack(
            side='left', padx=(4, 0))
        ttk.Button(header, text='Ricalcola (Ctrl+Invio)', command=self.apply_now).pack(
            side='right')

        left_panel = ttk.Frame(self.root, padding=(10, 4, 6, 4))
        left_panel.grid(row=1, column=0, sticky='nsew')
        right_panel = ttk.Frame(self.root, padding=(0, 4, 10, 4))
        right_panel.grid(row=1, column=1, sticky='nsew')
        self._build_port_list(left_panel)
        self._build_form(left_panel)
        self._build_notebook(right_panel)
        self._build_status_bar()

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label='Progetto di esempio', command=self.new_example)
        file_menu.add_command(label='Apri progetto JSON...', accelerator='Ctrl+O',
                              command=self.load_dialog)
        file_menu.add_command(label='Salva progetto...', accelerator='Ctrl+S',
                              command=self.save_dialog)
        file_menu.add_separator()
        file_menu.add_command(label='Esporta PDF 1:1...', accelerator='Ctrl+E',
                              command=self.export_pdf_dialog)
        file_menu.add_command(label='Esporta DXF...', accelerator='Ctrl+D',
                              command=self.export_dxf_dialog)
        file_menu.add_separator()
        file_menu.add_command(label='Esci', command=self._on_close)
        menubar.add_cascade(label='File', menu=file_menu)

        edit_menu = tk.Menu(menubar, tearoff=0)
        edit_menu.add_command(label='Aggiungi luce', command=self.add_port)
        edit_menu.add_command(label='Duplica luce', command=self.duplicate_port)
        edit_menu.add_command(label='Specchia luce', command=self.mirror_port)
        edit_menu.add_command(label='Elimina luce', command=self.delete_port)
        edit_menu.add_separator()
        edit_menu.add_command(label='Ricalcola', accelerator='Ctrl+Invio',
                              command=self.apply_now)
        menubar.add_cascade(label='Modifica', menu=edit_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label='Guida rapida', accelerator='F1', command=self.show_help)
        menubar.add_cascade(label='Aiuto', menu=help_menu)
        self.root.config(menu=menubar)

    def _build_port_list(self, parent):
        box = ttk.LabelFrame(parent, text='Luci del cilindro')
        box.pack(fill='x')
        inner = ttk.Frame(box)
        inner.pack(fill='x', padx=4, pady=(4, 0))
        inner.columnconfigure(0, weight=1)
        columns = ('n', 'nome', 'tipo', 'angolo', 'durata', 'corda', 'base')
        headings = {'n': '#', 'nome': 'Nome', 'tipo': 'Tipo', 'angolo': 'Ang.°',
                    'durata': 'Dur.°', 'corda': 'Corda', 'base': 'Base'}
        widths = {'n': 24, 'nome': 100, 'tipo': 52, 'angolo': 42, 'durata': 86,
                  'corda': 48, 'base': 42}
        self.tree = ttk.Treeview(inner, columns=columns, show='headings', height=6,
                                 selectmode='browse')
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(column, width=widths[column],
                             anchor='w' if column == 'nome' else 'center',
                             stretch=column == 'nome')
        scroll = ttk.Scrollbar(inner, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        for tipo, color in TYPE_COLORS.items():
            self.tree.tag_configure(tipo, foreground=color)
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select)

        buttons = ttk.Frame(parent)
        buttons.pack(fill='x', pady=(6, 0))
        for text, command in (('Aggiungi', self.add_port), ('Duplica', self.duplicate_port),
                              ('Specchia', self.mirror_port), ('Elimina', self.delete_port),
                              ('Su', lambda: self.move_port(-1)),
                              ('Giù', lambda: self.move_port(1))):
            ttk.Button(buttons, text=text, command=command).pack(
                side='left', expand=True, fill='x', padx=(0, 3))

    def _build_form(self, parent):
        form = ttk.LabelFrame(parent, text='Luce selezionata - obiettivo (mm e gradi)')
        form.pack(fill='x', pady=(8, 0))
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        def label(row, column, text):
            widget = ttk.Label(form, text=text)
            widget.grid(row=row, column=column, sticky='w', padx=(4, 4), pady=2)
            return widget

        def entry(row, column, key, width=9):
            widget = ttk.Entry(form, textvariable=self.field_vars[key], width=width)
            widget.grid(row=row, column=column, sticky='ew', padx=(0, 8), pady=2)
            widget.bind('<Return>', self.apply_now)
            return widget

        label(0, 0, 'Larghezza come')
        self.modo_combo = ttk.Combobox(form, textvariable=self.field_vars['modo_larghezza'],
                                       values=MISURA_TYPES, state='readonly', width=11)
        self.modo_combo.grid(row=0, column=1, sticky='ew', padx=(0, 8), pady=2)
        self.modo_combo.bind('<<ComboboxSelected>>', self._on_modo_toggle)
        ttk.Label(form, text='corda = rettilinea · arco = circonferenza',
                  foreground=STATUS_COLORS['info']).grid(row=0, column=2, columnspan=2,
                                                         sticky='w', padx=(4, 4))
        label(1, 0, 'Nome')
        entry(1, 1, 'nome', width=20).grid_configure(columnspan=3)
        label(2, 0, 'Tipo')
        self.tipo_combo = ttk.Combobox(form, textvariable=self.field_vars['tipo'],
                                       values=DUCT_TYPES, state='readonly', width=11)
        self.tipo_combo.grid(row=2, column=1, sticky='ew', padx=(0, 8), pady=2)
        label(2, 2, 'Angolo')
        entry(2, 3, 'angolo')
        self.durata_label = label(3, 0, 'Durata max')
        self.durata_entry = entry(3, 1, 'durata')
        self.corda_sup_label = label(3, 2, 'Corda sup.')
        entry(3, 3, 'larghezza')
        label(4, 0, 'Altezza')
        entry(4, 1, 'altezza')
        label(4, 2, 'Finestre')
        self.finestre_combo = ttk.Combobox(form, textvariable=self.field_vars['finestre'],
                                           values=('1', '2', '3'), state='readonly', width=11)
        self.finestre_combo.grid(row=4, column=3, sticky='ew', padx=(0, 8), pady=2)
        self.corda_base_label = label(5, 0, 'Corda base')
        entry(5, 1, 'larghezza_inf')
        label(5, 2, 'Spost. base')
        entry(5, 3, 'spostamento_inf')
        label(6, 0, 'Traversino')
        entry(6, 1, 'traversino')
        label(6, 2, 'Tetto')
        self.tetto_combo = ttk.Combobox(form, textvariable=self.field_vars['tetto'],
                                        values=TETTO_CHOICES, state='readonly', width=11)
        self.tetto_combo.grid(row=6, column=3, sticky='ew', padx=(0, 8), pady=2)
        label(7, 0, 'Raggio sup.')
        entry(7, 1, 'raggio_sup')
        label(7, 2, 'Raggio inf.')
        entry(7, 3, 'raggio_inf')
        label(8, 0, 'Sagitta')
        self.sagitta_entry = entry(8, 1, 'sagitta')
        ttk.Label(form, text='0 = spigolo vivo · base 0 = punta',
                  foreground=STATUS_COLORS['info']).grid(row=8, column=2, columnspan=2,
                                                         sticky='w', padx=(4, 4))
        self.asym_check = ttk.Checkbutton(
            form, text='Lati indipendenti (ogni bordo si muove da solo)',
            variable=self.asym_var, command=self._on_asym_toggle)
        self.asym_check.grid(row=9, column=0, columnspan=4, sticky='w',
                             padx=4, pady=(6, 2))
        self.shift_sup_label = label(10, 0, 'Spost. sup.')
        self.shift_sup_entry = entry(10, 1, 'spostamento_sup')
        ttk.Label(form, text='attivo con lati indipendenti',
                  foreground=STATUS_COLORS['info']).grid(
                      row=10, column=2, columnspan=2, sticky='w', padx=(4, 4))
        self.hint_label = ttk.Label(form, textvariable=self.hint_var, foreground='#52606D',
                                    wraplength=400, justify='left')
        self.hint_label.grid(row=11, column=0, columnspan=4, sticky='w', padx=4, pady=(4, 0))
        self.info_label = ttk.Label(form, textvariable=self.info_var, foreground='#334E68',
                                    wraplength=400, justify='left', style='Bold.TLabel')
        self.info_label.grid(row=12, column=0, columnspan=4, sticky='w', padx=4, pady=(2, 4))

        help_text = ('Trascina i quadratini: alto = durata max, basso = altezza, '
                     'lati superiori = larghezza, quadratini arancio = base. '
                     'Con lati indipendenti ogni lato muove solo il proprio bordo. '
                     'Rotella = zoom, trascina lo sfondo = sposta.')
        ttk.Label(parent, text=help_text, foreground=STATUS_COLORS['info'],
                  wraplength=400, justify='left').pack(fill='x', pady=(8, 0))
        self._update_asym_widgets()
        self._update_misura_labels()

    def _update_misura_labels(self):
        try:
            misura = normalize_misura(self.field_vars['modo_larghezza'].get())
        except InputError:
            misura = 'corda'
        word = 'Arco' if misura == 'arco' else 'Corda'
        self.corda_sup_label.configure(text=f'{word} sup.')
        self.corda_base_label.configure(text=f'{word} base')

    def _on_modo_toggle(self, _event=None):
        if self._loading:
            return
        self._cancel_pending()
        try:
            new = normalize_misura(self.field_vars['modo_larghezza'].get())
        except InputError:
            return
        old = self._modo_prev
        if new != old:
            try:
                radius = float(str(self.cylinder_vars['alesaggio'].get()).replace(',', '.')) / 2.0
            except (TypeError, ValueError):
                radius = 0.0
            if radius > 0.0:
                for key in ('larghezza', 'larghezza_inf', 'traversino'):
                    text = self.field_vars[key].get().strip()
                    if not text:
                        continue
                    try:
                        value = float(text.replace(',', '.'))
                    except ValueError:
                        continue
                    chord = chord_from_misura(value, radius, old)
                    self._set_field(key, f'{misura_from_chord(chord, radius, new):.2f}')
        self._modo_prev = new
        self._update_misura_labels()
        self._sync_form_to_raw()
        self._apply()

    def _update_asym_widgets(self):
        asym = bool(self.asym_var.get())
        self.shift_sup_entry.configure(state='normal' if asym else 'disabled')
        self.shift_sup_label.configure(
            foreground=COLORS['ink'] if asym else STATUS_COLORS['info'])

    def _on_asym_toggle(self):
        if self._loading:
            return
        self._cancel_pending()
        if not self.asym_var.get():
            self._set_field('spostamento_sup', '0')
        elif not self.field_vars['spostamento_sup'].get().strip():
            self._set_field('spostamento_sup', '0')
        self._update_asym_widgets()
        self._sync_form_to_raw()
        self._apply()

    def _build_notebook(self, parent):
        self.notebook = ttk.Notebook(parent)
        self.notebook.pack(fill='both', expand=True)
        self.draw_tab = ttk.Frame(self.notebook)
        self.law_tab = ttk.Frame(self.notebook)
        self.summary_tab = ttk.Frame(self.notebook, padding=(8, 6))
        self.jet_tab = ttk.Frame(self.notebook, padding=(8, 4))
        self.polar_tab = ttk.Frame(self.notebook, padding=(8, 6))
        self.notebook.add(self.draw_tab, text='Disegno 1:1')
        self.notebook.add(self.law_tab, text='Legge di apertura')
        self.notebook.add(self.summary_tab, text='Riepilogo')
        self.notebook.add(self.jet_tab, text='Getto / lavaggio')
        self.notebook.add(self.polar_tab, text='Vista cilindro')

        toolbar = ttk.Frame(self.draw_tab, padding=(6, 4))
        toolbar.pack(fill='x')
        ttk.Label(toolbar, foreground=STATUS_COLORS['info'],
                  text='Rotella: zoom  ·  trascina lo sfondo: sposta  ·  quadratini: modifica').pack(
            side='left')
        zoom_box = ttk.Frame(toolbar)
        zoom_box.pack(side='right')
        ttk.Button(zoom_box, text='−', width=3,
                   command=lambda: self.zoom_by(1 / 1.25)).pack(side='left', padx=1)
        ttk.Button(zoom_box, text='+', width=3,
                   command=lambda: self.zoom_by(1.25)).pack(side='left', padx=1)
        ttk.Button(zoom_box, text='Adatta', width=7,
                   command=self.zoom_fit).pack(side='left', padx=(4, 1))
        self.zoom_label = ttk.Label(zoom_box, text='×1.00', width=7, anchor='e')
        self.zoom_label.pack(side='left', padx=(4, 2))
        self.show_legend = tk.BooleanVar(value=True)
        ttk.Checkbutton(toolbar, text='Legenda', variable=self.show_legend,
                        command=self._toggle_legend).pack(side='right', padx=(0, 10))

        self.draw_canvas = tk.Canvas(self.draw_tab, bg='#E9EDF2', highlightthickness=0)
        self.draw_canvas.pack(fill='both', expand=True, padx=6, pady=(0, 6))
        self.law_canvas = tk.Canvas(self.law_tab, bg='white', highlightthickness=0)
        self.law_canvas.pack(fill='both', expand=True, padx=6, pady=6)

        self._build_summary_tab()
        self._build_jet_tab()
        self.polar_canvas = tk.Canvas(self.polar_tab, bg='white', highlightthickness=0)
        self.polar_canvas.pack(fill='both', expand=True)

    def _build_jet_tab(self):
        controls = ttk.Frame(self.jet_tab)
        controls.pack(fill='x', pady=(0, 4))
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text='Angolo dopo il PMS', style='Bold.TLabel').grid(
            row=0, column=0, sticky='w')
        self.jet_scale = ttk.Scale(controls, from_=0.0, to=360.0,
                                   variable=self.jet_angle_var, length=220,
                                   command=self._on_jet_slider)
        self.jet_scale.grid(row=0, column=1, sticky='ew', padx=8)
        ttk.Label(controls, textvariable=self.jet_angle_text, width=6,
                  style='Bold.TLabel').grid(row=0, column=2, sticky='w')
        ttk.Checkbutton(controls, text='Frecce del flusso', variable=self.jet_flow_var,
                        command=self._draw_jet).grid(
                            row=1, column=0, columnspan=2, sticky='w', pady=(4, 0))
        buttons = ttk.Frame(controls)
        buttons.grid(row=1, column=2, sticky='e', pady=(4, 0))
        for text, value in (('PMS 0°', 0.0), ('PMI 180°', 180.0), ('360°', 360.0)):
            ttk.Button(buttons, text=text, width=8,
                       command=lambda value=value: self.set_jet_angle(value)).pack(
                           side='left', padx=(2, 0))
        self.jet_canvas = tk.Canvas(self.jet_tab, bg='white', highlightthickness=0)
        self.jet_canvas.pack(fill='both', expand=True)
        ttk.Label(self.jet_tab, textvariable=self.jet_phase_var, style='Bold.TLabel',
                  foreground='#334E68', wraplength=680, justify='left').pack(
                      fill='x', pady=(6, 0))
        ttk.Label(self.jet_tab, textvariable=self.jet_detail_var,
                  foreground=STATUS_COLORS['info'], wraplength=680, justify='left').pack(
                      fill='x', pady=(1, 0))

    def _build_summary_tab(self):
        box = ttk.LabelFrame(self.summary_tab, text='Riepilogo luci')
        box.pack(fill='both', expand=True)
        inner = ttk.Frame(box)
        inner.pack(fill='both', expand=True, padx=4, pady=4)
        columns = ('n', 'nome', 'tipo', 'angolo', 'max', 'sx', 'dx', 'centro',
                   'lati', 'min', 'note', 'area', 'media', 'pct')
        headings = {'n': '#', 'nome': 'Nome', 'tipo': 'Tipo', 'angolo': 'Ang.',
                    'max': 'Max', 'sx': 'Fx SX', 'dx': 'Fx DX', 'centro': 'Centro',
                    'lati': 'Lati', 'min': 'Min', 'area': 'Area max',
                    'media': 'Media', 'pct': '% Ø sup/base', 'note': 'Note'}
        widths = {'n': 22, 'nome': 82, 'tipo': 50, 'angolo': 34, 'max': 36,
                  'sx': 44, 'dx': 44, 'centro': 46, 'lati': 38, 'min': 38,
                  'area': 60, 'media': 38, 'pct': 74, 'note': 228}
        self.summary_tree = ttk.Treeview(inner, columns=columns, show='headings',
                                         height=9, selectmode='browse',
                                         style='Summary.Treeview')
        for column in columns:
            self.summary_tree.heading(column, text=headings[column])
            self.summary_tree.column(column, width=widths[column],
                                     anchor='w' if column in ('nome', 'note') else 'center',
                                     stretch=False)
        scroll = ttk.Scrollbar(inner, orient='vertical', command=self.summary_tree.yview)
        xscroll = ttk.Scrollbar(inner, orient='horizontal',
                                command=self.summary_tree.xview)
        self.summary_tree.configure(yscrollcommand=scroll.set,
                                    xscrollcommand=xscroll.set)
        self.summary_tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        inner.columnconfigure(0, weight=1)
        inner.rowconfigure(0, weight=1)
        for tipo, color in TYPE_COLORS.items():
            self.summary_tree.tag_configure(tipo, foreground=color)
        self.summary_tree.bind('<<TreeviewSelect>>', self._on_summary_select)
        self.summary_var = tk.StringVar(value='')
        ttk.Label(self.summary_tab, textvariable=self.summary_var, justify='left',
                  wraplength=700).pack(fill='x', pady=(8, 2))
        self.summary_extra_var = tk.StringVar(value='')
        ttk.Label(self.summary_tab, textvariable=self.summary_extra_var, justify='left',
                  foreground='#334E68', wraplength=700,
                  style='Bold.TLabel').pack(fill='x', pady=(0, 2))

    def _on_summary_select(self, _event=None):
        if self._loading:
            return
        selection = self.summary_tree.selection()
        if not selection:
            return
        try:
            index = int(selection[0][1:])
        except (ValueError, IndexError):
            return
        if index != self.current_index:
            self.select_index(index)


    def _build_status_bar(self):
        bar = ttk.Frame(self.root, padding=(10, 2, 10, 6))
        bar.grid(row=2, column=0, columnspan=2, sticky='ew')
        bar.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(bar, textvariable=self.status_var,
                                      foreground=STATUS_COLORS['info'])
        self.status_label.grid(row=0, column=0, sticky='w')
        self.warning_label = ttk.Label(bar, textvariable=self.warning_var,
                                       foreground=STATUS_COLORS['info'],
                                       wraplength=820, justify='left')
        self.warning_label.grid(row=1, column=0, sticky='w')
        actions = ttk.Frame(bar)
        actions.grid(row=0, column=1, rowspan=2, sticky='e')
        for text, command in (('Carica', self.load_dialog), ('Salva', self.save_dialog),
                              ('DXF', self.export_dxf_dialog), ('PDF 1:1', self.export_pdf_dialog)):
            ttk.Button(actions, text=text, command=command).pack(side='left', padx=(4, 0))

    def _bind_events(self):
        self.draw_canvas.bind('<Configure>', self._on_draw_resize)
        self.draw_canvas.bind('<ButtonPress-1>', self._on_press)
        self.draw_canvas.bind('<B1-Motion>', self._on_motion)
        self.draw_canvas.bind('<ButtonRelease-1>', self._on_release)
        self.draw_canvas.bind('<ButtonPress-2>', self._on_pan_press)
        self.draw_canvas.bind('<B2-Motion>', self._on_pan_motion)
        self.draw_canvas.bind('<ButtonRelease-2>', self._on_pan_release)
        self.draw_canvas.bind('<MouseWheel>', self._on_wheel)
        self.draw_canvas.bind('<Button-4>', lambda event: self.zoom_by(1.15, (event.x, event.y)))
        self.draw_canvas.bind('<Button-5>', lambda event: self.zoom_by(1 / 1.15, (event.x, event.y)))
        self.law_canvas.bind('<Configure>', lambda event: self._draw_law())
        self.jet_canvas.bind('<Configure>', lambda event: self._draw_jet())
        self.jet_canvas.bind('<Button-1>', self._on_jet_click)
        self.jet_canvas.bind('<Motion>', self._on_jet_motion)
        self.polar_canvas.bind('<Configure>', lambda event: self._draw_polar())
        self.polar_canvas.bind('<Button-1>', self._on_polar_click)
        self.polar_canvas.bind('<Motion>', self._on_polar_motion)
        self.notebook.bind('<<NotebookTabChanged>>', self._on_tab_changed)
        self.root.bind('<Control-s>', self._shortcut(self.save_dialog))
        self.root.bind('<Control-o>', self._shortcut(self.load_dialog))
        self.root.bind('<Control-e>', self._shortcut(self.export_pdf_dialog))
        self.root.bind('<Control-d>', self._shortcut(self.export_dxf_dialog))
        self.root.bind('<Control-Return>', self._shortcut(self.apply_now))
        self.root.bind('<F1>', self._shortcut(self.show_help))
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)

    @staticmethod
    def _shortcut(function):
        def handler(_event):
            function()
            return 'break'
        return handler

    # ------------------------------------------------------------ stato e applicazione
    def _first_layout(self):
        if self.drawing is not None:
            self.zoom_fit()
            self._draw_law()
            self._draw_jet()
            self._draw_polar()

    def _load_initial(self, project):
        loaded = self._set_project(project)
        if not loaded:
            self._set_project(example_project())
            self._set_status("Il progetto iniziale non era valido: caricato l'esempio.", 'warn')
        self._dirty = False

    def _set_project(self, data):
        if not isinstance(data, dict):
            raise InputError('Il progetto deve essere un oggetto JSON.')
        if 'luci' not in data and 'condotti' in data:
            data = _migrate_v1(data)
        self._cancel_pending()
        self._loading = True
        try:
            cylinder = data.get('cilindro') or {}
            for key in CYLINDER_KEYS:
                self.cylinder_vars[key].set(_display(cylinder.get(key, DEFAULT_CYLINDER[key])))
            raw_luci = data.get('luci')
            if not isinstance(raw_luci, list):
                raw_luci = []
            self.luci_raw = [dict(item) for item in raw_luci if isinstance(item, dict)]
            self.current_index = 0
            if self.luci_raw:
                self._load_form(0)
        finally:
            self._loading = False
        self._refresh_tree()
        applied = self._apply()
        if applied:
            self._set_status(f'Pronto. {len(self.book["luci"])} luci · sagoma obiettivo.', 'ok')
        return applied

    def apply_now(self, _event=None):
        self._cancel_pending()
        return self._apply()

    def _schedule_apply(self, *_args):
        if self._loading or self._applying:
            return
        self._cancel_pending()
        self._pending = self.root.after(320, self.apply_now)
        self._set_status('Modifica in corso...', 'info')

    def _cancel_pending(self):
        if self._pending is not None:
            try:
                self.root.after_cancel(self._pending)
            except tk.TclError:
                pass
            self._pending = None

    def _sync_form_to_raw(self):
        if 0 <= self.current_index < len(self.luci_raw):
            self.luci_raw[self.current_index]['asimmetrica'] = bool(self.asym_var.get())
            for key in FIELD_KEYS:
                value = self.field_vars[key].get()
                if key == 'angolo':
                    try:
                        value = normalized_angle(float(str(value).replace(',', '.')))
                    except (TypeError, ValueError):
                        pass
                self.luci_raw[self.current_index][key] = value

    def _project_input(self):
        self._sync_form_to_raw()
        return {
            'cilindro': {key: self.cylinder_vars[key].get() for key in CYLINDER_KEYS},
            'luci': [dict(raw) for raw in self.luci_raw],
        }

    def _apply(self, redraw_law=True):
        if self._applying:
            return False
        if not self.luci_raw:
            self._set_status('Errore: serve almeno una luce.', 'error')
            return False
        data = self._project_input()
        self._applying = True
        try:
            book = compute_project(data)
            drawing = build_drawing(book)
        except InputError as error:
            self._set_status(f'Errore: {error}', 'error')
            return False
        finally:
            self._applying = False
        self.book = book
        self.drawing = drawing
        self.warnings = list(book['avvisi'])
        self.luci_raw = _raw_luci(book)
        if self.current_index >= len(self.luci_raw):
            self.current_index = max(0, len(self.luci_raw) - 1)
        if redraw_law:
            self.laws = [opening_law(port, book['cilindro'], step=2.0, samples=110)
                         for port in book['luci']]
        self._refresh_tree()
        self._refresh_derived()
        self._refresh_summary()
        self._show_warnings()
        if self._auto_fit and self._drag is None:
            if (abs((self._fit_width or 0.0) - drawing['width']) > 1e-9
                    or abs((self._fit_strip or 0.0) - self._preview_height()) > 1e-9):
                self._fit_view(reset_pan=True)
        self._redraw_draw()
        if redraw_law:
            self._draw_law()
        tab = self._current_tab()
        if tab == 3:
            self._draw_jet()
        elif tab == 4:
            self._draw_polar()
        self._set_status(f'Pronto. {len(book["luci"])} luci · sagoma obiettivo aggiornata.', 'ok')
        self._dirty = True
        return True

    def _refresh_tree(self):
        self._loading = True
        try:
            for item in self.tree.get_children(''):
                self.tree.delete(item)
            book_luci = (self.book['luci']
                         if self.book and len(self.book['luci']) == len(self.luci_raw)
                         else None)
            for index, raw in enumerate(self.luci_raw):
                tipo = str(raw.get('tipo', ''))
                if book_luci is not None:
                    corda = _display(round(book_luci[index]['larghezza'], 2))
                    base = _display(round(book_luci[index]['larghezza_inf'], 2))
                else:
                    corda = _display(raw.get('larghezza', ''))
                    base = _display(raw.get('larghezza_inf', raw.get('larghezza', '')))
                values = (index + 1, str(raw.get('nome', '')), tipo,
                          _display(raw.get('angolo', '')), _display(raw.get('durata', '')),
                          corda, base)
                self.tree.insert('', 'end', iid=f'p{index}', values=values, tags=(tipo,))
            self._select_tree_index()
        finally:
            self._loading = False

    def _select_tree_index(self):
        if 0 <= self.current_index < len(self.luci_raw):
            iid = f'p{self.current_index}'
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)

    def _load_form(self, index):
        if not 0 <= index < len(self.luci_raw):
            return
        raw = dict(self.luci_raw[index])
        raw.setdefault('larghezza_inf', raw.get('larghezza', ''))
        raw.setdefault('spostamento_sup', 0.0)
        raw.setdefault('spostamento_inf', 0.0)
        raw.setdefault('modo_larghezza', 'corda')
        defaults = DEFAULT_DUCTS[0]
        try:
            asym = _as_bool(raw.get('asimmetrica', False), 'asimmetrica')
        except InputError:
            asym = False
        raw['asimmetrica'] = asym
        self._loading = True
        try:
            self.asym_var.set(asym)
            for key in FIELD_KEYS:
                value = raw.get(key, defaults.get(key, ''))
                if key == 'tetto':
                    try:
                        value = TETTO_LABELS[normalize_tetto(value)]
                    except InputError:
                        value = TETTO_LABELS['piatto']
                elif key == 'angolo':
                    try:
                        value = normalized_angle(float(str(value).replace(',', '.')))
                    except (TypeError, ValueError):
                        pass
                self.field_vars[key].set(_display(value))
        finally:
            self._loading = False
        self._update_asym_widgets()
        try:
            self._modo_prev = normalize_misura(raw.get('modo_larghezza', 'corda'))
        except InputError:
            self._modo_prev = 'corda'
        self._update_misura_labels()
        self._refresh_derived()
        self._redraw_draw()

    def _refresh_derived(self):
        if not self.book or not 0 <= self.current_index < len(self.book['luci']):
            self.info_var.set('—')
        else:
            port = self.book['luci'][self.current_index]
            text = (f"Corda sup {port['larghezza']:.1f} mm ({port['percento_sup']:.1f}% Ø) · "
                    f"base {port['larghezza_inf']:.1f} mm ({port['percento_inf']:.1f}% Ø)")
            if port['finestre'] > 1:
                bridge_word = 'traversino' if port['finestre'] == 2 else 'traversini'
                text += (f" · {port['finestre']} finestre nominale "
                         f"{port['largest_finestra_corda']:.1f} / "
                         f"reale {port['finestra_corda_reale']:.1f} mm "
                         f"({port['percento_finestra_reale']:.1f}% Ø) · {bridge_word} "
                         f"{port['traversino']:.1f} mm "
                         f"({port['percento_traversino']:.1f}% Ø"
                         f"{' ciascuno' if port['finestre'] > 2 else ''})")
            text += (f"\nArco sup {port['larghezza_arco']:.1f} mm ({port['percento_sup_arco']:.1f}% Ø) · "
                     f"base {port['larghezza_inf_arco']:.1f} mm ({port['percento_inf_arco']:.1f}% Ø)")
            shifts = []
            if abs(port['spostamento_sup']) > 1e-9:
                shifts.append(f"sup {port['spostamento_sup']:+.1f} mm")
            if abs(port['spostamento_inf']) > 1e-9:
                shifts.append(f"base {port['spostamento_inf']:+.1f} mm")
            if shifts:
                text += ' · spostata ' + ' · '.join(shifts)
            text += (f"\nSX {port['durata_sx']:.1f}° / DX {port['durata_dx']:.1f}° "
                     f"· max {port['durata']:.1f}° · lati {port['durata_lati']:.1f}°"
                     f" · min {port['durata_min']:.1f}°")
            text += (f" · area geom. {port['area_mm2']:.0f} mm² "
                     f"(proiez. corda {port['area_proiezione_mm2']:.0f} mm²)")
            if self.current_index < len(self.laws):
                law = self.laws[self.current_index]
                if law['area_max'] < port['area_mm2'] - 0.5:
                    text += f" · max scoperta {law['area_max']:.0f} mm²"
            if port['wrapped']:
                text += " · avvolge la giunzione"
            cylinder = self.book['cilindro']
            dal_pms = port['crown_top']
            dal_pmi = cylinder['corsa'] - dal_pms
            text += (f"\nCinematica {port['durata']:.1f}°: bordo sup {dal_pms:.2f} mm dal PMS "
                     f"({dal_pmi:.2f} mm dal PMI) · bordo inf {dal_pmi - port['altezza']:.2f} mm "
                     f"dal PMI · altezza libera {port['altezza']:.2f} mm")
            self.info_var.set(text)
        if self.asym_var.get():
            hint = ('Lati indipendenti: trascina un bordo superiore o un quadratino arancio '
                    'per muovere solo quel lato. La corda e lo spostamento si aggiornano '
                    'mantenendo fermo il bordo opposto; il centro nominale resta il punto '
                    'di riferimento. Tetto e sagitta restano attivi.')
        else:
            try:
                tetto = normalize_tetto(self.field_vars['tetto'].get())
            except InputError:
                tetto = 'piatto'
            hints = {
                'piatto': 'Tetto piatto: usa i raccordi superiore e inferiore.',
                'arco': 'Tetto ad arco: conta la sagitta (freccia); il raggio superiore raccorda gli spigoli alti.',
                'v': 'Tetto a V: il centro è il punto più alto; i lati scendono della sagitta.',
                'v_rovesciato': 'Tetto a V rovesciato: il centro è più basso; la durata massima è ai lati.',
                'inclinato': 'Tetto inclinato: sagitta positiva alza il lato destro, negativa il sinistro.',
            }
            hint = hints[tetto]
        finestre = self.field_vars['finestre'].get().strip()
        if finestre == '2':
            hint += ' Con 2 finestre il traversino è la fascia di materiale tenuta al centro.'
        elif finestre == '3':
            hint += (' Con 3 finestre ci sono due traversini uguali: '
                     'restano come fasce di materiale tra le finestre.')
        try:
            top = float(str(self.field_vars['larghezza'].get()).replace(',', '.'))
            base = float(str(self.field_vars['larghezza_inf'].get()).replace(',', '.'))
            shift = float(str(self.field_vars['spostamento_inf'].get()).replace(',', '.'))
        except (TypeError, ValueError):
            top = base = shift = None
        if top is not None and base is not None:
            if base < top - 1e-9:
                hint += ' Base più stretta: la luce è a V o a trapezio.'
            elif base > top + 1e-9:
                hint += ' Base più larga: la luce si allarga verso il basso.'
            if abs(shift) > 1e-9:
                hint += f' Base spostata di {shift:+.1f} mm.'
        self.hint_var.set(hint)

    def _refresh_summary(self):
        if not hasattr(self, 'summary_tree'):
            return
        luci = self.book['luci'] if self.book else []
        self._loading = True
        try:
            for item in self.summary_tree.get_children(''):
                self.summary_tree.delete(item)
            for index, port in enumerate(luci):
                notes = []
                if port['asimmetrica']:
                    notes.append('lati indipendenti')
                if port['finestre'] > 1:
                    notes.append(f"{port['finestre']} finestre · fin. "
                                 f"{port['finestra_corda_reale']:.1f} mm")
                    bridges = '' if port['finestre'] == 2 else ' ×2'
                    notes.append(f"trav. {port['percento_traversino']:.0f}% Ø{bridges}")
                if port['wrapped']:
                    notes.append('avvolge 180°')
                if abs(port['larghezza_inf'] - port['larghezza']) > 1e-9:
                    notes.append('base diversa')
                if abs(port['spostamento_sup']) > 1e-9:
                    notes.append(f"sup {port['spostamento_sup']:+.1f}")
                if abs(port['spostamento_inf']) > 1e-9:
                    notes.append(f"base {port['spostamento_inf']:+.1f}")
                media = '—'
                area_max = port['area_mm2']
                if index < len(self.laws):
                    law = self.laws[index]
                    media = f"{law['area_media']:.1f}"
                    area_max = law['area_max']
                    if port['area_mm2'] > 0.5:
                        coverage = 100.0 * law['area_max'] / port['area_mm2']
                        if coverage < 97.0:
                            notes.append(f"scoperta {coverage:.0f}%")
                values = (index + 1, port['nome'], port['tipo'],
                          f"{port['angolo']:g}°", f"{port['durata']:.1f}",
                          f"{port['durata_sx']:.1f}", f"{port['durata_dx']:.1f}",
                          f"{port['durata_centro']:.1f}", f"{port['durata_lati']:.1f}",
                          f"{port['durata_min']:.1f}", ' · '.join(notes),
                          f"{area_max:.0f}", media,
                          f"{port['percento_sup']:.0f}/{port['percento_inf']:.0f}%")
                self.summary_tree.insert('', 'end', iid=f'p{index}', values=values,
                                         tags=(port['tipo'],))
            if 0 <= self.current_index < len(luci):
                iid = f'p{self.current_index}'
                if self.summary_tree.exists(iid):
                    self.summary_tree.selection_set(iid)
                    self.summary_tree.see(iid)
        finally:
            self._loading = False

        if not luci:
            self.summary_var.set('Nessun dato valido.')
            self.summary_extra_var.set('')
            return
        cylinder = self.book['cilindro']
        total_area = sum(port['area_mm2'] for port in luci)
        max_duration = max(port['durata'] for port in luci)
        min_duration = min(port['durata_min'] for port in luci)
        text = (f"Cilindro {cylinder['alesaggio']:g} × {cylinder['corsa']:g} mm · "
                f"biella {cylinder['biella']:g} mm · piano-cielo {cylinder['piano_cielo']:g} mm · "
                f"{len(luci)} luci · area geometrica totale {total_area:.0f} mm² · "
                f"durata max {max_duration:.1f}° · minima ai lati {min_duration:.1f}°")
        if any(port['asimmetrica'] for port in luci):
            text += ' · luci con lati indipendenti (SX/DX misurati sul bordo)'
        total_areas = []
        if self.laws:
            count = min(len(law['aree']) for law in self.laws)
            total_areas = [sum(law['aree'][i] for law in self.laws) for i in range(count)]
            total_integral = sum(law['area_integrale'] for law in self.laws)
            text += (f" · area media totale {total_integral / 360.0:.1f} mm²"
                     f" · massimo simultaneo {max(total_areas):.0f} mm²")
        self.summary_var.set(text)

        parts = []
        exhaust = [port for port in luci if port['tipo'] == 'scarico']
        transfers = [port for port in luci if port['tipo'] != 'scarico']
        uncovered = ([law['area_max'] for law in self.laws]
                     if len(self.laws) == len(luci)
                     else [port['area_mm2'] for port in luci])
        if exhaust:
            parts.append(f"scarico max {max(port['durata'] for port in exhaust):g}°")
        if transfers:
            parts.append(f"travasi max {max(port['durata'] for port in transfers):g}°")
        if exhaust and transfers:
            blowdown = ((max(port['durata'] for port in exhaust)
                         - max(port['durata'] for port in transfers)) / 2.0)
            if blowdown >= 0.0:
                parts.append(f"blowdown {blowdown:.1f}°")
            else:
                parts.append(f"travasi più lunghi dello scarico di {-blowdown:.1f}°")
        exhaust_area = sum(area for area, port in zip(uncovered, luci)
                           if port['tipo'] == 'scarico')
        transfer_area = sum(area for area, port in zip(uncovered, luci)
                            if port['tipo'] != 'scarico')
        parts.append(f"area max scoperta scarico {exhaust_area:.0f} mm²")
        parts.append(f"area max scoperta travasi {transfer_area:.0f} mm²")
        parts.append(f"corda max {max(port['percento_sup'] for port in luci):.0f}% Ø")
        parts.append(f"base max {max(port['percento_inf'] for port in luci):.0f}% Ø")
        if total_areas:
            peak = max(range(len(total_areas)), key=total_areas.__getitem__)
            parts.append(f"apertura simultanea max a {self.laws[0]['angoli'][peak]:.0f}° "
                         f"dopo il PMS")
        self.summary_extra_var.set('  ·  '.join(parts))

    def _show_warnings(self):
        messages = list(self.warnings)
        if self.book and len(self.laws) == len(self.book['luci']):
            partial = []
            for law, port in zip(self.laws, self.book['luci']):
                if port['area_mm2'] > 0.5:
                    coverage = 100.0 * law['area_max'] / port['area_mm2']
                    if coverage < 95.0:
                        partial.append((port, law, coverage))
            if len(partial) == 1:
                port, law, coverage = partial[0]
                messages.append(
                    f"{port['nome']} non del tutto scoperta al PMI "
                    f"({coverage:.0f}%: {law['area_max']:.0f}/{port['area_mm2']:.0f} mm²); "
                    f"vedi Riepilogo.")
            elif partial:
                names = ', '.join(port['nome'] for port, _, _ in partial)
                messages.append(f"{len(partial)} luci non del tutto scoperte al PMI "
                                f"({names}); vedi Riepilogo.")
        if messages:
            extra = ''
            if len(messages) > 3:
                extra = f' (+{len(messages) - 3} altri)'
            self.warning_var.set('Avvisi: ' + '  ·  '.join(messages[:3]) + extra)
            self.warning_label.configure(foreground=STATUS_COLORS['warn'])
        else:
            self.warning_var.set('Nessuna sovrapposizione o apertura parziale rilevata.')
            self.warning_label.configure(foreground=STATUS_COLORS['info'])

    def _set_status(self, text, kind='info'):
        self.status_var.set(text)
        self.status_label.configure(foreground=STATUS_COLORS.get(kind, STATUS_COLORS['info']))

    # ------------------------------------------------------------ selezione e modifiche
    def select_index(self, index):
        if not 0 <= index < len(self.luci_raw):
            return False
        if not 0 <= self.current_index < len(self.luci_raw):
            self.current_index = index
            self._load_form(index)
            return True
        if index == self.current_index:
            self._select_tree_index()
            self._redraw_draw()
            return True
        self._cancel_pending()
        self._sync_form_to_raw()
        self.current_index = index
        self._load_form(index)
        self._refresh_tree()
        self._apply()
        return True

    def _on_tree_select(self, _event=None):
        if self._loading:
            return
        selection = self.tree.selection()
        if not selection:
            return
        try:
            index = int(selection[0][1:])
        except (ValueError, IndexError):
            return
        if index != self.current_index:
            self.select_index(index)

    def _unique_name(self, base):
        names = {str(raw.get('nome', '')).strip() for raw in self.luci_raw}
        if base not in names:
            return base
        counter = 2
        while f'{base} {counter}' in names:
            counter += 1
        return f'{base} {counter}'

    def add_port(self):
        self._cancel_pending()
        self._sync_form_to_raw()
        cylinder = self.book['cilindro'] if self.book else dict(DEFAULT_CYLINDER)
        radius = cylinder['alesaggio'] / 2.0
        chord = min(10.0, max(4.0, cylinder['alesaggio'] * 0.35))
        used = []
        for raw in self.luci_raw:
            try:
                used.append(float(str(raw.get('angolo', 0)).replace(',', '.')))
            except (TypeError, ValueError):
                used.append(0.0)
        candidates = list(range(-180, 181, 30))
        if not candidates:
            candidates = [0]
        if used:
            angle = max(candidates, key=lambda value: min(
                abs(normalized_angle(value - other)) for other in used))
        else:
            angle = 0.0
        angle = normalized_angle(float(angle))
        raw = dict(
            nome=self._unique_name('Nuova luce'), tipo='travaso', angolo=angle,
            durata=130.0, larghezza=chord, larghezza_inf=chord,
            spostamento_sup=0.0, spostamento_inf=0.0,
            altezza=min(12.0, max(4.0, cylinder['corsa'] * 0.5)),
            finestre=1, traversino=0.0, raggio_sup=min(2.0, chord / 4.0),
            raggio_inf=min(1.5, chord / 4.0), tetto='piatto', sagitta=0.0,
            asimmetrica=False,
        )
        self.luci_raw.append(raw)
        self.current_index = len(self.luci_raw) - 1
        self._load_form(self.current_index)
        self._refresh_tree()
        self._apply()
        return True

    def duplicate_port(self):
        if not 0 <= self.current_index < len(self.luci_raw):
            return False
        self._cancel_pending()
        self._sync_form_to_raw()
        base = dict(self.luci_raw[self.current_index])
        base['nome'] = self._unique_name(str(base.get('nome', 'Luce')) + ' copia')
        old_index = self.current_index
        try:
            base_angle = float(str(base.get('angolo', 0)).replace(',', '.'))
        except (TypeError, ValueError):
            base_angle = 0.0
        for delta in (15, -15, 30, -30, 45, -45):
            candidate = dict(base)
            candidate['angolo'] = normalized_angle(base_angle + delta)
            self.luci_raw.append(candidate)
            self.current_index = len(self.luci_raw) - 1
            self._load_form(self.current_index)
            if self._apply():
                self._refresh_tree()
                return True
            self.luci_raw.pop()
        self.current_index = old_index
        self._load_form(old_index)
        self._refresh_tree()
        self._set_status('Errore: impossibile duplicare la luce vicino alla giunzione.', 'error')
        return False

    def mirror_port(self):
        if not 0 <= self.current_index < len(self.luci_raw):
            return False
        self._cancel_pending()
        self._sync_form_to_raw()
        candidate = dict(self.luci_raw[self.current_index])
        try:
            angle = float(str(candidate.get('angolo', 0)).replace(',', '.'))
        except (TypeError, ValueError):
            angle = 0.0
        candidate['angolo'] = normalized_angle(-angle)
        try:
            shift = float(str(candidate.get('spostamento_inf', 0)).replace(',', '.'))
        except (TypeError, ValueError):
            shift = 0.0
        candidate['spostamento_inf'] = -shift
        try:
            shift_top = float(str(candidate.get('spostamento_sup', 0)).replace(',', '.'))
        except (TypeError, ValueError):
            shift_top = 0.0
        candidate['spostamento_sup'] = -shift_top
        try:
            tetto = normalize_tetto(candidate.get('tetto', 'piatto'))
        except InputError:
            tetto = 'piatto'
        if tetto == 'inclinato':
            try:
                sagitta = float(str(candidate.get('sagitta', 0)).replace(',', '.'))
            except (TypeError, ValueError):
                sagitta = 0.0
            candidate['sagitta'] = -sagitta
        name = str(candidate.get('nome', 'Luce'))
        if 'DX' in name:
            name = name.replace('DX', 'SX')
        elif 'SX' in name:
            name = name.replace('SX', 'DX')
        else:
            name = name + ' specchio'
        candidate['nome'] = self._unique_name(name)
        self.luci_raw.append(candidate)
        self.current_index = len(self.luci_raw) - 1
        self._load_form(self.current_index)
        self._refresh_tree()
        self._apply()
        return True

    def delete_port(self):
        if len(self.luci_raw) <= 1:
            self._set_status('Errore: deve restare almeno una luce.', 'warn')
            return False
        self._cancel_pending()
        self._sync_form_to_raw()
        index = self.current_index
        self.luci_raw.pop(index)
        self.current_index = min(index, len(self.luci_raw) - 1)
        self._load_form(self.current_index)
        self._refresh_tree()
        self._apply()
        return True

    def move_port(self, delta):
        target = self.current_index + delta
        if not (0 <= self.current_index < len(self.luci_raw)
                and 0 <= target < len(self.luci_raw)):
            return False
        self._cancel_pending()
        self._sync_form_to_raw()
        self.luci_raw[self.current_index], self.luci_raw[target] = (
            self.luci_raw[target], self.luci_raw[self.current_index])
        self.current_index = target
        self._refresh_tree()
        self._apply()
        return True

    def _set_field(self, key, value):
        self._loading = True
        try:
            self.field_vars[key].set(value)
        finally:
            self._loading = False

    # ------------------------------------------------------------ disegno: vista
    def _canvas_size(self):
        return (max(self.draw_canvas.winfo_width(), 120),
                max(self.draw_canvas.winfo_height(), 120))

    def _preview_height(self):
        if self.drawing is None:
            return 1.0
        if self._legend_visible():
            return self.drawing['height']
        return self.drawing['strip_h']

    def _legend_visible(self):
        return self.show_legend is not None and bool(self.show_legend.get())

    def _fit_view(self, reset_pan=False):
        if self.drawing is None:
            return
        width, height = self._canvas_size()
        margin = 24
        preview_h = self._preview_height()
        self._fit = max(min((width - 2 * margin) / self.drawing['width'],
                            (height - 2 * margin) / preview_h), 0.05)
        self._scale = self._fit
        self._zoom = 1.0
        if reset_pan or self._auto_fit:
            self._pan_x = (width - self.drawing['width'] * self._scale) / 2.0
            self._pan_y = (height - preview_h * self._scale) / 2.0
        self._fit_width = self.drawing['width']
        self._fit_strip = preview_h
        self._update_zoom_label()

    def _toggle_legend(self):
        if self.drawing is None:
            return
        self._auto_fit = True
        self._fit_view(reset_pan=True)
        self._redraw_draw()

    def zoom_fit(self):
        if self.drawing is None:
            return
        self._auto_fit = True
        self._fit_view(reset_pan=True)
        self._redraw_draw()

    def zoom_by(self, factor, anchor=None):
        if self.drawing is None:
            return
        width, height = self._canvas_size()
        if anchor is None:
            anchor = (width / 2.0, height / 2.0)
        mm_x, mm_y = self._px_to_mm(*anchor)
        new_scale = self._scale * factor
        new_zoom = new_scale / self._fit if self._fit else 1.0
        if not 0.2 <= new_zoom <= 30.0:
            return
        self._scale = new_scale
        self._zoom = new_zoom
        self._auto_fit = False
        self._pan_x = anchor[0] - mm_x * new_scale
        self._pan_y = anchor[1] - mm_y * new_scale
        self._clamp_pan()
        self._redraw_draw()
        self._update_zoom_label()

    def _update_zoom_label(self):
        self.zoom_label.configure(text=f'×{self._zoom:.2f}')

    def _clamp_pan(self):
        if self.drawing is None:
            return
        width, height = self._canvas_size()
        drawing_w = self.drawing['width'] * self._scale
        drawing_h = self._preview_height() * self._scale
        visible = 60.0
        self._pan_x = min(max(self._pan_x, visible - drawing_w), width - visible)
        self._pan_y = min(max(self._pan_y, visible - drawing_h), height - visible)

    def _mm_to_px(self, x, y):
        return self._pan_x + x * self._scale, self._pan_y + y * self._scale

    def _px_to_mm(self, x, y):
        return (x - self._pan_x) / self._scale, (y - self._pan_y) / self._scale

    def _on_draw_resize(self, _event=None):
        if self.drawing is None:
            return
        if self._auto_fit:
            self._fit_view(reset_pan=True)
        self._redraw_draw()

    def _color(self, key):
        return COLORS.get(key, key)

    def _redraw_draw(self):
        canvas = self.draw_canvas
        canvas.delete('all')
        self._canvas_port_ids = {}
        self._handle_px = []
        width, height = self._canvas_size()
        if self.drawing is None:
            canvas.create_text(width / 2.0, height / 2.0,
                               text='Nessun disegno valido: correggi i valori evidenziati.',
                               fill=STATUS_COLORS['error'], font=('Segoe UI', 11))
            return
        if self._fit_width is None:
            self._fit_view(reset_pan=True)
        self._clamp_pan()
        preview_h = self._preview_height()
        x0, y0 = self._mm_to_px(0.0, 0.0)
        x1, y1 = self._mm_to_px(self.drawing['width'], preview_h)
        canvas.create_rectangle(x0, y0, x1, y1, fill='white', outline='#C5CDD6')
        for item in self.drawing['items']:
            if item.get('role') == 'legend' and not self._legend_visible():
                continue
            self._draw_item(item)
        self._draw_selection()
        self._update_zoom_label()

    def _draw_dash(self, dash):
        if not dash:
            return None
        values = tuple(max(1, int(round(value * self._scale))) for value in dash)
        return values

    def _draw_item(self, item):
        canvas = self.draw_canvas
        kind = item['kind']
        if kind == 'line':
            x1, y1 = self._mm_to_px(item['x1'], item['y1'])
            x2, y2 = self._mm_to_px(item['x2'], item['y2'])
            canvas.create_line(x1, y1, x2, y2, fill=self._color(item['color']),
                               width=max(1.0, min(4.0, item['w'] * self._scale)),
                               dash=self._draw_dash(item.get('dash')))
            return
        if kind == 'rect':
            x0, y0 = self._mm_to_px(item['x'], item['y'])
            x1, y1 = self._mm_to_px(item['x'] + item['w'], item['y'] + item['h'])
            options = dict(
                fill=self._color(item['fill']) if item.get('fill') else '',
                outline=self._color(item['stroke']) if item.get('stroke') else '',
            )
            if item.get('stroke'):
                options['width'] = max(1.0, min(4.0, item.get('lw', 0.3) * self._scale))
            if item.get('dash'):
                options['dash'] = self._draw_dash(item['dash'])
            item_id = canvas.create_rectangle(x0, y0, x1, y1, **options)
        elif kind == 'poly':
            coordinates = []
            for x, y in item['points']:
                px, py = self._mm_to_px(x, y)
                coordinates.extend((px, py))
            options = dict(
                fill=self._color(item['fill']) if item.get('fill') else '',
                outline=self._color(item['stroke']) if item.get('stroke') else '',
            )
            if item.get('stroke'):
                options['width'] = max(1.0, min(4.0, item.get('lw', 0.4) * self._scale))
            item_id = canvas.create_polygon(coordinates, **options)
        else:
            px, py = self._mm_to_px(item['x'], item['y'])
            size = max(6.0, item['size'] * self._scale * 0.95)
            py -= item['size'] * self._scale * 0.32
            anchor = {'w': 'w', 'c': 'center', 'e': 'e'}.get(item['anchor'], 'w')
            font = ('Segoe UI', -int(round(size)), 'bold' if item['bold'] else 'normal')
            item_id = canvas.create_text(px, py, text=item['text'], anchor=anchor,
                                         fill=self._color(item['color']), font=font)
        duct = item.get('duct')
        if duct is not None and item.get('role') in ('port', 'tag'):
            self._canvas_port_ids[item_id] = duct

    def _draw_selection(self):
        if not self.book or not 0 <= self.current_index < len(self.book['luci']):
            return
        canvas = self.draw_canvas
        for item in self.drawing['items']:
            if item.get('role') != 'port' or item.get('duct') != self.current_index:
                continue
            coordinates = []
            for x, y in item['points']:
                px, py = self._mm_to_px(x, y)
                coordinates.extend((px, py))
            canvas.create_polygon(coordinates, fill='', outline=COLORS['accent'], width=2.4)
        port = self.book['luci'][self.current_index]
        width = self.drawing['width']
        outline = [point for window in port['windows'] for point in window['outline']]
        top_y = min(point[1] for point in outline)
        top_candidates = [point[0] for point in outline if point[1] <= top_y + 1e-6]
        window_centers = [window['top_center_x'] for window in port['windows']]
        top_x = min(top_candidates,
                    key=lambda value: min(abs(wrap_delta(value - center, width))
                                          for center in window_centers))
        first = port['windows'][0]
        last = port['windows'][-1]
        base_left_x = first['bottom_left_x']
        base_right_x = last['bottom_right_x']
        left_px, _ = self._mm_to_px(base_left_x, port['bottom_y'])
        right_px, _ = self._mm_to_px(base_right_x, port['bottom_y'])
        if abs(right_px - left_px) < 18.0:
            mid_px, _ = self._mm_to_px(port['base_center_x'], port['bottom_y'])
            base_left_x = (mid_px - 14.0 - self._pan_x) / self._scale
            base_right_x = (mid_px + 14.0 - self._pan_x) / self._scale
        positions = (
            ('top', top_x, top_y),
            ('bottom', port['base_center_x'], port['bottom_y']),
            ('left', first['side_left_x'], first['side_left_y']),
            ('right', last['side_right_x'], last['side_right_y']),
            ('base_left', base_left_x, first['bottom_left_y']),
            ('base_right', base_right_x, last['bottom_right_y']),
        )
        for name, x, y in positions:
            px, py = self._mm_to_px(x % width, y)
            is_base = name.startswith('base_')
            canvas.create_rectangle(
                px - 5, py - 5, px + 5, py + 5,
                fill='#FDF2E3' if is_base else 'white',
                outline='#B7791F' if is_base else COLORS['accent'], width=2)
            self._handle_px.append((name, px, py))

    def _handle_canvas_position(self, name):
        for handle, x, y in self._handle_px:
            if handle == name:
                return x, y
        return None

    def _hit_handle(self, x, y):
        for name, px, py in self._handle_px:
            if math.hypot(px - x, py - y) <= 9.0:
                return name
        return None

    def _port_at(self, x, y):
        for item_id in reversed(self.draw_canvas.find_overlapping(x - 2, y - 2, x + 2, y + 2)):
            if item_id in self._canvas_port_ids:
                return self._canvas_port_ids[item_id]
        return None

    # ------------------------------------------------------------ disegno: mouse
    def _on_press(self, event):
        if self.drawing is None:
            return
        handle = self._hit_handle(event.x, event.y)
        if handle:
            port = self.book['luci'][self.current_index]
            x_mm, y_mm = self._px_to_mm(event.x, event.y)
            radius = self.book['cilindro']['alesaggio'] / 2.0
            center_x = x_of_angle(port['angolo'], self.book['cilindro']['alesaggio'])
            bridge_half = port['ponte_arco'] / 2.0
            bridge_total_half = bridge_half * (port['finestre'] - 1)
            top_min_half = bridge_total_half + 0.5 if port['finestre'] > 1 else 0.25
            base_min_half = bridge_total_half + 0.5 if port['finestre'] > 1 else 0.0
            self._drag = dict(
                handle=handle, x0=x_mm, y0=y_mm, top0=port['top_y'],
                bottom0=port['bottom_y'], center_x=center_x,
                top_center_x=port['top_center_x'], base_center_x=port['base_center_x'],
                top_half=port['larghezza_arco'] / 2.0,
                base_half=port['larghezza_inf_arco'] / 2.0,
                top_min_half=top_min_half, base_min_half=base_min_half,
                max_half=radius * math.radians(89.5),
                width=self.drawing['width'],
            )
            self.draw_canvas.configure(
                cursor='sb_v_double_arrow' if handle in ('top', 'bottom')
                else 'sb_h_double_arrow')
            return 'break'
        port = self._port_at(event.x, event.y)
        if port is not None:
            self.select_index(port)
            return 'break'
        self._pan = dict(x0=event.x, y0=event.y, pan_x=self._pan_x, pan_y=self._pan_y)
        self._auto_fit = False
        self.draw_canvas.configure(cursor='fleur')
        return 'break'

    def _on_motion(self, event):
        if self._drag:
            self._drag_to(event.x, event.y)
            return 'break'
        if self._pan:
            self._pan_x = self._pan['pan_x'] + (event.x - self._pan['x0'])
            self._pan_y = self._pan['pan_y'] + (event.y - self._pan['y0'])
            self._clamp_pan()
            self._redraw_draw()
            return 'break'
        handle = self._hit_handle(event.x, event.y)
        if handle:
            cursor = ('sb_v_double_arrow' if handle in ('top', 'bottom')
                      else 'sb_h_double_arrow')
        elif self._port_at(event.x, event.y) is not None:
            cursor = 'hand2'
        else:
            cursor = 'arrow'
        if str(self.draw_canvas.cget('cursor')) != cursor:
            self.draw_canvas.configure(cursor=cursor)
        return None

    def _drag_to(self, x, y):
        if not self._drag or not self.book:
            return
        x_mm, y_mm = self._px_to_mm(x, y)
        cylinder = self.book['cilindro']
        handle = self._drag['handle']
        try:
            if handle == 'top':
                new_top = self._drag['top0'] + (y_mm - self._drag['y0'])
                depth = min(max(new_top - cylinder['piano_cielo'], 0.02),
                            cylinder['corsa'] - 0.02)
                duration = duration_for_crown_height(depth, cylinder['corsa'],
                                                     cylinder['biella'])
                self._set_field('durata', f'{duration:.1f}')
            elif handle == 'bottom':
                new_bottom = self._drag['bottom0'] + (y_mm - self._drag['y0'])
                height = new_bottom - self._drag['top0']
                limit = (cylinder['piano_cielo'] + cylinder['corsa']
                         + PORT_EXTRA_BELOW_BDC - self._drag['top0'] - 0.01)
                height = min(max(height, 0.5), limit)
                self._set_field('altezza', f'{height:.2f}')
            else:
                radius = cylinder['alesaggio'] / 2.0
                is_base = handle.startswith('base_')
                delta = wrap_delta(x_mm - self._drag['x0'], self._drag['width'])
                if is_base:
                    center = self._drag['base_center_x']
                    half = self._drag['base_half']
                    min_half = self._drag['base_min_half']
                    field = 'larghezza_inf'
                    shift_field = 'spostamento_inf'
                else:
                    center = self._drag['top_center_x']
                    half = self._drag['top_half']
                    min_half = self._drag['top_min_half']
                    field = 'larghezza'
                    shift_field = 'spostamento_sup'
                right_side = handle in ('right', 'base_right')
                if self.asym_var.get():
                    fixed_edge = center - half if right_side else center + half
                    dragged_edge = (center + half if right_side
                                    else center - half) + delta
                    new_half = abs(dragged_edge - fixed_edge) / 2.0
                    new_half = min(max(new_half, min_half), self._drag['max_half'])
                    new_center = (fixed_edge + new_half if right_side
                                  else fixed_edge - new_half)
                    shift = wrap_delta(new_center - self._drag['center_x'],
                                       self._drag['width'])
                    self._set_field(shift_field, f'{shift:.2f}')
                else:
                    new_half = half + delta if right_side else half - delta
                    new_half = min(max(new_half, min_half), self._drag['max_half'])
                theta = min(new_half / radius, math.radians(89.5))
                chord = 2.0 * radius * math.sin(theta)
                misura = normalize_misura(self.field_vars['modo_larghezza'].get())
                value = misura_from_chord(chord, radius, misura)
                self._set_field(field, f'{max(0.0, value):.2f}')
        except (InputError, ZeroDivisionError):
            return
        if self._apply(redraw_law=False):
            self._set_status('Trascinamento in corso...', 'info')

    def _on_release(self, _event):
        if self._drag:
            self._drag = None
            self._apply()
        self._pan = None
        self.draw_canvas.configure(cursor='arrow')
        return 'break'

    def _on_pan_press(self, event):
        if self.drawing is None:
            return
        self._pan = dict(x0=event.x, y0=event.y, pan_x=self._pan_x, pan_y=self._pan_y)
        self._auto_fit = False
        self.draw_canvas.configure(cursor='fleur')

    def _on_pan_motion(self, event):
        if not self._pan:
            return
        self._pan_x = self._pan['pan_x'] + (event.x - self._pan['x0'])
        self._pan_y = self._pan['pan_y'] + (event.y - self._pan['y0'])
        self._clamp_pan()
        self._redraw_draw()

    def _on_pan_release(self, _event):
        self._pan = None
        self.draw_canvas.configure(cursor='arrow')

    def _on_wheel(self, event):
        self.zoom_by(1.15 if event.delta > 0 else 1 / 1.15, (event.x, event.y))
        return 'break'

    # ------------------------------------------------------------ legge di apertura
    def _current_tab(self):
        try:
            return self.notebook.index(self.notebook.select())
        except tk.TclError:
            return 0

    def _on_tab_changed(self, _event=None):
        selected = self._current_tab()
        if selected == 1:
            self.root.after_idle(self._draw_law)
        elif selected == 2:
            self.root.after_idle(self._refresh_summary)
        elif selected == 3:
            self.root.after_idle(self._draw_jet)
        elif selected == 4:
            self.root.after_idle(self._draw_polar)

    def _draw_law(self):
        canvas = self.law_canvas
        canvas.delete('all')
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        if not self.book or not self.laws:
            canvas.create_text(width / 2.0, height / 2.0, text='Nessun dato valido',
                               fill=STATUS_COLORS['info'], font=('Segoe UI', 11))
            return
        if width < 260 or height < 180:
            return
        left = 60
        top = 62
        bottom = 56
        legend_w = min(200, max(150, width * 0.24))
        x1 = width - legend_w
        y1 = height - bottom
        area_max = max(law['area_max'] for law in self.laws)
        total_angles = []
        total_areas = []
        if len(self.laws) > 1:
            count = min(len(law['aree']) for law in self.laws)
            total_angles = self.laws[0]['angoli'][:count]
            total_areas = [sum(law['aree'][i] for law in self.laws) for i in range(count)]
            area_max = max(area_max, max(total_areas))
        ceiling = _nice_ceiling(area_max) if area_max > 0 else 1.0

        def px(angle):
            return left + (x1 - left) * angle / 360.0

        def py(area):
            return y1 - (y1 - top) * area / ceiling

        canvas.create_text(left, 18, anchor='w',
                           text='Legge di apertura - area scoperta dal pistone',
                           font=('Segoe UI', 12, 'bold'), fill=COLORS['ink'])
        canvas.create_text(left, 37, anchor='w',
                           text='Angolo di manovella dopo il PMS · area geometrica delle luci · '
                                'tratteggio = somma di tutte le luci',
                           font=('Segoe UI', 9), fill=COLORS['dim'])
        canvas.create_rectangle(left, top, x1, y1, outline='#C9D2DB')
        for angle in range(0, 361, 30):
            x = px(angle)
            canvas.create_line(x, top, x, y1, fill='#E7EBEF')
            canvas.create_text(x, y1 + 14, text=f'{angle}°', font=('Segoe UI', 8),
                               fill=COLORS['dim'])
        for step in range(5):
            value = ceiling * step / 4.0
            y = py(value)
            canvas.create_line(left - 5, y, x1, y, fill='#E7EBEF')
            canvas.create_text(left - 8, y, text=f'{value:g}', anchor='e',
                               font=('Segoe UI', 8), fill=COLORS['dim'])
        canvas.create_line(left, top, left, y1, fill=COLORS['dim'])
        canvas.create_line(left, y1, x1, y1, fill=COLORS['dim'])
        canvas.create_text(left - 8, top - 12, text='mm²', anchor='e',
                           font=('Segoe UI', 8, 'bold'), fill=COLORS['dim'])

        order = list(range(len(self.laws)))
        if self.current_index in order:
            order.remove(self.current_index)
            order.append(self.current_index)
        for index in order:
            law = self.laws[index]
            port = self.book['luci'][index]
            points = []
            for angle, area in zip(law['angoli'], law['aree']):
                points.extend((px(angle), py(area)))
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            selected = index == self.current_index
            if selected and points:
                polygon = [px(0), py(0)] + points + [px(360), py(0)]
                canvas.create_polygon(polygon, fill=TYPE_FILLS.get(port['tipo'], 'white'),
                                      outline='')
            canvas.create_line(points, fill=color, width=2.6 if selected else 1.6,
                               smooth=True)

        if total_areas and len(total_areas) == len(total_angles):
            points = []
            for angle, area in zip(total_angles, total_areas):
                points.extend((px(angle), py(area)))
            canvas.create_line(points, fill=COLORS['ink'], width=2.6, dash=(6, 3),
                               smooth=True)

        if 0 <= self.current_index < len(self.laws):
            law = self.laws[self.current_index]
            for angle, label in ((law['apertura'], 'APRE'), (law['chiusura'], 'CHIUDE')):
                x = px(angle)
                canvas.create_line(x, top, x, y1, fill=COLORS['accent'], dash=(4, 3))
                if angle < 180:
                    canvas.create_text(x + 5, top + 10, text=f'{label} {angle:.1f}°',
                                       anchor='w', font=('Segoe UI', 8, 'bold'),
                                       fill=COLORS['accent'])
                else:
                    canvas.create_text(x - 5, top + 10, text=f'{label} {angle:.1f}°',
                                       anchor='e', font=('Segoe UI', 8, 'bold'),
                                       fill=COLORS['accent'])
            summary = (f"centro {law['durata_centro']:.0f}° · lati {law['durata_lati']:.1f}°"
                       f" · min {law['durata_min']:.1f}° · area max {law['area_max']:.0f} mm²"
                       f" · media {law['area_media']:.0f} mm²")
            canvas.create_text(left, height - 30, anchor='w', text=summary,
                               font=('Segoe UI', 9), fill=COLORS['ink'],
                               width=x1 - left)

        canvas.create_text(x1 + 14, top - 12, anchor='w', text='Luci',
                           font=('Segoe UI', 9, 'bold'), fill=COLORS['ink'])
        legend_y = top + 4
        reserved = 38 if total_areas else 0
        rows = max(1, int((y1 - top - reserved) / 34))
        for index in range(min(len(self.laws), rows)):
            law = self.laws[index]
            port = self.book['luci'][index]
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            selected = index == self.current_index
            canvas.create_line(x1 + 14, legend_y + 6, x1 + 34, legend_y + 6, fill=color,
                               width=3 if selected else 2)
            name = port['nome'] if len(port['nome']) <= 18 else port['nome'][:17] + '...'
            canvas.create_text(x1 + 40, legend_y, anchor='w', text=f'{index + 1}. {name}',
                               font=('Segoe UI', 9, 'bold' if selected else 'normal'),
                               fill=color)
            canvas.create_text(x1 + 40, legend_y + 14, anchor='w',
                               text=f"{law['durata_lati']:.0f}° lati · "
                                    f"{law['durata_min']:.0f}° min",
                               font=('Segoe UI', 8), fill=COLORS['dim'])
            legend_y += 34
        if len(self.laws) > rows:
            canvas.create_text(x1 + 40, legend_y, anchor='w',
                               text=f'+ altre {len(self.laws) - rows} luci',
                               font=('Segoe UI', 8), fill=COLORS['dim'])
        if total_areas:
            total_mean = sum(law['area_integrale'] for law in self.laws) / 360.0
            total_y = y1 - 12
            canvas.create_line(x1 + 14, total_y - 6, x1 + 34, total_y - 6,
                               fill=COLORS['ink'], width=2.6, dash=(6, 3))
            canvas.create_text(x1 + 40, total_y - 13, anchor='w', text='Totale luci',
                               font=('Segoe UI', 9, 'bold'), fill=COLORS['ink'])
            canvas.create_text(x1 + 40, total_y, anchor='w',
                               text=f'{max(total_areas):.0f} mm² max · {total_mean:.0f} media',
                               font=('Segoe UI', 8), fill=COLORS['dim'])

    @staticmethod
    def _polar_arc(canvas, cx, cy, radius, span, color, width=3, dash=None):
        options = dict(start=90.0 - span[1], extent=span[1] - span[0], style='arc',
                       outline=color, width=width)
        if dash:
            options['dash'] = dash
        return canvas.create_arc(cx - radius, cy - radius, cx + radius, cy + radius,
                                 **options)

    @staticmethod
    def _area_at_angle(law, angle):
        angles = law.get('angoli') or []
        areas = law.get('aree') or []
        if not angles or not areas:
            return 0.0
        if angle <= angles[0]:
            return float(areas[0])
        if angle >= angles[-1]:
            return float(areas[-1])
        low, high = 0, len(angles) - 1
        while low + 1 < high:
            middle = (low + high) // 2
            if angles[middle] <= angle:
                low = middle
            else:
                high = middle
        span = angles[high] - angles[low]
        if span <= 1e-12:
            return float(areas[low])
        ratio = (angle - angles[low]) / span
        return areas[low] + (areas[high] - areas[low]) * ratio

    def _draw_bore_frame(self, canvas, cx, cy, radius, band, exhaust_label=True):
        inner = max(radius - band, 10.0)
        canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                           outline=COLORS['ink'], width=2)
        canvas.create_oval(cx - inner, cy - inner, cx + inner, cy + inner,
                           outline='#C9D2DB', width=1)
        for angle in range(0, 181, 30):
            values = (angle,) if angle in (0, 180) else (angle, -angle)
            for value in values:
                radians = math.radians(90.0 - value)
                cos_a, sin_a = math.cos(radians), math.sin(radians)
                canvas.create_line(cx, cy, cx + (inner - 4.0) * cos_a,
                                   cy - (inner - 4.0) * sin_a, fill='#F0F3F6')
        for angle in range(0, 181, 15):
            values = (angle,) if angle in (0, 180) else (angle, -angle)
            for value in values:
                radians = math.radians(90.0 - value)
                cos_a, sin_a = math.cos(radians), math.sin(radians)
                canvas.create_line(cx + (radius + 3.0) * cos_a,
                                   cy - (radius + 3.0) * sin_a,
                                   cx + (radius + 10.0) * cos_a,
                                   cy - (radius + 10.0) * sin_a,
                                   fill=COLORS['dim'])
                if value % 30 == 0 and value not in (0, 180):
                    canvas.create_text(cx + (radius + 22.0) * cos_a,
                                       cy - (radius + 22.0) * sin_a,
                                       text=f'{value}°', font=('Segoe UI', 8),
                                       fill=COLORS['dim'], anchor='center')
        canvas.create_line(cx, cy - radius - 8.0, cx, cy - radius - 34.0,
                           fill=COLORS['accent'], width=2, arrow='last')
        if exhaust_label:
            canvas.create_text(cx, cy - radius - 40.0, text='SCARICO 0°',
                               font=('Segoe UI', 8, 'bold'), fill=COLORS['accent'],
                               anchor='s')
        canvas.create_line(cx, cy + radius + 6.0, cx, cy + radius + 16.0,
                           fill=COLORS['ink'], width=2)
        canvas.create_text(cx, cy + radius + 22.0, text='FRONTE 180°',
                           font=('Segoe UI', 8, 'bold'), fill=COLORS['ink'], anchor='n')

    def _draw_polar(self):
        canvas = self.polar_canvas
        canvas.delete('all')
        self._polar_port_ids = {}
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        if not self.book:
            canvas.create_text(width / 2.0, height / 2.0, text='Nessun dato valido',
                               fill=STATUS_COLORS['info'], font=('Segoe UI', 11))
            return
        if width < 360 or height < 260:
            return
        luci = self.book['luci']
        cylinder = self.book['cilindro']
        legend_w = min(290, max(220, width * 0.30))
        top_margin = 96.0
        bottom_margin = 44.0
        available_h = height - top_margin - bottom_margin
        radius = max(44.0, min(available_h / 2.0 - 10.0,
                               (width - legend_w - 96.0) / 2.0))
        cx = (width - legend_w) / 2.0 + 8.0
        cy = top_margin + available_h / 2.0
        x1 = width - legend_w
        band = max(14.0, min(26.0, radius * 0.16))
        inner = radius - band
        self._polar_geometry = dict(cx=cx, cy=cy, radius=radius, band=band, x1=x1)

        canvas.create_text(16, 18, anchor='w', text='Vista dall\'alto del cilindro',
                           font=('Segoe UI', 12, 'bold'), fill=COLORS['ink'])
        canvas.create_text(16, 38, anchor='w',
                           text=f"Ø {cylinder['alesaggio']:g} mm · 0° = scarico in alto · "
                                f"180° = fronte scarico in basso · clicca un arco",
                           font=('Segoe UI', 9), fill=COLORS['dim'],
                           width=max(x1 - 32.0, 200.0))
        self._draw_bore_frame(canvas, cx, cy, radius, band)
        canvas.create_oval(cx - (radius - band / 2.0), cy - (radius - band / 2.0),
                           cx + (radius - band / 2.0), cy + (radius - band / 2.0),
                           outline='#EEF2F6', width=band)

        order = sorted(range(len(luci)), key=lambda item: item == self.current_index)
        for index in order:
            port = luci[index]
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            fill = TYPE_FILLS.get(port['tipo'], '#F5F7FA')
            selected = index == self.current_index
            for span in port['spans']:
                if span[1] - span[0] <= 1e-9:
                    continue
                self._polar_arc(canvas, cx, cy, radius - band / 2.0, span, fill,
                                width=band)
                item = self._polar_arc(canvas, cx, cy, radius - 1.5, span, color,
                                       width=8 if selected else 4)
                self._polar_port_ids[item] = index
                if selected:
                    halo = self._polar_arc(canvas, cx, cy, radius + 4.0, span,
                                           COLORS['accent'], width=2, dash=(3, 2))
                    self._polar_port_ids[halo] = index
            base_changed = (abs(port['larghezza_inf'] - port['larghezza']) > 1e-9
                            or abs(port['spostamento_inf']) > 1e-9)
            if base_changed:
                for span in port['spans_bottom']:
                    if span[1] - span[0] > 1e-9:
                        item = self._polar_arc(canvas, cx, cy,
                                               max(inner - 6.0, 12.0), span, color,
                                               width=2, dash=(4, 3))
                        self._polar_port_ids[item] = index
            radians = math.radians(90.0 - port['angolo'])
            lx = cx + (inner - 17.0) * math.cos(radians)
            ly = cy - (inner - 17.0) * math.sin(radians)
            canvas.create_oval(lx - 9, ly - 9, lx + 9, ly + 9, fill='white',
                               outline=color if selected else '#D5DCE3',
                               width=2 if selected else 1)
            canvas.create_text(lx, ly, text=str(index + 1),
                               font=('Segoe UI', 9, 'bold' if selected else 'normal'),
                               fill=color)
            if selected and port['asimmetrica']:
                edges = ((port['spans'][0][0], 'SX', port['durata_sx']),
                         (port['spans'][-1][1], 'DX', port['durata_dx']))
                for edge, label, value in edges:
                    radians = math.radians(90.0 - edge)
                    cos_a, sin_a = math.cos(radians), math.sin(radians)
                    canvas.create_line(cx + (radius + 8.0) * cos_a,
                                       cy - (radius + 8.0) * sin_a,
                                       cx + (radius + 26.0) * cos_a,
                                       cy - (radius + 26.0) * sin_a,
                                       fill=color, width=1)
                    lx = cx + (radius + 34.0) * cos_a
                    ly = cy - (radius + 34.0) * sin_a
                    anchor = 'w' if cos_a > 0.3 else ('e' if cos_a < -0.3 else 'center')
                    canvas.create_text(lx, ly, text=f'{label} {value:.0f}°',
                                       font=('Segoe UI', 8, 'bold'), fill=color,
                                       anchor=anchor)

        selected_port = (luci[self.current_index]
                         if 0 <= self.current_index < len(luci) else luci[0])
        selected_color = TYPE_COLORS.get(selected_port['tipo'], COLORS['ink'])
        half = max(inner * 0.86, 50.0)
        canvas.create_rectangle(cx - half, cy - 48.0, cx + half, cy + 43.0,
                                fill='white', outline='')
        canvas.create_text(cx, cy - 29.0,
                           text=f"{self.current_index + 1}. {selected_port['nome']}",
                           font=('Segoe UI', 10, 'bold'), fill=selected_color)
        first = (f"SX {selected_port['durata_sx']:.1f}° · "
                 f"DX {selected_port['durata_dx']:.1f}° · "
                 f"max {selected_port['durata']:.1f}°")
        second = (f"lati {selected_port['durata_lati']:.1f}° · "
                  f"min {selected_port['durata_min']:.1f}°")
        shifts = []
        if abs(selected_port['spostamento_sup']) > 1e-9:
            shifts.append(f"sup {selected_port['spostamento_sup']:+.1f}")
        if abs(selected_port['spostamento_inf']) > 1e-9:
            shifts.append(f"base {selected_port['spostamento_inf']:+.1f}")
        if shifts:
            second += ' · spost. ' + ' / '.join(shifts)
        canvas.create_text(cx, cy - 7.0, text=first, font=('Segoe UI', 9),
                           fill=COLORS['ink'])
        canvas.create_text(cx, cy + 10.0, text=second, font=('Segoe UI', 8),
                           fill=COLORS['dim'])
        canvas.create_text(cx, cy + 28.0,
                           text=(f"corda {selected_port['larghezza']:.1f} mm "
                                 f"({selected_port['percento_sup']:.1f}% Ø) · base "
                                 f"{selected_port['larghezza_inf']:.1f} mm "
                                 f"({selected_port['percento_inf']:.1f}% Ø)"),
                           font=('Segoe UI', 8), fill=COLORS['dim'],
                           width=max(half * 1.8, 100.0))

        canvas.create_text(x1 + 14, 18, anchor='w', text='Luci',
                           font=('Segoe UI', 10, 'bold'), fill=COLORS['ink'])
        canvas.create_text(x1 + 14, 38, anchor='w',
                           text='anello = corda sup. · tratteggio interno = base · '
                                '% sull\'alesaggio',
                           font=('Segoe UI', 8), fill=COLORS['dim'],
                           width=legend_w - 24)
        legend_y = 90
        row_h = 88
        rows = max(1, int((height - legend_y - 38) / row_h))
        for index in range(min(len(luci), rows)):
            port = luci[index]
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            selected = index == self.current_index
            canvas.create_line(x1 + 14, legend_y + 7, x1 + 34, legend_y + 7,
                               fill=color, width=6 if selected else 3)
            name = port['nome'] if len(port['nome']) <= 20 else port['nome'][:19] + '...'
            canvas.create_text(x1 + 40, legend_y, anchor='w',
                               text=f'{index + 1}. {name}',
                               font=('Segoe UI', 9, 'bold' if selected else 'normal'),
                               fill=color)
            canvas.create_text(x1 + 40, legend_y + 17, anchor='w',
                               text=f"{port['tipo']} · {port['angolo']:g}°",
                               font=('Segoe UI', 8), fill=COLORS['dim'])
            if port['asimmetrica']:
                canvas.create_text(
                    x1 + 40, legend_y + 35, anchor='w',
                    text='lati indipendenti',
                    font=('Segoe UI', 8), fill=COLORS['dim'])
                canvas.create_text(
                    x1 + 40, legend_y + 53, anchor='w',
                    text=(f"SX {port['durata_sx']:.1f}° / DX {port['durata_dx']:.1f}° "
                          f"· max {port['durata']:.1f}°"),
                    font=('Segoe UI', 8), fill=COLORS['dim'])
                corda_y = legend_y + 71
            else:
                canvas.create_text(
                    x1 + 40, legend_y + 35, anchor='w',
                    text=(f"{port['durata']:g}° max · "
                          f"{port['durata_lati']:.1f}° lati"),
                    font=('Segoe UI', 8), fill=COLORS['dim'])
                corda_y = legend_y + 53
            canvas.create_text(x1 + 40, corda_y, anchor='w',
                               text=(f"corda {port['larghezza']:.1f} mm "
                                     f"({port['percento_sup']:.0f}% Ø)"),
                               font=('Segoe UI', 8), fill=COLORS['dim'])
            legend_y += row_h
        if len(luci) > rows:
            canvas.create_text(x1 + 40, legend_y, anchor='w',
                               text=f'+ altre {len(luci) - rows} luci',
                               font=('Segoe UI', 8), fill=COLORS['dim'])
        canvas.create_text(x1 + 14, height - 16, anchor='w',
                           text='Clicca un arco per selezionare la luce.',
                           font=('Segoe UI', 8), fill=STATUS_COLORS['info'],
                           width=legend_w - 24)

    def _on_polar_click(self, event):
        for item_id in reversed(self.polar_canvas.find_overlapping(
                event.x - 3, event.y - 3, event.x + 3, event.y + 3)):
            if item_id in self._polar_port_ids:
                self.select_index(self._polar_port_ids[item_id])
                return 'break'
        return None

    def _on_polar_motion(self, event):
        over = any(item in self._polar_port_ids
                   for item in self.polar_canvas.find_overlapping(
                       event.x - 3, event.y - 3, event.x + 3, event.y + 3))
        self.polar_canvas.configure(cursor='hand2' if over else 'arrow')

    # ------------------------------------------------------------ getto e lavaggio
    def set_jet_angle(self, value):
        self.jet_angle_var.set(float(value))
        self._on_jet_slider()

    def _on_jet_slider(self, _value=None):
        angle = max(0.0, min(360.0, float(self.jet_angle_var.get())))
        self.jet_angle_text.set(f'{angle:.0f}°')
        if getattr(self, 'jet_canvas', None) is not None:
            self._draw_jet()

    def _jet_phase_text(self, angle, exhaust_open, transfer_open):
        if not exhaust_open and not transfer_open:
            return 'Tutte le luci chiuse: compressione o espansione.'
        if exhaust_open and not transfer_open:
            if angle <= 180.0:
                return ('Blowdown: lo scarico evacua i gas bruciati prima '
                        'dell\'apertura dei travasi.')
            return ('Scarico residuo: i travasi sono chiusi, lo scarico continua '
                    'a evacuare (possibile perdita di carica fresca).')
        if transfer_open and not exhaust_open:
            return ('Travasi aperti senza scarico: la carica fresca entra nel '
                    'cilindro senza lavaggio.')
        return ('Lavaggio: scarico e travasi aperti insieme; il flusso fresco '
                'spinge i gas bruciati verso lo scarico.')

    def _draw_jet(self):
        canvas = self.jet_canvas
        canvas.delete('all')
        self._jet_port_ids = {}
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        if not self.book or not self.laws:
            canvas.create_text(width / 2.0, height / 2.0, text='Nessun dato valido',
                               fill=STATUS_COLORS['info'], font=('Segoe UI', 11))
            return
        if width < 360 or height < 260:
            return
        luci = self.book['luci']
        cylinder = self.book['cilindro']
        angle = max(0.0, min(360.0, float(self.jet_angle_var.get())))
        self.jet_angle_text.set(f'{angle:.0f}°')
        legend_w = min(300, max(220, width * 0.31))
        top_margin = 96.0
        bottom_margin = 44.0
        available_h = height - top_margin - bottom_margin
        radius = max(44.0, min(available_h / 2.0 - 12.0,
                               (width - legend_w - 96.0) / 2.0))
        cx = (width - legend_w) / 2.0 + 8.0
        cy = top_margin + available_h / 2.0
        x1 = width - legend_w
        band = max(14.0, min(24.0, radius * 0.15))
        inner = radius - band
        self._jet_geometry = dict(cx=cx, cy=cy, radius=radius, band=band, x1=x1)

        canvas.create_text(16, 18, anchor='w', text='Getto delle luci e lavaggio',
                           font=('Segoe UI', 12, 'bold'), fill=COLORS['ink'])
        canvas.create_text(16, 38, anchor='w',
                           text=('Vista dall\'alto · apertura = % dell\'area massima '
                                 'scoperta · frecce = traiettoria qualitativa'),
                           font=('Segoe UI', 9), fill=COLORS['dim'],
                           width=max(x1 - 32.0, 200.0))
        self._draw_bore_frame(canvas, cx, cy, radius, band, exhaust_label=False)
        canvas.create_text(cx + 12, cy - radius - 10, anchor='w', text='SCARICO 0°',
                           font=('Segoe UI', 8, 'bold'), fill=COLORS['accent'])
        canvas.create_oval(cx - (radius - band / 2.0), cy - (radius - band / 2.0),
                           cx + (radius - band / 2.0), cy + (radius - band / 2.0),
                           outline='#EEF2F6', width=band)

        open_areas = []
        open_fractions = []
        for index, port in enumerate(luci):
            law = self.laws[index] if index < len(self.laws) else None
            area = self._area_at_angle(law, angle) if law else 0.0
            reference = max(law['area_max'], 1e-9) if law else max(port['area_mm2'], 1e-9)
            fraction = max(0.0, min(1.0, area / reference))
            open_areas.append(area)
            open_fractions.append(fraction)

        order = sorted(range(len(luci)), key=lambda item: item == self.current_index)
        for index in order:
            port = luci[index]
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            fill = TYPE_FILLS.get(port['tipo'], '#F5F7FA')
            selected = index == self.current_index
            fraction = open_fractions[index]
            for span in port['spans']:
                if span[1] - span[0] <= 1e-9:
                    continue
                self._polar_arc(canvas, cx, cy, radius - band / 2.0, span, fill,
                                width=band)
                item = self._polar_arc(canvas, cx, cy, radius - 1.5, span, color,
                                       width=3.0 + 9.0 * fraction + (2 if selected else 0))
                self._jet_port_ids[item] = index
                if selected:
                    halo = self._polar_arc(canvas, cx, cy, radius + 4.0, span,
                                           COLORS['accent'], width=2, dash=(3, 2))
                    self._jet_port_ids[halo] = index

        if self.jet_flow_var.get():
            for index, port in enumerate(luci):
                fraction = open_fractions[index]
                if fraction <= 0.02:
                    continue
                color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
                for slot, span in enumerate(port['spans']):
                    if span[1] - span[0] <= 1e-9:
                        continue
                    mid = (span[0] + span[1]) / 2.0
                    radians = math.radians(90.0 - mid)
                    cos_a, sin_a = math.cos(radians), math.sin(radians)
                    if port['tipo'] == 'scarico':
                        start_x = cx + (radius - band - 3.0) * cos_a
                        start_y = cy - (radius - band - 3.0) * sin_a
                        length = 18.0 + 54.0 * fraction
                        end_x = cx + (radius - band - 3.0 + length) * cos_a
                        end_y = cy - (radius - band - 3.0 + length) * sin_a
                        item = canvas.create_line(
                            start_x, start_y, end_x, end_y, fill=color,
                            width=2.0 + 2.0 * fraction, arrow='last',
                            arrowshape=(9, 11, 4))
                    else:
                        r_start = radius - band - 4.0
                        r_end = max(radius * 0.28, 24.0) + slot * 6.0
                        points = []
                        for step in range(9):
                            t = step / 8.0
                            current = mid * (1.0 - t)
                            current_rad = math.radians(90.0 - current)
                            current_r = r_start + (r_end - r_start) * (t ** 2.2)
                            points.extend((cx + current_r * math.cos(current_rad),
                                           cy - current_r * math.sin(current_rad)))
                        dash = (5, 3) if port['tipo'] not in ('travaso', 'booster') else None
                        item = canvas.create_line(
                            points, fill=color, width=1.6 + 2.8 * fraction,
                            smooth=True, arrow='last', arrowshape=(9, 11, 4),
                            dash=dash)
                    self._jet_port_ids[item] = index

        for index, port in enumerate(luci):
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            selected = index == self.current_index
            radians = math.radians(90.0 - port['angolo'])
            lx = cx + (inner - 16.0) * math.cos(radians)
            ly = cy - (inner - 16.0) * math.sin(radians)
            canvas.create_oval(lx - 9, ly - 9, lx + 9, ly + 9, fill='white',
                               outline=color if selected else '#D5DCE3',
                               width=2 if selected else 1)
            canvas.create_text(lx, ly, text=str(index + 1),
                               font=('Segoe UI', 9, 'bold' if selected else 'normal'),
                               fill=color)

        piston_depth = piston_x(angle, cylinder['corsa'], cylinder['biella'])
        canvas.create_oval(cx - 66.0, cy - 45.0, cx + 66.0, cy + 45.0,
                           fill='white', outline='#E2E8EE')
        canvas.create_text(cx, cy - 22.0, text=f'{angle:.0f}°',
                           font=('Segoe UI', 20, 'bold'), fill=COLORS['ink'])
        canvas.create_text(cx, cy + 5.0, text='dopo il PMS',
                           font=('Segoe UI', 8), fill=COLORS['dim'])
        canvas.create_text(cx, cy + 24.0,
                           text=f"pistone {piston_depth:.1f} mm dal PMS",
                           font=('Segoe UI', 8), fill=COLORS['dim'])

        exhaust_open = any(area > 0.5 for area, port in zip(open_areas, luci)
                           if port['tipo'] == 'scarico')
        transfer_open = any(area > 0.5 for area, port in zip(open_areas, luci)
                            if port['tipo'] != 'scarico')
        phase = self._jet_phase_text(angle, exhaust_open, transfer_open)
        exhaust_area = sum(area for area, port in zip(open_areas, luci)
                           if port['tipo'] == 'scarico')
        transfer_area = sum(area for area, port in zip(open_areas, luci)
                            if port['tipo'] != 'scarico')
        total_area = exhaust_area + transfer_area
        self.jet_phase_var.set(f"Fase a {angle:.0f}°: {phase}")

        parts = [f"area scoperta scarico {exhaust_area:.0f} mm²",
                 f"travasi {transfer_area:.0f} mm²",
                 f"totale {total_area:.0f} mm²"]
        exhaust = [port for port in luci if port['tipo'] == 'scarico']
        transfers = [port for port in luci if port['tipo'] != 'scarico']
        if exhaust and transfers:
            blowdown = ((max(port['durata'] for port in exhaust)
                         - max(port['durata'] for port in transfers)) / 2.0)
            parts.append(f"blowdown {blowdown:.1f}°" if blowdown >= 0.0
                         else f"travasi più lunghi di {-blowdown:.1f}°")
        parts.append('modello qualitativo: non simula pressioni, onde o turbolenza')
        self.jet_detail_var.set('  ·  '.join(parts))

        canvas.create_text(x1 + 14, 72, anchor='w', text='Luci e getto',
                           font=('Segoe UI', 10, 'bold'), fill=COLORS['ink'])
        canvas.create_text(x1 + 14, 90, anchor='w',
                           text=('spessore arco e freccia = apertura · '
                                 'clicca un arco per selezionare'),
                           font=('Segoe UI', 8), fill=COLORS['dim'],
                           width=legend_w - 24)
        legend_y = 126
        row_h = 58
        rows = max(1, int((height - legend_y - 38) / row_h))
        for index in range(min(len(luci), rows)):
            port = luci[index]
            color = TYPE_COLORS.get(port['tipo'], COLORS['ink'])
            selected = index == self.current_index
            fraction = open_fractions[index]
            canvas.create_line(x1 + 14, legend_y + 7, x1 + 34, legend_y + 7,
                               fill=color, width=3 + int(6 * fraction))
            name = port['nome'] if len(port['nome']) <= 20 else port['nome'][:19] + '...'
            canvas.create_text(x1 + 40, legend_y, anchor='w',
                               text=f'{index + 1}. {name}',
                               font=('Segoe UI', 9, 'bold' if selected else 'normal'),
                               fill=color)
            canvas.create_text(x1 + 40, legend_y + 18, anchor='w',
                               text=f"{port['tipo']} · {port['angolo']:g}° · "
                                    f"{port['durata']:.1f}° max",
                               font=('Segoe UI', 8), fill=COLORS['dim'],
                               width=legend_w - 50)
            state = (f"aperta {fraction * 100.0:.0f}% · {open_areas[index]:.0f} mm²"
                     if open_areas[index] > 0.5 else 'chiusa')
            canvas.create_text(x1 + 40, legend_y + 36, anchor='w', text=state,
                               font=('Segoe UI', 8, 'bold' if selected else 'normal'),
                               fill=color if open_areas[index] > 0.5 else COLORS['dim'])
            legend_y += row_h
        if len(luci) > rows:
            canvas.create_text(x1 + 40, legend_y, anchor='w',
                               text=f'+ altre {len(luci) - rows} luci',
                               font=('Segoe UI', 8), fill=COLORS['dim'])
        canvas.create_text(x1 + 14, height - 16, anchor='w',
                           text='Le frecce dei travasi seguono un lavaggio a loop indicativo.',
                           font=('Segoe UI', 8), fill=STATUS_COLORS['info'],
                           width=legend_w - 24)

    def _on_jet_click(self, event):
        for item_id in reversed(self.jet_canvas.find_overlapping(
                event.x - 3, event.y - 3, event.x + 3, event.y + 3)):
            if item_id in self._jet_port_ids:
                self.select_index(self._jet_port_ids[item_id])
                return 'break'
        return None

    def _on_jet_motion(self, event):
        over = any(item in self._jet_port_ids
                   for item in self.jet_canvas.find_overlapping(
                       event.x - 3, event.y - 3, event.x + 3, event.y + 3))
        self.jet_canvas.configure(cursor='hand2' if over else 'arrow')

    # ------------------------------------------------------------ file e dialoghi
    def show_help(self):
        messagebox.showinfo(
            'Guida rapida',
            'Inserisci direttamente i valori che vuoi ottenere: durata massima, corda '
            'superiore e di base, altezza, raccordi, tetto (piatto, arco, V, V rovesciato, '
            'inclinato) e traversino.\n\n'
            'Per la forma a V: corda base minore della superiore, 0 = punta; corda base '
            'maggiore = luce allargata; spostamento base per una V asimmetrica.\n'
            'Attiva "Lati indipendenti" per muovere un solo bordo della luce: trascina un '
            'quadratino laterale e la corda si allunga da quel lato restando ferma '
            'dall\'altro. "Spost. sup." sposta la corda superiore, "Spost. inf." la base: '
            'servono ad allontanare il bordo dalla luce vicina (per esempio primario e '
            'secondario) senza cambiare l\'altro lato. Tetto, sagitta e raccordi restano attivi.\n'
            'Una luce a 180° (fronte scarico) viene accettata e disegnata in due metà sui '
            'bordi dello sviluppo: si uniscono al montaggio.\n\n'
            'Trascina i quadratini: alto = durata massima, basso = altezza, lati superiori '
            '= corda superiore, quadratini arancio in basso = corda di base. Rotella = zoom, '
            'trascina lo sfondo = sposta.\n\n'
            'Le schede Riepilogo e Vista cilindro mostrano durate, aree, blowdown e la '
            'disposizione delle luci. Stampa il PDF al 100% (dimensioni reali, senza adatta '
            'alla pagina).',
            parent=self.root,
        )

    def new_example(self):
        if not self._confirm_discard():
            return
        self._set_project(example_project())
        self._dirty = False
        self._set_status('Pronto. Progetto di esempio caricato.', 'ok')

    def _confirm_discard(self):
        if not self._dirty:
            return True
        return messagebox.askyesno(
            'Modifiche non salvate',
            'Ci sono modifiche non salvate. Continuare e perderle?',
            parent=self.root,
        )

    def _ask_save(self, suffix):
        names = {'.pdf': 'fasature.pdf', '.dxf': 'fasature.dxf', '.json': 'fasature.json'}
        types = {'.pdf': [('PDF', '*.pdf')], '.dxf': [('DXF', '*.dxf')],
                 '.json': [('Progetto JSON', '*.json')]}
        return filedialog.asksaveasfilename(
            parent=self.root, title='Salva', defaultextension=suffix,
            initialfile=names.get(suffix, 'fasature' + suffix),
            filetypes=types.get(suffix, [('Tutti i file', '*.*')]),
        )

    def _ensure_valid(self):
        self._cancel_pending()
        if self._apply():
            return True
        messagebox.showerror('Valori non validi', self.status_var.get(), parent=self.root)
        return False

    def _project_data(self):
        if not self.book:
            raise InputError('Nessun progetto valido.')
        return {'cilindro': dict(self.book['cilindro']), 'luci': _raw_luci(self.book)}

    def export_pdf_dialog(self):
        if not self._ensure_valid():
            return False
        path = self._ask_save('.pdf')
        if not path:
            return False
        try:
            export_pdf(self._project_data(), path)
        except (InputError, OSError) as error:
            messagebox.showerror('PDF non salvato', str(error), parent=self.root)
            return False
        self._set_status(f'PDF salvato: {os.path.basename(path)} · stampa al 100%.', 'ok')
        messagebox.showinfo(
            'PDF 1:1 salvato',
            f'File: {path}\n\nStampa al 100% / dimensioni reali, senza adatta alla pagina.',
            parent=self.root,
        )
        return True

    def export_dxf_dialog(self):
        if not self._ensure_valid():
            return False
        path = self._ask_save('.dxf')
        if not path:
            return False
        try:
            export_dxf(self._project_data(), path)
        except (InputError, OSError) as error:
            messagebox.showerror('DXF non salvato', str(error), parent=self.root)
            return False
        self._set_status(f'DXF salvato: {os.path.basename(path)} · unità mm.', 'ok')
        messagebox.showinfo('DXF salvato', f'File: {path}\n\nUnità: millimetri (layer TAGLIO).',
                            parent=self.root)
        return True

    def save_dialog(self):
        if not self._ensure_valid():
            return False
        path = self._ask_save('.json')
        if not path:
            return False
        try:
            save_project(self._project_data(), path)
        except (InputError, OSError) as error:
            messagebox.showerror('Progetto non salvato', str(error), parent=self.root)
            return False
        self._dirty = False
        self._set_status(f'Progetto salvato: {os.path.basename(path)}.', 'ok')
        messagebox.showinfo('Progetto salvato', f'File: {path}', parent=self.root)
        return True

    def load_dialog(self):
        if not self._confirm_discard():
            return False
        path = filedialog.askopenfilename(
            parent=self.root, title='Apri progetto',
            filetypes=[('Progetto JSON', '*.json'), ('Tutti i file', '*.*')],
        )
        if not path:
            return False
        return self.load_path(path)

    def load_path(self, path):
        try:
            data = load_project(path)
        except InputError as error:
            messagebox.showerror('Progetto non aperto', str(error), parent=self.root)
            return False
        if not self._set_project(data):
            messagebox.showerror('Progetto non aperto',
                                 self.status_var.get(), parent=self.root)
            return False
        self._dirty = False
        self._set_status(f'Pronto. Progetto caricato: {os.path.basename(path)}.', 'ok')
        messagebox.showinfo('Progetto aperto', f'File: {path}', parent=self.root)
        return True

    def _on_close(self):
        if not self._confirm_discard():
            return
        self.root.destroy()


# ---------------------------------------------------------------- avvio
def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Fasature 2T: sagoma obiettivo delle luci e sviluppo 1:1.',
        epilog='Senza --pdf/--dxf/--out apre la finestra grafica. '
               'Esempio: python diagramma_fasature.py progetto.json --out stampe',
    )
    parser.add_argument('progetto', nargs='?', default=None,
                        help='progetto JSON da aprire (default: esempio)')
    parser.add_argument('--pdf', metavar='FILE', default=None,
                        help='esporta il disegno 1:1 in PDF e chiude')
    parser.add_argument('--dxf', metavar='FILE', default=None,
                        help='esporta la sagoma in DXF e chiude')
    parser.add_argument('--out', metavar='DIR', default=None,
                        help='esporta PDF e DXF in questa cartella e chiude')
    args = parser.parse_args(argv)

    try:
        project = load_project(args.progetto) if args.progetto else example_project()
    except InputError as error:
        print(f'Errore: {error}', file=sys.stderr)
        return 2

    pdf_path, dxf_path = args.pdf, args.dxf
    if args.out:
        try:
            os.makedirs(args.out, exist_ok=True)
        except OSError as error:
            print(f'Errore: impossibile creare {args.out}: {error}', file=sys.stderr)
            return 2
        pdf_path = pdf_path or os.path.join(args.out, 'fasature.pdf')
        dxf_path = dxf_path or os.path.join(args.out, 'fasature.dxf')
    if pdf_path or dxf_path:
        try:
            if pdf_path:
                export_pdf(project, pdf_path)
                print(f'PDF: {os.path.abspath(pdf_path)}')
            if dxf_path:
                export_dxf(project, dxf_path)
                print(f'DXF: {os.path.abspath(dxf_path)}')
        except (InputError, OSError) as error:
            print(f'Errore: {error}', file=sys.stderr)
            return 2
        return 0

    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f'Errore: impossibile aprire la finestra: {error}', file=sys.stderr)
        return 1
    app = FasatureApp(root, project)
    app._dirty = False
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

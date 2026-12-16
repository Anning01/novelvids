"""Portable, self-contained SVG floor plan. Run draw_blocking.py plan.json plan.svg."""
import argparse
import json
from math import atan2, cos, degrees, hypot, pi, radians, sin
from pathlib import Path
import random
import re
import unicodedata
import xml.etree.ElementTree as ET

if __package__:
    from .blocking_geometry import solve, visible_fan
else:
    # The exported skill runs under isolated Python (-I -S).
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blocking_geometry import solve, visible_fan


INK = '#243950'
SLATE = '#526a80'
PAPER = '#f6f9fc'
BLUE = '#10518a'
RED = '#a4372c'
GOLD = '#955510'
MAP_W, MAP_H = 1210, 924
WIDTH = 1660


def node(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {k.replace('_', '-'): str(v) for k, v in attrs.items()})


def group(parent, x, y, angle=0, **attrs):
    return node(parent, 'g', transform=f'translate({x:.2f} {y:.2f}) rotate({angle:.2f})', **attrs)


def rect(parent, x, y, w, h, fill, stroke='none', radius=0, **attrs):
    return node(parent, 'rect', x=x, y=y, width=w, height=h, rx=radius, fill=fill, stroke=stroke, **attrs)


def line(parent, a, b, stroke=SLATE, width=1, **attrs):
    return node(parent, 'line', x1=a[0], y1=a[1], x2=b[0], y2=b[1], stroke=stroke, stroke_width=width, **attrs)


def path(parent, d, fill='none', stroke=INK, width=1.5, **attrs):
    return node(parent, 'path', d=d, fill=fill, stroke=stroke, stroke_width=width, **attrs)


def disk(parent, x, y, radius, fill, stroke='none', **attrs):
    return node(parent, 'circle', cx=x, cy=y, r=radius, fill=fill, stroke=stroke, **attrs)


def text(parent, x, y, value, size=17, color=INK, weight=500, anchor='start', **attrs):
    node(parent, 'text', x=x, y=y, font_size=size, font_weight=weight,
         fill=color, text_anchor=anchor, **attrs).text = str(value)


def coords(points):
    return ' '.join(f'{x:.1f},{y:.1f}' for x, y in points)


def length(value, size):
    return sum(size*(1 if unicodedata.east_asian_width(ch) in 'WFA' else .59) for ch in value)


def wrap(value, size, width):
    row = ''
    for ch in value:
        if ch == '\n' or length(row + ch, size) > width:
            yield row
            row = ''
        if ch != '\n':
            row += ch
    if row:
        yield row


def arrowhead(parent, tip, angle, color, scale=1):
    g = group(parent, *tip, angle)
    path(g, f'M0 0 L{-15*scale} {-6*scale} L{-11*scale} 0 L{-15*scale} {6*scale} Z', color, color, 1)


def orientation(a, b):
    return degrees(atan2(b[1]-a[1], b[0]-a[0]))


def dimension(parent, a, b, name):
    width = hypot(b[0]-a[0], b[1]-a[1])
    angle = orientation(a, b)
    if angle > 90 or angle <= -90:
        a, angle = b, angle+180
    g = group(parent, *a, angle)
    line(g, (0, 0), (width, 0))
    for x in (0, width):
        line(g, (x, -10), (x, 10))
        line(g, (x-5, 5), (x+5, -5), INK, 2)
    text(g, width/2, -7, name, 15, INK, 600, 'middle')


class Symbols:
    """Overhead plan symbols sized to the bounding box of the supplied footprint."""

    @staticmethod
    def forest(g, w, h, rng, pine=False):
        count = min(12, max(1, round(max(w, h)/min(w, h))))
        radius = min(w, h)/2
        for i in range(count):
            x = (i+.5)*w/count if w > h else w/2
            y = (i+.5)*h/count if h >= w else h/2
            crown = group(g, x, y, rng.uniform(-14, 14))
            if pine:
                # Each bough has short offshoots swept back towards the trunk.
                for level, base in enumerate(('#8196ab', '#a0b5c8', '#c0d0de', '#e3ebf3')):
                    r = radius*(1-level*.21)
                    branches = 13-level*2
                    pts = []
                    for j in range(branches):
                        t = (j+rng.random()*.36)*2*pi/branches
                        reach = r*rng.uniform(.81, 1.09)
                        for k, factor in enumerate((.5, .81, .68, .93, .82, 1, .73, .84, .60)):
                            angle = t + (k-4)*.05
                            pts.append((reach*factor*cos(angle)-level*1.4, reach*factor*sin(angle)-level*2))
                    if not level:
                        node(crown, 'polygon', points=coords([(a+7,b+10) for a,b in pts]), fill=INK, opacity=.17)
                    node(crown, 'polygon', points=coords(pts), fill=base, stroke=SLATE, stroke_width=.85)
                    for a, b in pts[5::9]:
                        line(crown, (a*.51, b*.51), (a, b), SLATE, .65, opacity=.65)
            else:
                # Irregular lobes, lit from the upper left, with a cast shadow.
                for layer, color in enumerate(('#8da4ba', '#b4c5d6', '#d2dfeb')):
                    n = 55
                    pts = []
                    for j in range(n):
                        angle = j*2*pi/n
                        r = radius*(1-layer*.2)*(.91+.072*cos(7*angle)+.048*sin(13*angle)+rng.uniform(-.06,.06))
                        pts.append((r*cos(angle)-layer*radius*.1, r*sin(angle)-layer*radius*.12))
                    if not layer:
                        node(crown, 'polygon', points=coords([(a+7,b+9) for a,b in pts]), fill=INK, opacity=.15)
                    node(crown, 'polygon', points=coords(pts), fill=color, stroke=SLATE if not layer else '#a0b4c8',
                         stroke_width=1.4 if not layer else .7)
                    for j in range(0, n-2, 4):
                        node(crown, 'polyline', points=coords([(a*.92,b*.92) for a,b in pts[j:j+3]]),
                             fill='none', stroke='#f1f6fa' if j>n/2 else SLATE, opacity=.7)
            for _ in range(14):
                t, r = rng.random()*pi*2, radius*rng.uniform(.94, 1.18)
                mark = group(crown, r*cos(t), r*sin(t), degrees(t))
                path(mark, 'M0 0 l4 -3 M0 0 l5 1', 'none', SLATE, .75, opacity=.55)

    @staticmethod
    def vehicle(g, w, h):
        if w > h:
            g, w, h = group(g, w, 0, 90), h, w
        g = node(g, 'g', transform=f'scale({w/136} {h/296})')
        rect(g, 9, 12, 126, 268, '#73879b', radius=24, opacity=.35)
        for x in (0, 125):
            for y in (48, 199):
                rect(g, x, y, 11, 36, INK, INK, 4)
        path(g, 'M36 258 L68 294 L100 258 M68 291 V256', 'none', INK, 4)
        rect(g, 5, 1, 126, 264, '#96a9bd', INK, 23, stroke_width=2.5)
        rect(g, 12, 7, 112, 246, '#edf3f7', INK, 17)
        rect(g, 18, 13, 100, 232, '#d6e0e9', SLATE, 11)
        for y in (29, 220):
            rect(g, 20, y, 96, 11, '#8b9fb1', INK, 3)
        for y in (52, 158):
            rect(g, 8, y, 7, 44, SLATE, INK, 2)
            rect(g, 121, y, 7, 44, SLATE, INK, 2)
        rect(g, 46, 59, 44, 36, '#a8bacb', SLATE, 4)
        rect(g, 49, 62, 38, 30, PAPER, SLATE, 4)
        for y in range(67, 90, 5):
            line(g, (54, y), (82, y), '#91a5b5')
        rect(g, 115, 106, 18, 46, PAPER, INK, 2)
        for x in (120, 125, 130):
            line(g, (x, 109), (x, 149))
        for x in (30, 106):
            for y in (20, 237):
                disk(g, x, y, 2, SLATE)

    @staticmethod
    def furniture(g, w, h, name):
        rect(g, 4, 6, w, h, INK, radius=4, opacity=.15)
        rect(g, 0, 0, w, h, '#b8c8d7', INK, 4, stroke_width=1.8)
        rect(g, 3, 3, w-6, h-6, '#e6edf3', SLATE, 3)
        if re.search('床|bed', name, re.I):
            for x in (.09, .54):
                rect(g, w*x, h*.07, w*.36, h*.17, PAPER, SLATE, 4)
            rect(g, 4, h*.3, w-8, h*.7-5, '#cad9e6', SLATE, 3)
            line(g, (5, h*.38), (w-5, h*.38))
        elif re.search('椅|凳|沙发|chair|bench|sofa', name, re.I):
            rect(g, 0, 0, w, h*.24, '#b4c5d6', INK, 3)
            for x in (0, w*.86):
                rect(g, x, h*.2, w*.14, h*.73, '#c3d1dd', SLATE, 2)
            if w > 1.8*h:
                for k in (1, 2):
                    line(g, (w*k/3, h*.24), (w*k/3, h-3))
        else:
            for y in range(10, int(h-4), 8):
                line(g, (4, y), (w-4, y), '#a3b6c6', .8)

    @staticmethod
    def fire(g, w, h):
        g = node(g, 'g', transform=f'translate({w/2} {h/2}) scale({min(w,h)/70})')
        disk(g, 3, 5, 35, INK, opacity=.2)
        disk(g, 0, 0, 34, '#c2cfda', INK, stroke_width=2)
        disk(g, 0, 0, 27, '#697d91', INK)
        for angle in (33, -33):
            rect(group(g, 0, 0, angle), -21, 3, 42, 8, '#b3c4d2', INK, 3)
        path(g, 'M-1 16 Q-24 9 -12 -10 Q-11 -2 -7 -3 Q2 -15 0 -26 Q13 -17 10 -5 L16 -10 Q22 10 -1 16', '#e8b971', INK)
        path(g, 'M-2 12 Q-10 5 1 -9 Q3 0 9 3 Q8 12 -2 12', '#fff2cc', GOLD, 1)

    @classmethod
    def feature(cls, parent, f, pts, rng):
        kind, name = f['kind'], f['name']
        if kind in ('wall', 'opening'):
            node(parent, 'polyline', points=coords(pts), stroke=INK if kind == 'wall' else BLUE,
                 stroke_width=6 if kind == 'wall' else 2.5, stroke_dasharray='none' if kind == 'wall' else '6 4', fill='none')
            if kind == 'wall':
                node(parent, 'polyline', points=coords(pts), stroke='#afc0ce', stroke_width=2, fill='none')
            return
        if kind == 'dimension':
            dimension(parent, pts[0], pts[-1], name)
            return
        xs, ys = zip(*pts)
        x, y = min(xs), min(ys)
        w, h = max(xs)-x, max(ys)-y
        g = group(parent, x, y)
        # Keep rotated furniture on the actual quadrilateral, not its axis-aligned box.
        if len(pts) == 4:
            a, b, c, d = pts
            ux, uy = b[0]-a[0], b[1]-a[1]
            vx, vy = d[0]-a[0], d[1]-a[1]
            if abs(ux*vx+uy*vy) < 1 and hypot(c[0]-b[0]-vx, c[1]-b[1]-vy) < 1:
                if ux*vy-uy*vx < 0:
                    b, d = d, b
                w, h = hypot(b[0]-a[0], b[1]-a[1]), hypot(d[0]-a[0], d[1]-a[1])
                g.set('transform', f'translate({a[0]} {a[1]}) rotate({orientation(a,b)})')
        if min(w, h) >= 14 and re.search('林|树|松|灌木|tree|pine|bush|forest', name, re.I):
            cls.forest(g, w, h, rng, bool(re.search('松|杉|pine', name, re.I)))
        elif len(pts) == 4 and min(w, h) >= 14 and re.search(r'房车|汽车|车辆|轿车|货车|caravan|camper|\\b(?:rv|car|van)\\b', name, re.I):
            cls.vehicle(g, w, h)
        elif min(w, h) >= 14 and re.search('火堆|篝火|营火|火盆|campfire|fire pit', name, re.I):
            cls.fire(g, w, h)
        elif len(pts) == 4 and min(w, h) >= 14 and re.search('桌|椅|床|沙发|凳|平台|木台|甲板|deck|chair|table|bed|bench|sofa', name, re.I):
            cls.furniture(g, w, h, name)
        else:
            node(parent, 'polygon', points=coords(pts), fill={'path':'#fcfaf4','ground':'#d8e3ed',
                 'solid':'#9db0c0'}.get(kind, '#c0cedb'), stroke=SLATE, stroke_width=1.6,
                 stroke_dasharray='6 5' if kind == 'path' else 'none')

    @staticmethod
    def person(parent, pos, heading, seated):
        g = group(parent, *pos, heading or 0)
        node(g, 'ellipse', cx=3, cy=6, rx=19, ry=15, fill=INK, opacity=.19)
        for side in (-1, 1):
            limb = node(g, 'g', transform=f'scale({side} 1)')
            rect(limb, 3, -18 if seated else -7, 8, 20, '#748ba3', INK, 4)
            rect(limb, 11, -9, 8, 19, '#c9d6e1', INK, 4)
            disk(limb, 14, -8, 3, PAPER, INK)
        path(g, 'M-14 -5 Q0 -12 14 -5 L12 11 Q0 18 -12 11 Z', '#7f98b3', INK, 2)
        path(g, 'M-10 6 Q0 13 10 6', 'none', '#e3ebf2', 2)
        disk(g, 0, -3, 9, '#e5edf4', INK, stroke_width=1.8)
        path(g, 'M-8 -5 Q-1 -1 8 -7 Q10 6 0 6 Q-9 5 -8 -5', '#455e77', INK, 1)
        if heading is not None:
            path(g, 'M-7 -21 L0 -31 L7 -21 L0 -23 Z', BLUE, PAPER, 1.2)

    @staticmethod
    def camera(parent, pos, angle, index, light=False):
        g = group(parent, *pos, angle, id=f'{"light" if light else "camera"}-{index}')
        color = GOLD if light else RED
        path(g, 'M-4 -11 L-12 -18 M-4 11 L-12 18 M-4 0 L-20 0', 'none', color, 3)
        rect(g, -13, -10, 21, 20, color, PAPER, 3, stroke_width=1.5)
        path(g, 'M7 -5 L18 -10 L18 10 L7 5 Z', color, PAPER, 1.5)
        if light:
            disk(g, -3, 0, 5, '#fff1c4')
        else:
            rect(g, -8, -5, 10, 3, '#ffccbf', radius=1)


class Labels:
    def __init__(self, parent):
        self.parent = parent
        self.taken = []

    def reserve(self, x, y, r):
        self.taken.append((x-r, y-r, x+r, y+r))

    def add(self, pos, name, color=INK, size=16):
        if not name:
            return
        short = name if length(name, size) < 195 else next(wrap(name, size, 172))+'…'
        w, h = length(short, size)+14, size+8
        px, py = pos
        best = None
        for r in (23, 35, 55, 85, 115):
            for dx, dy in ((1, -1), (1, 1), (-1, -1), (-1, 1), (0, -1), (0, 1), (1, 0), (-1, 0)):
                x = min(MAP_W-w-14, max(33, px+r*dx-w*(1-dx)/2))
                y = min(MAP_H-h-15, max(39, py+r*dy-h*(1-dy)/2))
                overlap = sum(max(0, min(x+w, c)-max(x, a))*max(0, min(y+h, d)-max(y, b))
                              for a, b, c, d in self.taken)
                cost = overlap + r
                if best is None or cost < best[0]:
                    best = cost, x, y, r
            if best[0] == r:
                break
        _, x, y, r = best
        self.taken.append((x-3, y-3, x+w+3, y+h+3))
        if r > 35:
            line(self.parent, pos, (x+w/2, y+h/2), color, 1)
        rect(self.parent, x, y, w, h, PAPER, radius=4, opacity=.92)
        text(self.parent, x+7, y+size, short, size, color, 650)


class Schedule:
    def __init__(self, svg):
        self.g = node(svg, 'g', id='plan-notes')
        self.x = MAP_W+40
        self.y = 62

    def row(self, value, size=17, color=INK, bold=False):
        for s in wrap(value, size, WIDTH-self.x-49):
            text(self.g, self.x, self.y, s, size, color, 700 if bold else 500)
            self.y += size+8

    def heading(self, value):
        self.y += 7
        line(self.g, (MAP_W+12, self.y), (WIDTH-24, self.y), '#95aabd', 1.3)
        self.y += 36
        self.row(value, 20, INK, True)
        self.y += 6

    def fill(self, layout, plan, base_only):
        self.row(layout.get('name') or '空间定位图', 27, INK, True)
        self.row(plan['orientation'], 16, SLATE)
        self.heading('图例')
        items = [('人物走位与方向', BLUE), ('摄影机与取景范围', RED)]
        if plan.get('axis'):
            items.append(('动作轴', RED))
        lights = [a for a in plan.get('assets', []) if a.get('kind') == 'light']
        if lights:
            items.append(('灯位与投射方向', GOLD))
        if not base_only:
            for name, color in items:
                x, y = self.x, self.y-6
                if name in ('人物走位与方向', '动作轴'):
                    line(self.g, (x, y), (x+47, y), color, 3, stroke_dasharray='9 5' if color == RED else 'none')
                    if color == BLUE:
                        arrowhead(self.g, (x+48, y), 0, color)
                else:
                    node(self.g, 'polygon', points=coords([(x, y), (x+46, y-11), (x+46, y+11)]),
                         fill=color, fill_opacity=.22, stroke=color)
                text(self.g, x+66, self.y, name)
                self.y += 33
            if any(c.get('beat') for c in plan['cameras']):
                self.heading('关键节拍')
                for i, c in enumerate(plan['cameras'], 1):
                    if c.get('beat'):
                        self.row(f"{i:02d}   {c['beat']}")
                        self.y += 5
            self.heading('机位调度')
            for i, c in enumerate(plan['cameras'], 1):
                names = '、'.join(dict.fromkeys([c['target'], *c.get('subjects', [])]))
                self.row(f"CAM-{i:02d}   {names}", 18, RED, True)
                if c.get('framing'):
                    self.row(c['framing'])
                self.y += 9
            if plan.get('axis'):
                self.row('动作轴   ' + ' — '.join(plan['axis']), 16, SLATE)
            if lights:
                self.heading('灯光')
                for i, light in enumerate(lights, 1):
                    self.row(f"L{i}   {light['name']}  {light.get('facing', '')}", 16)
            for warning in plan['warnings']:
                self.row(warning, 16, RED, True)
        if base_only:
            for f in layout.get('features', []):
                self.row(f['name'])
        if not base_only and any(re.search(r'\d\s*(?:mm|毫米)', c.get('framing', ''), re.I) for c in plan['cameras']):
            self.row('视角按全画幅等效焦距估算', 15, SLATE)
        self.heading('场地标尺')
        self.row('按标注尺寸示意' if any(f['kind'] == 'dimension' for f in layout.get('features', []))
                 else '相对坐标 · 每格 10 单位', 16, SLATE)


class Blueprint:
    def __init__(self, plan, layout, base_only):
        self.plan = solve({**plan, 'layout': layout}) if not base_only else plan
        self.layout = layout
        self.features = layout.get('features', [])
        self.svg = ET.Element('svg', xmlns='http://www.w3.org/2000/svg', role='img',
                              **{'font-family':'PingFang SC, Noto Sans CJK SC, Microsoft YaHei, sans-serif',
                                 'stroke-linejoin':'round', 'stroke-linecap':'round'})
        node(self.svg, 'title').text = layout.get('name') or plan['orientation']
        self.defs = node(self.svg, 'defs')
        sheet = rect(self.svg, 0, 0, WIDTH, MAP_H, PAPER)
        border = rect(self.svg, 22, 22, WIDTH-44, MAP_H-44, 'none', SLATE, stroke_width=1.5)
        self.base = node(self.svg, 'g', id='scene-layout')
        self.overlay = node(self.svg, 'g', id='shot-overlay')
        self.annotations = node(self.svg, 'g', id='annotations')
        self.labels = Labels(self.annotations)
        schedule = Schedule(self.svg)
        schedule.fill(layout, self.plan, base_only)
        height = max(MAP_H+22, schedule.y+44)
        sheet.set('height', str(height))
        border.set('height', str(height-44))
        line(self.svg, (MAP_W+12, 22), (MAP_W+12, height-22))
        self.svg.attrib.update(width=str(WIDTH), height=str(height), viewBox=f'0 0 {WIDTH} {height}')
        self.floor()
        if not base_only:
            self.shot()
        for pos, label in self.feature_labels:
            self.labels.add(pos, label, SLATE, 14)

    @staticmethod
    def xy(p):
        return 615 + (p['x']-50)*8.25, 474 + (p['y']-50)*8.25

    def floor(self):
        g = self.base
        rng = random.Random(11)
        rect(g, 33, 33, MAP_W-32, MAP_H-44, '#e7eef5', '#acbdce')
        clip = node(self.defs, 'clipPath', id='map-area')
        rect(clip, 34, 34, MAP_W-34, MAP_H-46, 'white')
        for i in range(-2, 13):
            x = self.xy({'x':i*10, 'y':0})[0]
            line(g, (x, 34), (x, MAP_H-12), '#cfdce7', .8)
            if 0 <= i <= 10:
                text(g, x, 52, i*10, 12, SLATE, anchor='middle')
        for i in range(11):
            y = self.xy({'x':0, 'y':i*10})[1]
            line(g, (34, y), (MAP_W-1, y), '#cfdce7', .8)
            text(g, 46, y+5, i*10, 12, SLATE)
        if any(re.search('树|林|松|营地|tree|forest', f['name'], re.I) for f in self.features):
            for _ in range(280):
                x, y = rng.uniform(150, MAP_W-136), rng.uniform(85, MAP_H-95)
                patch = group(g, x, y, rng.uniform(-30, 30), opacity=.28)
                path(patch, 'M0 0 l-4 -5 M0 0 l0 -8 M0 0 l4 -4' if rng.random() < .22 else
                     'M0 0 l2 -1 M6 -3 l1 -1 M-4 1 l1 0', 'none', '#859daf', 1)
        self.feature_labels = []
        for kind in ('ground', 'path', 'footprint', 'solid', 'wall', 'opening', 'dimension'):
            for f in self.features:
                if f['kind'] != kind:
                    continue
                pts = [self.xy(p) for p in f['points']]
                Symbols.feature(g, f, pts, rng)
                if kind not in ('wall', 'dimension') and not re.search(r'松树|灌木|树林|林带|林木|tree|pine|^椅$|^座椅$', f['name'], re.I):
                    self.feature_labels.append((tuple(sum(v)/len(pts) for v in zip(*pts)), f['name']))
        # A scale division refers to the plan, never to invented real-world metres.
        for i in range(4):
            rect(g, 73+i*20.625, MAP_H-48, 20.625, 6, INK if i%2 == 0 else PAPER, INK)
        text(g, 73, MAP_H-55, '0', 12)
        text(g, 155, MAP_H-55, '10', 12, anchor='end')
        text(g, MAP_W-25, MAP_H-32, self.plan['orientation'][:26], 14, SLATE, 600, 'end')

    def cone(self, origin, a, b, name, color, boundary=None):
        center = ((a[0]+b[0])/2, (a[1]+b[1])/2)
        gradient = node(self.defs, 'linearGradient', id=name, gradientUnits='userSpaceOnUse',
                        x1=origin[0], y1=origin[1], x2=center[0], y2=center[1])
        for offset, alpha in (('0%', .32), ('100%', .035)):
            node(gradient, 'stop', offset=offset, stop_color=color, stop_opacity=alpha)
        node(self.overlay, 'polygon', points=coords(boundary or [origin, a, b]), fill=f'url(#{name})',
             stroke=color, stroke_opacity=.74, stroke_width=1.6, clip_path='url(#map-area)')

    def walk(self, a, index):
        points = [self.xy(a), *map(self.xy, a.get('route', []))]
        if a.get('end'):
            points.append(self.xy(a['end']))
        if len(points) < 2:
            return
        g = node(self.overlay, 'g', id=f'walk-{index}')
        for stroke, width in ((PAPER, 7), (BLUE, 3.7)):
            node(g, 'polyline', points=coords(points), stroke=stroke, stroke_width=width, fill='none')
        disk(g, *points[-1], 10, PAPER, BLUE, stroke_width=2)
        arrowhead(g, points[-1], orientation(*points[-2:]), BLUE, 1.1)
        start, stop = max(zip(points, points[1:]), key=lambda pair: hypot(pair[1][0]-pair[0][0], pair[1][1]-pair[0][1]))
        x, y = (start[0]+stop[0])/2, (start[1]+stop[1])/2
        if a.get('move_camera'):
            disk(g, x, y, 12, PAPER, BLUE, stroke_width=2)
            text(g, x, y+5, a['move_camera'], 14, BLUE, 700, 'middle')
            self.labels.reserve(x, y, 13)
        self.labels.reserve(*points[-1], 11)

    def shot(self):
        assets, cameras = self.plan['assets'], self.plan['cameras']
        points = {a['name']: self.xy(a) for a in assets}
        for item in [*assets, *cameras]:
            self.labels.reserve(*self.xy(item), 21)
        lights = [a for a in assets if a.get('kind') == 'light']
        for i, a in enumerate(lights, 1):
            if a.get('heading') is None:
                continue
            x, y = self.xy(a)
            rays = [radians(a['heading']-90+d) for d in (-24, 24)]
            self.cone((x, y), *((x+200*cos(t), y+200*sin(t)) for t in rays), f'beam-{i}', '#d5983e')
        for i, cam in enumerate(cameras, 1):
            if cam.get('frame'):
                fan = visible_fan(cam, *cam['frame'], self.features)
                self.cone(self.xy(cam), *map(self.xy, cam['frame']), f'view-{i}', '#c4503a',
                          [self.xy(p) for p in fan])
        if self.plan.get('axis'):
            a, b = (points[n] for n in self.plan['axis'])
            angle = radians(orientation(a, b))
            vx, vy = 72*cos(angle), 72*sin(angle)
            line(self.overlay, (a[0]-vx, a[1]-vy), (b[0]+vx, b[1]+vy), RED, 2.4, stroke_dasharray='14 6 3 6')
        for i, a in enumerate(assets, 1):
            self.walk(a, i)
        for i, cam in enumerate(cameras, 1):
            pos = self.xy(cam)
            aim = self.xy(cam['aim']) if cam.get('aim') else points[cam['target']]
            if cam.get('frame'):
                # Show only the near part of the optical axis, leaving subjects legible.
                guide = tuple(a + (b-a)*.24 for a, b in zip(pos, aim))
                line(self.overlay, pos, guide, RED, 1.35, stroke_dasharray='4 6', clip_path='url(#map-area)')
            Symbols.camera(self.overlay, pos, orientation(pos, aim), i)
            self.labels.add(pos, f'C{i}', RED, 18)
        for i, light in enumerate(lights, 1):
            pos = self.xy(light)
            Symbols.camera(self.overlay, pos, (light.get('heading') or 0)-90, i, True)
            self.labels.add(pos, f'L{i}', GOLD, 17)
        for a in assets:
            pos = self.xy(a)
            if a.get('kind') == 'light':
                continue
            if a.get('kind') == 'person':
                Symbols.person(self.overlay, pos, a.get('heading'), '坐' in a.get('facing', ''))
            else:
                disk(self.overlay, *pos, 8, PAPER, INK, stroke_width=2)
                disk(self.overlay, *pos, 4, INK)
            self.labels.add(pos, a['name'])


def draw(plan, layout=None, base_only=False):
    embedded = plan.get('layout')
    if layout and embedded and embedded != layout:
        raise ValueError('Shot embeds a different layout')
    layout = layout or embedded
    if base_only and not layout:
        raise ValueError('An empty base needs a layout')
    if layout and (layout['orientation'] != plan['orientation'] or not layout['features']):
        raise ValueError('Supply the scene footprint in the same orientation')
    if layout:
        for feature in layout['features']:
            minimum = 2 if feature['kind'] in ('wall', 'opening', 'dimension') else 3
            if len(feature['points']) < minimum:
                raise ValueError('Incomplete layout geometry')
    if not base_only:
        names = {a['name'] for a in plan['assets']}
        if not names or len(names) != len(plan['assets']) or not plan['cameras']:
            raise ValueError('Provide uniquely named assets and cameras in cut order')
        if any(cam['target'] not in names for cam in plan['cameras']):
            raise ValueError('Unknown camera target')
    items = [] if base_only else [*plan['assets'], *plan['cameras']]
    points = [p for f in (layout or {}).get('features', []) for p in f['points']]
    for item in items:
        points.extend([item, *item.get('route', []), *(item.get('frame') or [])])
        if item.get('end'):
            points.append(item['end'])
    if any(type(p[k]) is not int or not 0 <= p[k] <= 100 for p in points for k in ('x', 'y')):
        raise ValueError('Use integer coordinates from 0 to 100')
    sheet = Blueprint(plan, layout or {}, base_only)
    return ET.tostring(sheet.svg, encoding='unicode')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("svg", type=Path)
    parser.add_argument("--layout", type=Path, help="reuse a saved empty scene layout")
    parser.add_argument("--base-only", action="store_true", help="render just the scene layout")
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        layout = json.loads(args.layout.read_text(encoding="utf-8")) if args.layout else None
        args.svg.write_text(draw(plan, layout, args.base_only), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")

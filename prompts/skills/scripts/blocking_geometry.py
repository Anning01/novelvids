"""Pure 2D staging, shared by the application and the standalone drawing tool."""
from copy import deepcopy
from heapq import heappop, heappush
from math import atan2, cos, degrees, dist, pi, radians, sin, tan
import re


def xy(p):
    return p['x'], p['y']


def point(x, y):
    return {'x': round(x), 'y': round(y)}


def cross(a, b, c):
    return (b['x']-a['x'])*(c['y']-a['y']) - (b['y']-a['y'])*(c['x']-a['x'])


def contains(camera, target):
    a, b = camera['frame']
    sides = cross(camera, a, target), cross(a, b, target), cross(b, camera, target)
    return bool(cross(camera, a, b)) and (min(sides) >= 0 or max(sides) <= 0)


def edges(feature):
    pts = feature['points']
    yield from zip(pts, pts[1:])
    if feature['kind'] != 'wall':
        yield pts[-1], pts[0]


def inside(p, feature):
    x, y = xy(p)
    odd = False
    for a, b in edges(feature):
        ax, ay = xy(a)
        bx, by = xy(b)
        if not cross(a, b, p) and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            return True
        if feature['kind'] != 'wall' and (ay > y) != (by > y) and x < ax + (y-ay)*(bx-ax)/(by-ay):
            odd = not odd
    return odd


def clear(a, b, obstacles):
    for feature in obstacles:
        for p, q in edges(feature):
            if cross(a, b, p)*cross(a, b, q) <= 0 and cross(p, q, a)*cross(p, q, b) <= 0:
                if all(max(min(a[k], b[k]), min(p[k], q[k])) <= min(max(a[k], b[k]), max(p[k], q[k]))
                       for k in ('x', 'y')):
                    return False
    return True


def samples(origin):
    yield point(*xy(origin))
    seen = {xy(origin)}
    for radius in (2, 4, 6, 9, 12, 16, 21, 27, 34, 42, 52, 64, 78, 94, 112, 130):
        for i in range(32):
            p = point(origin['x']+radius*cos(i*pi/16), origin['y']+radius*sin(i*pi/16))
            if xy(p) not in seen and all(0 <= v <= 100 for v in xy(p)):
                yield p
                seen.add(xy(p))


def detour(start, end, obstacles):
    """Shortest visible polyline via offset corners. Never draw through a closed wall."""
    if clear(start, end, obstacles):
        return []
    nodes = [start, end]
    for feature in obstacles:
        if clear(start, end, [feature]):
            continue
        for x, y in map(xy, feature['points']):
            for dx, dy in ((-2, -2), (-2, 2), (2, -2), (2, 2)):
                p = point(x+dx, y+dy)
                if all(0 <= v <= 100 for v in xy(p)) and not any(inside(p, f) for f in obstacles):
                    nodes.append(p)
            if len(nodes) >= 96:
                break
        if len(nodes) >= 96:
            break
    queue, best = [(0, 0, [])], {0: 0}
    while queue:
        cost, i, path = heappop(queue)
        if i == 1:
            return [nodes[j] for j in path[:-1]]
        if cost > best[i]:
            continue
        for j, other in enumerate(nodes):
            length = cost + dist(xy(nodes[i]), xy(other))
            if length < best.get(j, float('inf')) and clear(nodes[i], other, obstacles):
                best[j] = length
                heappush(queue, (length, j, path + [j]))
    return None


def place_people(assets, obstacles, notes):
    occupied = []
    for asset in assets:
        if asset.get('kind') not in ('person', 'animal'):
            continue
        stops = [asset, *asset.get('route', [])]
        if asset.get('end') and xy(stops[-1]) != xy(asset['end']):
            stops.append(asset['end'])
        route = []
        previous = None
        for stop in stops:
            free = next((p for p in samples(stop) if not any(inside(p, f) for f in obstacles)
                         and (previous or all(dist(xy(p), pos) >= 4 for pos in occupied))), None)
            if free is None:
                notes.append(f"{asset['name']} · 站位受阻，需复核")
                break
            if previous is None:
                asset.update(free)
                occupied.append(xy(free))
            else:
                via = detour(previous, free, obstacles)
                if via is None:
                    notes.append(f"{asset['name']} · 通路不连通，需复核")
                    break
                if free != previous:
                    route.extend([*via, free])
            previous = free
        if asset.get('end'):
            asset['end'] = route.pop() if route else None
        asset['route'] = route


def view(camera, targets):
    """A rectilinear plan frustum. Preserve supplied asymmetric framing when valid."""
    lens = re.search(r'(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:mm|毫米)', camera.get('framing', ''), re.I)
    if not lens and camera.get('frame') and all(contains(camera, t) for t in targets):
        return camera['frame']
    x, y = xy(camera)
    angles = sorted(atan2(t['y']-y, t['x']-x) for t in targets)
    gaps = [b-a for a, b in zip(angles, angles[1:] + [angles[0]+2*pi])]
    i = gaps.index(max(gaps))
    span = 2*pi-gaps[i]
    theta = angles[i] - span/2
    # A named focal length is interpreted as a 35 mm equivalent for this 2D estimate.
    if lens:
        half = min(radians(83), atan2(18, float(lens[1])))
        if span/2 > half:
            return None
    else:
        half = min(radians(83), max(radians(25), span/2 + radians(5)))
    depth = max(dist((x, y), xy(t)) for t in targets) * 1.14 + 2
    dx, dy = cos(theta)*depth, sin(theta)*depth
    return [point(x+dx-side*dy*tan(half), y+dy+side*dx*tan(half)) for side in (-1, 1)]


def position(asset, cut, phase):
    move = asset.get('move_camera')
    if move and move != cut:
        phase = 'end' if move < cut else 'start'
    stops = [asset, *asset.get('route', [])]
    if asset.get('end'):
        stops.append(asset['end'])
    return stops if phase == 'move' else [stops[-1] if phase == 'end' else asset]


def coverage(camera, assets, cut):
    order = list(dict.fromkeys(camera.get('screen_order', [])))
    names = [camera['target'], *camera.get('subjects', []), *order]
    people = [a['name'] for a in assets.values() if a.get('kind') == 'person']
    if not camera.get('subjects') and len(people) == 2 and re.search('双人|两人同框|two.shot', camera.get('framing', ''), re.I):
        names.extend(people)
    phase = camera.get('phase', 'start')
    positions = {name: position(a, cut, phase) for name, a in assets.items()}
    camera['subjects'] = [n for n in dict.fromkeys(names) if n != camera['target'] and n in assets]
    targets = [p for n in dict.fromkeys(names) if n in assets for p in positions[n]]
    ordered = [positions[n][0] for n in order if n in positions]
    motion = [(a, b) for n in dict.fromkeys(names) if n in positions
              for a, b in zip(positions[n], positions[n][1:])]
    return targets, ordered, [p for n in people for p in positions[n]], motion


def place_camera(cam, targets, ordered, axis, side, obstacles, opaque, people, motion):
    # Allow a fixed detail (e.g. a door) to terminate a sightline on its own wall.
    blockers = [(t, [f for f in opaque if not inside(t, f)]) for t in targets]
    distance = max(7, sum(dist(xy(cam), xy(t)) for t in targets)/len(targets))
    best, score = None, float('inf')
    for p in samples(cam):
        offset = dist(xy(cam), xy(p))
        if offset > score + 1:
            break
        if side and cross(*axis, p)*side <= 0:
            continue
        # In a y-down plan, left-to-right screen rays must rotate clockwise.
        if any(cross(p, left, right) <= 0 for left, right in zip(ordered, ordered[1:])):
            continue
        if any(dist(xy(p), xy(t)) < 6 for t in targets + people):
            continue
        if any(inside(p, f) for f in obstacles) or any(not clear(p, t, fs) for t, fs in blockers):
            continue
        # Both endpoints can be visible while a narrow column hides the middle
        # of a walk. No opaque vertex may lie inside the swept sight triangle.
        if any(contains({**p, 'frame': (a, b)}, vertex)
               for a, b in motion for f in opaque for vertex in f['points']):
            continue
        proposal = {**cam, **p}
        if xy(p) != xy(cam):
            proposal.pop('frame', None)
        proposal['frame'] = view(proposal, targets)
        if not proposal['frame'] or not all(contains(proposal, t) for t in targets):
            continue
        actual = sum(dist(xy(p), xy(t)) for t in targets)/len(targets)
        cost = offset + 1.6*abs(actual-distance)
        if not offset:
            return proposal
        if cost < score:
            best, score = proposal, cost
    return best


def solve(plan):
    """Return a drawing copy. The stored coordinates remain the author's source data."""
    result = deepcopy(plan)
    notes = result['warnings'] = []
    features = (result.get('layout') or {}).get('features', [])
    opaque = [f for f in features if f['kind'] in ('wall', 'solid')]
    obstacles = [f for f in features if f['kind'] in ('wall', 'solid', 'footprint')]
    assets = {a['name']: a for a in result['assets']}
    place_people(result['assets'], obstacles, notes)
    for a in assets.values():
        focus = assets.get(a.get('facing'))
        if focus and xy(focus) != xy(a) and a.get('heading') is None:
            a['heading'] = round(degrees(atan2(focus['x']-a['x'], a['y']-focus['y']))) % 360
    axis = [assets[n] for n in result.get('axis') or []]
    side = 0
    for index, cam in enumerate(result['cameras'], 1):
        targets, ordered, people, motion = coverage(cam, assets, index)
        if cam.get('cross_axis'):
            side = 0
        placed = place_camera(cam, targets, ordered, axis, side, obstacles, opaque, people, motion)
        if placed is None:
            notes.append(f'C{index} · 视线或轴线受限，需复核')
            cam['frame'] = None
            continue
        cam.update(placed)
        if axis:
            side = cross(*axis, cam)
        a, b = cam['frame']
        cam['aim'] = {k: (a[k]+b[k])/2 for k in ('x', 'y')}
    return result


def visible_fan(origin, left, right, features):
    """Cast rays at obstacle vertices and both sides of their silhouettes."""
    walls = [edge for f in features if f['kind'] in ('wall', 'solid') and not inside(origin, f)
             for edge in edges(f)]
    if not walls:
        return [origin, left, right]
    ox, oy = xy(origin)
    dx, dy = left['x']-ox, left['y']-oy
    fx, fy = right['x']-left['x'], right['y']-left['y']
    stops = {0., 1.}
    for edge in walls:
        a, b = edge
        wx, wy = b['x']-a['x'], b['y']-a['y']
        ax, ay = a['x']-left['x'], a['y']-left['y']
        det = fx*wy-fy*wx
        if det and 0 <= (ax*fy-ay*fx)/det <= 1:
            t = (ax*wy-ay*wx)/det
            if 0 < t < 1:
                stops.add(t)
        for vertex in edge:
            vx, vy = vertex['x']-ox, vertex['y']-oy
            det = vx*fy-vy*fx
            if det and (dx*fy-dy*fx)/det >= 1:
                t = (vy*dx-vx*dy)/det
                if 0 < t < 1:
                    stops.update((max(0., t-.0001), t, min(1., t+.0001)))
    result = [origin]
    for t in sorted(stops):
        vx, vy = dx+t*fx, dy+t*fy
        nearest = 1.
        for a, b in walls:
            ax, ay = a['x']-ox, a['y']-oy
            wx, wy = b['x']-a['x'], b['y']-a['y']
            det = vx*wy-vy*wx
            if det and 0 <= (ax*vy-ay*vx)/det <= 1:
                hit = (ax*wy-ay*wx)/det
                if 0 < hit < nearest:
                    nearest = hit
        result.append({'x': ox+vx*nearest, 'y': oy+vy*nearest})
    return result

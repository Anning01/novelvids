"""Bind an existing floor plan to the selected shot text without another model request."""
from copy import deepcopy
from hashlib import sha256
import re

from prompts.skills.scripts.blocking_geometry import contains, coverage, point, solve
from schemas.scene import BlockingMap


def prompt_signature(prompt):
    return sha256((prompt or '').strip().encode()).hexdigest()


def _relative(bounds, direction, current):
    left, top, right, bottom = bounds
    if current:
        cx, cy = current['x'], current['y']
        if ((top <= cy <= bottom and ((direction == '左' and cx < left) or (direction == '右' and cx > right)))
                or (left <= cx <= right and ((direction == '上' and cy < top) or (direction == '下' and cy > bottom)))):
            return point(cx, cy)
    x, y = (left + right) / 2, (top + bottom) / 2
    if direction == '左':
        x = left - 5
    elif direction == '右':
        x = right + 5
    elif direction == '上':
        y = top - 5
    else:
        y = bottom + 5
    return point(min(100, max(0, x)), min(100, max(0, y)))


def _shot_text(text, count):
    # A global directive is safe only with a single camera. Never project a
    # later cut's screen directions back onto the whole floor plan.
    headings = list(re.finditer(r'(?<![a-zA-Z])(?:CAM-?|C|机位|镜头|Shot\s*)0*(\d{1,3})(?!\d)', text, re.I))
    if count == 1:
        return {1: text}
    cuts = {}
    for i, heading in enumerate(headings):
        stop = headings[i+1].start() if i+1 < len(headings) else len(text)
        cuts[int(heading[1])] = text[heading.start():stop]
    return cuts


def _camera_directions(camera, index, text, assets):
    directive = re.search(rf'(?:CAM-?|C|机位|镜头|Shot\s*)0*{index}(?!\d)\s*[：:·]?\s*(?:对准|拍摄|聚焦|aim at)\s*([^，。、；\s]+)', text, re.I)
    if directive and directive[1] in assets:
        camera['target'] = directive[1]
    left, right = [], []
    for name in assets:
        subject = re.escape(name)
        for side, group in [('左', left), ('右', right)]:
            if re.search(rf'{subject}\s*(?:站在|位于|在|居)?画面{side}|画面{side}[侧边方]?\s*(?:是|为|站着|：)?\s*{subject}', text):
                group.append(name)
    if len(left) == len(right) == 1 and left != right:
        camera['screen_order'] = left + right


def apply_prompt(plan, prompt, entities=()):
    """Bind explicit directions to named assets. Never infer world-left from screen-left."""
    data = deepcopy(plan)
    names = {e.name: e for e in entities}
    assets = {a['name']: a for a in data['assets']}
    bounds = {}
    repeated = set()
    for feature in (data.get('layout') or {}).get('features', []):
        xs, ys = zip(*[(p['x'], p['y']) for p in feature['points']])
        if feature['name'] in bounds:
            repeated.add(feature['name'])
        bounds[feature['name']] = min(xs), min(ys), max(xs), max(ys)
    for name in repeated:
        del bounds[name]
    text = re.sub(r'@\{([^{}]+)\}', r'\1', prompt or '')
    for name, item in assets.items():
        entity = names.get(item.get('asset_name') or name)
        if entity and item.get('kind') == 'anchor' and entity.asset_type == '人物':
            item['kind'] = 'person'
        if item.get('kind') not in ('person', 'animal'):
            continue
        subject = re.escape(name)
        for label, box in bounds.items():
            if label not in text:
                continue
            anchor = re.escape(label) + r'(?:的)?([左右上下])(?:侧|边|方)'
            start = re.search(subject + r'\s*(?:站在|坐在|位于|停在|在|从)\s*' + anchor, text)
            if start:
                item.update(_relative(box, start[1], item))
            end = re.search(subject + r'[^，。；\n]{0,16}?(?:走到|走向|跑到|移至|来到)\s*' + anchor, text)
            if end:
                item['end'] = _relative(box, end[1], item.get('end'))
        match = re.search(subject + r'[^。；\n]{0,18}?(?:面向|朝向|面朝)(?:图上)?([上下左右])(?:侧|边|方|[，。；\s]|$)', text)
        if match and not any(n != name and n in match[0][len(name):] for n in assets):
            item['heading'] = {'上': 0, '右': 90, '下': 180, '左': 270}[match[1]]
        else:
            look = re.search(subject + r'\s*(?:面向|朝向|面朝|看向)\s*([^，。；、\s]+)', text)
            if look and look[1] in assets and look[1] != name and len(look[1]) <= 80:
                item['facing'] = look[1]
                item['heading'] = None
    cuts = _shot_text(text, len(data['cameras']))
    for i, camera in enumerate(data['cameras'], 1):
        if i in cuts:
            _camera_directions(camera, i, cuts[i], assets)
    return data


def stage(plan, prompt, entities=()):
    """Save corrected grid coordinates. Render full frusta, even beyond the grid."""
    data = apply_prompt(plan.model_dump(exclude_none=True), prompt, entities)
    resolved = solve(data)
    if resolved['warnings']:
        # Keep the source route so the diagram can explain an unresolved conflict.
        return BlockingMap.model_validate(data)
    data['assets'] = resolved['assets']
    assets = {a['name']: a for a in resolved['assets']}
    for i, (cam, placed) in enumerate(zip(data['cameras'], resolved['cameras']), 1):
        targets, _, _, _ = coverage(placed, assets, i)
        bounded = [{key: max(0, min(100, value)) for key, value in p.items()} for p in placed['frame']]
        candidate = {**cam, 'x': placed['x'], 'y': placed['y'], 'frame': bounded}
        if all(contains(candidate, target) for target in targets):
            cam.update(candidate)
        elif not data.get('layout'):
            cam.update(x=placed['x'], y=placed['y'], frame=None)
    return BlockingMap.model_validate(data)


def render_scene_svg(scene, plan):
    from prompts.skills.scripts.draw_blocking import draw
    return draw(apply_prompt(plan.model_dump(exclude_none=True), getattr(scene, 'prompt', '')))

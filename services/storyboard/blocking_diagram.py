"""Turn a shot's overhead plan into a diagram the drawing tool can always render.

The plan is written by a text model, so repeats and stray labels reach storage
even though ``BlockingMap`` rejects them.  Video generation re-reads the stored
plan, and a validation error there used to fail the whole shot with the raw
pydantic text.  Normalizing first keeps a usable diagram instead of losing it;
a plan that is still invalid afterwards means "this shot has no diagram".
"""

from pydantic import ValidationError

from schemas.scene import BlockingMap

ASSET_KINDS = {'person', 'animal', 'prop', 'anchor', 'light'}
MINIMUM_POINTS = {'wall': 2, 'opening': 2, 'path': 3, 'footprint': 3, 'solid': 3, 'ground': 3, 'dimension': 2}


def _rounded_number(value):
    if isinstance(value, bool):
        return None
    try:
        return round(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _heading(value):
    """Facing is a clockwise angle from the top of the plan, so it wraps instead of clamping."""
    number = _rounded_number(value)
    return None if number is None else number % 360


def _text(value, limit=None):
    text = value.strip() if isinstance(value, str) else ''
    return text if limit is None or len(text) <= limit else text[:limit]


def _point(value):
    if not isinstance(value, dict):
        return None
    x, y = _rounded_number(value.get('x')), _rounded_number(value.get('y'))
    if x is None or y is None:
        return None
    return {'x': min(100, max(0, x)), 'y': min(100, max(0, y))}


def _items(values):
    return values if isinstance(values, (list, tuple)) else ()


def _points(values):
    return [point for value in _items(values) if (point := _point(value)) is not None]


def _assets(values):
    assets = []
    for value in _items(values):
        point = _point(value)
        if point is None:
            continue
        name = _text(value.get('name'), 100)
        if not name:
            continue
        kind = _text(value.get('kind'))
        assets.append({
            **point, 'name': name, 'end': _point(value.get('end')),
            'facing': _text(value.get('facing'), 80),
            'asset_name': _text(value.get('asset_name'), 100) or None,
            'kind': kind if kind in ASSET_KINDS else 'anchor',
            'heading': _heading(value.get('heading')),
            'route': _points(value.get('route')),
            'move_camera': max(0, _rounded_number(value.get('move_camera')) or 0) or None,
        })
    return assets


def _unique_names(assets):
    """Repeats are separate instances of one registered asset: 门 becomes 门#2."""
    registered = {asset['name'] for asset in assets}
    taken = set()
    for asset in assets:
        base, name, count = asset['name'], asset['name'], 1
        while name in taken or (name != base and name in registered):
            count += 1
            suffix = f'#{count}'
            name = base[:100 - len(suffix)] + suffix
        if name != base:
            asset['name'] = name
            asset['asset_name'] = asset['asset_name'] or base
        taken.add(name)


def _match_subject(target, names):
    """Resolve unambiguous label variants without changing the shot's subject."""
    if target in names:
        return target
    if len(target) >= 2:
        matched = [name for name in names if name in target or (len(name) >= 2 and target in name)]
        if len(matched) == 1:
            return matched[0]


def _frame(value, origin):
    if isinstance(value, dict):
        pair = [value.get('left'), value.get('right')]
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        pair = list(value)
    else:
        return None
    left, right = _point(pair[0]), _point(pair[1])
    if left is None or right is None:
        return None
    # The field of view is drawn as a triangle, so a third collinear point is useless.
    for dx, dy in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1)):
        far = {'x': min(100, max(0, right['x'] + dx)), 'y': min(100, max(0, right['y'] + dy))}
        if (left['x'] - origin['x']) * (far['y'] - origin['y']) != (far['x'] - origin['x']) * (left['y'] - origin['y']):
            return [left, far]
    return None


def _cameras(values, names):
    cameras = []
    for value in _items(values):
        origin = _point(value)
        if origin is None:
            return []
        target = _match_subject(_text(value.get('target'), 100), names)
        if not target:
            # Dropping a camera would change the numbering used by the shot prompt.
            return []
        subjects = [_match_subject(_text(s), names) for s in _items(value.get('subjects'))]
        order = [_match_subject(_text(s), names) for s in _items(value.get('screen_order'))]
        cameras.append({
            'screen_order': list(dict.fromkeys(s for s in order if s)),
            'subjects': [s for s in subjects if s and s != target],
            'phase': value.get('phase') if value.get('phase') in ('move', 'end') else 'start',
            'cross_axis': value.get('cross_axis') is True,
            **origin, 'target': target, 'frame': _frame(value.get('frame'), origin),
            'framing': _text(value.get('framing')), 'beat': _text(value.get('beat')),
        })
    return cameras


def _layout(value, orientation, cameras):
    if not isinstance(value, dict):
        return None
    features = []
    for feature in _items(value.get('features')):
        if not isinstance(feature, dict):
            continue
        kind = _text(feature.get('kind'))
        if kind not in MINIMUM_POINTS:
            continue
        points = _points(feature.get('points'))
        if len(points) >= MINIMUM_POINTS[kind]:
            features.append({'name': _text(feature.get('name')) or kind, 'kind': kind, 'points': points})
    # A base map is only usable when its geometry and every camera's view survive.
    if not features or not cameras or any(not camera['frame'] or not camera['framing'] for camera in cameras):
        return None
    layout = {'id': _text(value.get('id')), 'name': _text(value.get('name')),
              'orientation': orientation or _text(value.get('orientation')), 'features': features}
    return layout if layout['id'] and layout['name'] and layout['orientation'] else None


def _axis(value, names):
    if isinstance(value, dict):
        value = [value.get('first'), value.get('second')]
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    first = _match_subject(_text(value[0], 100), names)
    second = _match_subject(_text(value[1], 100), names)
    return [first, second] if first and second and first != second else None


def normalize(plan):
    """Return a best-effort repair of one plan, never raising on model wording."""
    orientation = _text(plan.get('orientation'), 120)
    assets = _assets(plan.get('assets'))
    _unique_names(assets)
    names = [asset['name'] for asset in assets]
    cameras = _cameras(plan.get('cameras'), names)
    return {'orientation': orientation, 'layout': _layout(plan.get('layout'), orientation, cameras),
            'axis': _axis(plan.get('axis'), names), 'assets': assets, 'cameras': cameras}


def build(plan):
    """Return a drawable ``BlockingMap`` for one stored plan, or ``None``."""
    if not isinstance(plan, dict):
        return None
    try:
        return BlockingMap.model_validate(plan)
    except ValidationError:
        pass
    try:
        return BlockingMap.model_validate(normalize(plan))
    except ValidationError:
        return None


def drawable(params):
    """Resolve prompt_params to the diagram this shot can actually show."""
    return build(params.get('blocking_map')) if isinstance(params, dict) else None

"""Short-clip entry instructions; generation still uses the existing skill runtime."""
import json
import re
from prompts.skill_pack import read_skill, task_facts


def opening_message(*, mode, task_type, prompt, scene_id, asset_id, aspect_ratio, duration,
                    output_format='png', frame_count=None, frame_duration_ms=None, reference_media=None):
    rule = json.loads(read_skill("clip_templates"))[mode]
    references = [
        {
            'name': item.get('mention_name') or item.get('name') or f"{item.get('type', 'media')}_{index}",
            'type': item.get('type'),
        }
        for index, item in enumerate(reference_media or [], start=1)
        if isinstance(item, dict) and item.get('type') in {'image', 'video', 'audio'}
    ]
    return rule + '\n' + task_facts({
        'user_idea': prompt, 'task_type': task_type, 'scene_id': scene_id,
        'reference_asset_id': asset_id, 'aspect_ratio': aspect_ratio,
        **({'reference_media': references} if references else {}),
        **({'output_format': 'gif', 'frame_count': frame_count, 'frame_duration_ms': frame_duration_ms}
           if output_format == 'gif' else {'duration': duration}),
    })


def with_references(prompt: str, markers: list[str]) -> str:
    return prompt + ('\n\n' + ' '.join(markers) if markers else '')


ORDINAL_REFERENCE_NAME = re.compile(r"^(?:图片|视频|音频)\d+$")


def render_named_references(prompt: str, bindings: dict[str, str], *, bare_ordinals: bool = False) -> str:
    """Compile exact display-name mentions without changing surrounding speech."""
    active = {key: value for key, value in bindings.items() if key}
    if not active or not prompt:
        return prompt
    escaped = "|".join(re.escape(name) for name in sorted(active, key=len, reverse=True))
    pattern = re.compile(rf"@\{{({escaped})\}}|【@({escaped})】|@({escaped})(?![0-9#])")
    rendered = pattern.sub(lambda match: active[match[1] or match[2] or match[3]], prompt)
    # 片段创作页未使用 @ 提及时，序号默认名（图片1/视频1/音频1）允许裸写引用，与上传顺序一一对应。
    ordinal = {key: value for key, value in active.items() if ORDINAL_REFERENCE_NAME.match(key)} if bare_ordinals else {}
    if ordinal:
        bare_names = "|".join(re.escape(name) for name in sorted(ordinal, key=len, reverse=True))
        bare = re.compile(rf"(?<![@A-Za-z0-9_])({bare_names})(?![0-9A-Za-z_])")
        rendered = bare.sub(lambda match: ordinal[match[1]], rendered)
    return rendered

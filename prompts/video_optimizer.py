"""Host output contract for optional official video prompt references."""
import json
import re


def asset_markers(prompt: str) -> set[str]:
    return {match[0] for match in re.finditer(r'@\{([^{}]+)\}', prompt)
            if ':' not in match[1] and not re.fullmatch(r'(?:参考图|图片|图|视频|音频)\d+', match[1])}


def validate_asset_markers(prompt: str, generic: str) -> None:
    missing = asset_markers(generic) - asset_markers(prompt)
    if missing:
        raise ValueError('保留原稿的资产引用标记，不得改成普通名称：' + '、'.join(sorted(missing)))


def render_optimizer_instructions(skill: str, files: dict[str, str]) -> str:
    return (
        '请严格按照下方所选目标视频模型的官方提示词优化技能包，将已确认的通用分镜提示词改写为目标模型专项提示词。'
        '完整保留原分镜的剧情动作、时间节奏、台词原文与最终成片视觉风格；正文描述语言遵循当前任务语言（中文项目输出简体中文，英文项目输出英文）。'
        '以 submitted_media 作为本次实际提交附件的有序清单，按图片、视频、音频各模态从 1 独立编号，并将每个出镜视觉资产绑定到其真实图片编号，全篇编号保持一致，严禁凭空编造未提交的附件编号。'
        '必须在对应主体定义或画面描述中至少保留一次原始的 @{资产标准名} 及 @{资产标准名#形态名} 平台身份标记；尚未生成实图的资产保留其 @{...} 标记以便宿主注入文字设定，不得虚构图片编号。'
        '若使用 H3 全参考规范，请在有实图的 <Subject N> 定义中引用对应的 <Picture N>。'
        '下方技能包仅约束返回结构中 prompt 字符串字段内部的文本排版，不改变宿主的 JSON 响应结构：\n'
        + json.dumps({'reference_skill': skill, 'reference_files': files}, ensure_ascii=False)
        + '\n请将完整的目标模型专项提示词填入必填的 prompt 字符串字段，直接提交宿主结构化结果，不附加代码块围栏或额外解释。'
    )


def fuse_storyboard_method_with_optimizer(method: dict, optimizer: dict) -> dict:
    """Attach the complete video optimizer skill package to a single-pass storyboard generation run."""
    if optimizer.get('mode') != 'optimize' or not optimizer.get('files'):
        return method
    skill_name = optimizer['skill']
    optimizer_refs = [
        {
            'name': f'video-optimizer/{skill_name}/{rel_path}',
            'content': content,
            'render_placeholders': False,
        }
        for rel_path, content in sorted(optimizer['files'].items())
    ]
    fusion_note = (
        f'\n\n## 单次融合直出目标视频模型提示词（{skill_name}）\n'
        f'本次分镜拆解已选定目标视频模型（类型：{optimizer.get("model_type") or "default"}），'
        f'参考资料中已完整附带该模型的官方提示词优化技能包 `video-optimizer/{skill_name}/*`。\n'
        '请在同一次响应中同时完成以下两项职责：\n'
        '1. **导演拆镜与结构化字段**：严格遵循上文分镜技能规范与 `shot_duration_range` 时长边界拆解剧本，'
        '完整填写当前响应 Schema 要求的全部结构化字段与子镜头明细。\n'
        f'2. **直出目标模型专项提示词（`model_prompt` 字段）**：严格按照 `video-optimizer/{skill_name}/*` 的完整写作规范、段落模板与多模态引用语法，'
        '将本镜规划的全部子镜头（景别、机位角度、运镜、人物站位、微表情动作、台词语气、音效细节）无损编译为可提交给该视频模型的最终 `model_prompt` 正文（严禁将多子镜头退化压缩为笼统概述）：\n'
        '   - 当前为自动化新视频生成场景，忽略技能包中升级命令（如 `npx`）、交互式追问或视频擦除/延长分支，只输出纯提示词正文，不含解释与代码块围栏；\n'
        '   - 必须在 `model_prompt` 中保留本镜所有出场与发声资产的平台身份标记 `@{资产标准名}`（或 `@{资产标准名#形态名}`），'
        '不可将花括号引用改写成无标记普通名字；若该模型语法需要 `@图片1` / `@音频1` 等编号，可按本镜出镜角色→场景→道具顺序绑定编号并同时保留 `@{资产标准名}`；\n'
        '   - 严格遵循该模型技能对台词原文、音效标记及参数分离（不把画幅比例与总秒数写成接口指令句）的要求。'
    )
    return {
        **method,
        'instructions': method['instructions'] + fusion_note,
        'references': [*method.get('references', []), *optimizer_refs],
    }


def normalize_fused_model_prompt(model_prompt: str | None, generic_prompt: str) -> str | None:
    """Clean a fused one-pass model_prompt and deterministically restore any bare asset markers."""
    raw = (model_prompt or '').strip()
    if not raw:
        return None
    fenced = re.fullmatch(r'```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)\s*```', raw)
    cleaned = (fenced[1] if fenced else raw).strip()
    if not cleaned:
        return None
    required = sorted(asset_markers(generic_prompt), key=len, reverse=True)
    present = asset_markers(cleaned)
    still_missing: list[str] = []
    for marker in required:
        if marker in present:
            continue
        inner = marker[2:-1]  # strip @{ and }
        at_plain = f'@{inner}'
        if at_plain in cleaned:
            cleaned = cleaned.replace(at_plain, marker)
            present.add(marker)
            continue
        base_name = inner.split('#', 1)[0]
        if inner in cleaned:
            cleaned = cleaned.replace(inner, marker, 1)
            present.add(marker)
            continue
        if base_name != inner and f'@{base_name}' in cleaned:
            cleaned = cleaned.replace(f'@{base_name}', marker, 1)
            present.add(marker)
            continue
        if base_name != inner and base_name in cleaned:
            cleaned = cleaned.replace(base_name, marker, 1)
            present.add(marker)
            continue
        still_missing.append(marker)
    if still_missing:
        cleaned = f'{cleaned}\n' + ' '.join(still_missing)
    return cleaned

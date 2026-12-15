"""SeedAudio-1.5 声音质感与补全提示词转换器（遵循 seed-audio-1-5-pe 画面脚本转声音脚本规范）。

仅负责无副作用的提示词转换与固定语言规则渲染：
- 完整保真所有待发声台词、旁白、内心独白与语气说明（绝不依赖 ASR，不增删改台词文字）；
- 绑定角色音色参考（@音频1 ~ @音频6）；
- 提取保留物理动作、材质接触与空间环境音效，剥离纯视觉摄影、镜头、比例与禁止项指令。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from utils.prompt_language import normalize_prompt_language

_DURATION_TOKEN_RE = re.compile(r"@\{(?:镜头时长|Shot Duration)\s*[:：]\s*([^}]*)\}")
_MEDIA_TOKEN_RE = re.compile(r"@\{(?:参考图片|参考视频|参考音频|图片|视频|音频|Reference Image|Reference Video|Reference Audio)\s*[:：][^}]*\}")
_ASSET_BRACE_RE = re.compile(r"@\{([^}:：]+)\}")
_AT_VISUAL_REF_RE = re.compile(r"@(?:图片|图|视频|Image|Picture|Video)\s*\d+", re.IGNORECASE)
_AT_AUDIO_REF_RE = re.compile(r"@(?:音频|Audio)\s*(\d+)", re.IGNORECASE)
_ANGLE_PICTURE_RE = re.compile(r"<Picture\s+\d+>", re.IGNORECASE)
_ANGLE_AUDIO_RE = re.compile(r"<Audio\s+(\d+)>", re.IGNORECASE)

# Director 1.5 台词与音效行
_DIRECTOR_CUT_HEADER_RE = re.compile(
    r"^\s*(?:镜号|Shot)\s*[:：]\s*(\d+)\s*[|｜](.+)$",
    re.IGNORECASE,
)
_DIRECTOR_DIALOGUE_RE = re.compile(
    r"^\s*(?:台词|Dialogue)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
_DIRECTOR_SFX_RE = re.compile(
    r"^\s*(?:音效|Sound Effects?|SFX)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
_DIRECTOR_DIALOGUE_DETAIL_RE = re.compile(
    r"^(?:\[([^\]]+)\]\s*)?([^:：]+?)\s*[:：]\s*(.+)$"
)

# Storyboard 1.0 栏目与时间轴
_SECTION_HEADER_RE = re.compile(r"^\s*(?:【([^】]+)】|\[([^\]]+)\])\s*$")
_SB10_ENV_SOUND_RE = re.compile(r"^\s*(?:环境音|同步声音|Ambient sound|Synchronous sound)\s*[:：]\s*(.+)$", re.IGNORECASE)
_SB10_VOICE_TIMELINE_RE = re.compile(r"^\s*(?:人声时间轴|Voice timeline)\s*[:：]\s*(.+)$", re.IGNORECASE)
_SB10_TIMED_SPEECH_RE = re.compile(
    r"^(?:(\d+(?:\.\d+)?s?\s*[-–—]\s*\d+(?:\.\d+)?s?)\s*[:：]\s*)?([^:：“\"「]+?)\s*[:：]\s*[“\"「]?(.+?)[”\"」]?\s*$"
)

_NONE_VALUES = {
    "无",
    "无对白",
    "无台词",
    "无音效",
    "无人物台词、旁白或人物内心 os",
    "none",
    "no dialogue",
    "n/a",
    "-",
}

_PURE_VISUAL_PREFIXES = (
    "画风：",
    "visual style:",
    "[画面美学风格]",
    "[visual aesthetic]",
    "[环境光影]",
    "[environment and lighting]",
    "[人物站位]",
    "[character blocking]",
    "[要求]",
    "[requirements]",
    "强约束内容",
    "【必须保持一致】",
    "【禁止双胞胎效果】",
    "【禁止字幕",
    "摄影规格：",
    "色彩基调：",
    "特效禁令：",
    "首帧参考：",
    "尾帧参考：",
    "空间定位图",
    "镜内切点：",
    "internal cuts:",
    "运镜：",
    "camera movement:",
    "时间范围：",
    "time range:",
    "总时长：",
    "total duration:",
)

_SKIP_SECTIONS = {
    "禁止项",
    "prohibitions",
    "风格定调",
    "style direction",
    "角色 / 道具 / 场景引用",
    "character / prop / scene references",
    "转场方式",
    "transition",
    "特效规范",
    "effect rules",
}


def _clean_inline_tokens(text: str) -> str:
    cleaned = _DURATION_TOKEN_RE.sub(lambda m: m.group(1).strip(), text)
    cleaned = _MEDIA_TOKEN_RE.sub("", cleaned)
    cleaned = _ASSET_BRACE_RE.sub(lambda m: m.group(1).strip(), cleaned)
    cleaned = _AT_VISUAL_REF_RE.sub("", cleaned)
    cleaned = _ANGLE_PICTURE_RE.sub("", cleaned)
    cleaned = _ANGLE_AUDIO_RE.sub(lambda m: f"@音频{m.group(1)}", cleaned)
    cleaned = _AT_AUDIO_REF_RE.sub(lambda m: f"@音频{m.group(1)}", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _is_none_value(value: str) -> bool:
    normalized = value.strip().rstrip("。.!！").casefold()
    return not normalized or normalized in _NONE_VALUES


def _speaker_audio_map(voice_bindings: Sequence[dict]) -> tuple[dict[str, str], list[str]]:
    """Build speaker -> @音频X mapping (up to 6 references per SeedAudio-1.5 spec)."""
    mapping: dict[str, str] = {}
    header_notes: list[str] = []
    for idx, item in enumerate(list(voice_bindings)[:6], start=1):
        tag = f"@音频{idx}"
        subjects = [str(s).strip() for s in (item.get("subjects") or []) if str(s).strip()]
        nickname = str(item.get("nickname") or "").strip()
        for name in subjects:
            mapping.setdefault(name, tag)
        if subjects:
            joined = "、".join(subjects)
            header_notes.append(f"{joined}参考{tag}音色")
        elif nickname:
            header_notes.append(f"参考音色{idx}（{nickname}）对应{tag}")
    return mapping, header_notes


def _lookup_speaker_tag(speaker: str, speaker_map: dict[str, str]) -> str | None:
    clean_speaker = re.sub(r"[（(][^）)]*[）)]", "", speaker).strip()
    if clean_speaker in speaker_map:
        return speaker_map[clean_speaker]
    for registered, tag in speaker_map.items():
        if registered and (registered in clean_speaker or clean_speaker in registered):
            return tag
    return None


def _format_dialogue_entry(
    speaker: str,
    spoken: str,
    *,
    tone: str = "",
    speaker_map: dict[str, str],
    language: str = "zh",
) -> str:
    raw_speaker = speaker.strip()
    is_os = any(flag in raw_speaker.upper() for flag in ("OS", "内心独白", "内心"))
    is_narrator = any(flag in raw_speaker for flag in ("旁白", "Narrator", "narrator"))
    is_offscreen = any(flag in raw_speaker for flag in ("画外", "off-screen", "offscreen", "VO"))
    base_speaker = re.sub(r"\s*[（(][^）)]*[）)]\s*", "", raw_speaker).strip() or ("旁白" if language == "zh" else "Speaker")
    audio_tag = _lookup_speaker_tag(base_speaker, speaker_map)

    clean_spoken = spoken.strip()
    if (clean_spoken.startswith(("“", '"', "「", "『")) and clean_spoken.endswith(("”", '"', "」", "』")) and len(clean_spoken) >= 2):
        clean_spoken = clean_spoken[1:-1].strip()

    if language == "en":
        ref_part = f" ({audio_tag})" if audio_tag else ""
        qualifier = " (inner monologue, close perspective)" if is_os else (" (off-screen)" if is_offscreen else "")
        tone_part = f" in a {tone} tone" if tone else " at a natural pace"
        label = "Narrator" if is_narrator else base_speaker
        return f'{label}{ref_part}{qualifier} says{tone_part}: "{clean_spoken}"'

    ref_part = f"（{audio_tag}）" if audio_tag else ""
    delivery_parts: list[str] = []
    if is_os:
        delivery_parts.append("内心独白近景贴耳质感")
    elif is_offscreen:
        delivery_parts.append("画外空间传声")
    if tone:
        delivery_parts.append(f"以{tone}的语气")
    else:
        delivery_parts.append("以自然贴合情境的语气")
    delivery = "、".join(delivery_parts)
    label = "旁白" if is_narrator else base_speaker
    return f"{label}{ref_part}{delivery}说：“{clean_spoken}”"


def build_seed_audio_enhancement_script(
    raw_prompt: str,
    *,
    duration_seconds: float | None = None,
    voice_bindings: Sequence[dict] = (),
    language: str = "zh",
) -> str:
    """将分镜提示词或视频生成提示词无损转换为 SeedAudio-1.5 声音质感与补全提示词。"""
    lang = normalize_prompt_language(language)
    speaker_map, binding_notes = _speaker_audio_map(voice_bindings)
    text = (raw_prompt or "").replace("\r\n", "\n").strip()
    if not text:
        if lang == "en":
            return (
                "Synchronize sound design to the reference video's actions and spatial depth, "
                "completing material contact Foley and ambient layering while repairing audio artifacts."
            )
        return "依据参考视频中的画面动作、空间纵深与节奏补充细腻的材质接触音效与环境底声，修复原音轨瑕疵。"

    events: list[str] = []
    ambient_notes: list[str] = []
    seen_lines: set[str] = set()

    in_material_ref_block = False
    current_section = ""

    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.startswith("###"):
            in_material_ref_block = "素材引用" in stripped or "Material" in stripped
            continue
        if in_material_ref_block:
            if stripped.startswith(("[", "镜号", "Shot:", "【")):
                in_material_ref_block = False
            else:
                continue

        sec_match = _SECTION_HEADER_RE.match(stripped)
        if sec_match:
            current_section = (sec_match.group(1) or sec_match.group(2) or "").strip()
            continue
        if current_section.casefold() in _SKIP_SECTIONS:
            continue

        lowered = stripped.casefold()
        if any(lowered.startswith(prefix.casefold()) for prefix in _PURE_VISUAL_PREFIXES):
            continue

        # 1. Director 1.5 [情绪氛围] / [内容概述]
        if stripped.startswith(("[情绪氛围]", "[Emotional Tone]")):
            mood = _clean_inline_tokens(stripped.split("：", 1)[-1].split(":", 1)[-1])
            if not _is_none_value(mood):
                ambient_notes.append(f"整体情绪氛围：{mood}" if lang == "zh" else f"Overall mood: {mood}")
            continue
        if stripped.startswith(("[内容概述]", "[Content Summary]")):
            continue

        # 2. Director 1.5 镜号行（提取场次环境与可听动作线索，剥离景别/机位/备注）
        cut_match = _DIRECTOR_CUT_HEADER_RE.match(stripped)
        if cut_match:
            fields = [part.strip() for part in re.split(r"[|｜]", cut_match.group(2))]
            if len(fields) >= 7:
                location = _clean_inline_tokens(fields[1])
                action_desc = _clean_inline_tokens(fields[6])
                # 去掉纯镜头运动词但保留有动作意义的现场事件作为音效定位上下文
                action_desc = re.sub(r"镜头[^，。；]*[，；]?", "", action_desc).strip()
                if location and f"场景：{location}" not in seen_lines and len(ambient_notes) < 2:
                    seen_lines.add(f"场景：{location}")
                    ambient_notes.append(f"空间环境：{location}" if lang == "zh" else f"Environment: {location}")
                if action_desc and len(action_desc) <= 120:
                    events.append(f"随画面动作（{action_desc}）" if lang == "zh" else f"Matching action ({action_desc})")
            continue

        # 3. Director 1.5 台词行
        dlg_match = _DIRECTOR_DIALOGUE_RE.match(stripped)
        if dlg_match:
            body = _clean_inline_tokens(dlg_match.group(1))
            if _is_none_value(body):
                continue
            detail = _DIRECTOR_DIALOGUE_DETAIL_RE.match(body)
            if detail:
                tone = (detail.group(1) or "").strip()
                speaker = detail.group(2).strip()
                spoken = detail.group(3).strip()
                rendered = _format_dialogue_entry(speaker, spoken, tone=tone, speaker_map=speaker_map, language=lang)
            else:
                rendered = _format_dialogue_entry("说话者" if lang == "zh" else "Speaker", body, speaker_map=speaker_map, language=lang)
            if rendered not in seen_lines:
                seen_lines.add(rendered)
                events.append(rendered)
            continue

        # 4. Director 1.5 音效行 / Storyboard 1.0 环境音行
        sfx_match = _DIRECTOR_SFX_RE.match(stripped) or _SB10_ENV_SOUND_RE.match(stripped)
        if sfx_match:
            sfx_body = _clean_inline_tokens(sfx_match.group(1))
            if not _is_none_value(sfx_body):
                line = f"同步音效：{sfx_body}。" if lang == "zh" else f"Sound effects: {sfx_body}."
                if line not in seen_lines:
                    seen_lines.add(line)
                    events.append(line)
            continue

        # 5. Storyboard 1.0 人声时间轴 / 人物台词 / 旁白段落
        vt_match = _SB10_VOICE_TIMELINE_RE.match(stripped)
        if vt_match:
            vt_body = _clean_inline_tokens(vt_match.group(1))
            if not _is_none_value(vt_body):
                for clause in re.split(r"[；;]\s*", vt_body):
                    if not clause.strip():
                        continue
                    sp_match = _SB10_TIMED_SPEECH_RE.match(clause.strip())
                    if sp_match:
                        rendered = _format_dialogue_entry(
                            sp_match.group(2),
                            sp_match.group(3),
                            speaker_map=speaker_map,
                            language=lang,
                        )
                        if rendered not in seen_lines:
                            seen_lines.add(rendered)
                            events.append(rendered)
            continue

        if current_section in {"人物台词", "旁白 / 内心 OS", "Dialogue", "Narration / Inner Monologue"}:
            clean_line = _clean_inline_tokens(stripped)
            if _is_none_value(clean_line):
                continue
            sp_match = _SB10_TIMED_SPEECH_RE.match(clean_line)
            if sp_match:
                rendered = _format_dialogue_entry(
                    sp_match.group(2),
                    sp_match.group(3),
                    speaker_map=speaker_map,
                    language=lang,
                )
            else:
                rendered = _format_dialogue_entry(
                    "旁白" if "旁白" in current_section or "Narration" in current_section else ("说话者" if lang == "zh" else "Speaker"),
                    clean_line,
                    speaker_map=speaker_map,
                    language=lang,
                )
            if rendered not in seen_lines:
                seen_lines.add(rendered)
                events.append(rendered)
            continue

        # 6. 通用提示词中带引号的对白（如 H3 / Seedance / HappyWan 优化后自然语言稿）
        if any(q in stripped for q in ("“", "”", '"', "「", "」")) and any(w in stripped for w in ("说", "道", "喊", "问", "答", "says", "speaks", "shouts", "whispers")):
            clean_line = _clean_inline_tokens(stripped)
            if clean_line and clean_line not in seen_lines:
                seen_lines.add(clean_line)
                events.append(clean_line)

    header_parts: list[str] = []
    if duration_seconds and duration_seconds > 0:
        dur_label = f"{duration_seconds:g}"
        header_parts.append(f"总时长 {dur_label} 秒。" if lang == "zh" else f"Total duration {dur_label} seconds.")
    if lang == "zh":
        header_parts.append(
            "音频规格：采样率约为 44.1 kHz，双声道。依据参考视频中的画面动作、口型时机与空间纵深同步生成高质感声音，补充细腻的材质接触、动作拟音与连贯环境底声，对白人声清晰自然居前，修复原音轨瑕疵。"
        )
    else:
        header_parts.append(
            "Audio quality: ~44.1 kHz stereo. Synchronize dialogue and Foley strictly to the reference video's lip movements, physical actions, and spatial depth, completing material textures and clean ambient layering while repairing audio artifacts."
        )
    if binding_notes:
        header_parts.append(("角色音色绑定：" + "；".join(binding_notes) + "。") if lang == "zh" else ("Voice bindings: " + "; ".join(binding_notes) + "."))
    if ambient_notes:
        header_parts.append("；".join(ambient_notes) + "。")

    if not events:
        fallback_clean = _clean_inline_tokens(text)
        if fallback_clean and len(fallback_clean) <= 1500:
            events.append(fallback_clean)

    body_text = "\n".join(events)
    full = "\n\n".join(part for part in ("\n".join(header_parts), body_text) if part.strip())
    return full[:9800]


def build_episode_seed_audio_enhancement_script(
    scene_prompts: Sequence[tuple[int, float, str]],
    *,
    total_duration_seconds: float | None = None,
    language: str = "zh",
) -> str:
    """将整集多镜头脚本汇总为单条 SeedAudio-1.5 声音质感增强提示词草稿。"""
    lang = normalize_prompt_language(language)
    combined_lines: list[str] = []
    for sequence, _duration, raw in scene_prompts:
        cleaned = (raw or "").strip()
        if not cleaned:
            continue
        label = f"【镜头 {sequence}】" if lang == "zh" else f"[Shot {sequence}]"
        combined_lines.append(f"{label}\n{cleaned}")
    if not combined_lines:
        return build_seed_audio_enhancement_script(
            "",
            duration_seconds=total_duration_seconds,
            language=lang,
        )
    return build_seed_audio_enhancement_script(
        "\n\n".join(combined_lines),
        duration_seconds=total_duration_seconds,
        language=lang,
    )


AudioPromptIntentPreset = str

AUDIO_PROMPT_INTENT_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "auto_foley": {
        "zh": "智能匹配画面动作与环境底声：根据视频实际空间环境与人物动作补充自然的材质接触拟音和连贯空间环境音，保留原有人声对白清晰居前，不强加无关背景音乐。",
        "en": "Auto-match visual actions and spatial ambience: add natural physical contact Foley and coherent room/outdoor ambience matching the video while keeping any original speech clear in the foreground, without adding unrelated BGM.",
    },
    "clean_dialogue": {
        "zh": "对白清晰与原声质感修复：以人物原声/对白清晰干净居前为核心，修复原音轨底噪与瑕疵，仅保留极克制的真实空间底色，不添加背景音乐或夸张声响。",
        "en": "Dialogue clarity and audio restoration: keep speech clean, natural, and foregrounded while repairing audio artifacts, with minimal realistic room tone and no background music.",
    },
    "cinematic_bgm": {
        "zh": "补充契合氛围配乐与环境声：在贴合画面动作拟音与空间底声的基础上，设计一段契合画面情绪与题材风格的克制背景配乐（有对白时自动避让人声，结尾自然收束）。",
        "en": "Add mood-matching background score and ambience: complement action Foley and spatial ambience with a restrained musical score tailored to the scene's mood (ducking gently under speech and resolving naturally at the end).",
    },
    "action_impact": {
        "zh": "强化动作节奏与材质细节音效：突出动作起音、衣物/器物接触、脚步与空间反射层次，声音主次分明、干脆利落，不凭空捏造爆炸或未出现的声源。",
        "en": "Enhance physical action and material Foley details: emphasize crisp action attacks, movement/cloth/object contact, footsteps, and spatial reflections without inventing unseen explosions or sources.",
    },
}

_SELF_UPDATE_NOTICE_RE = re.compile(
    r"^\s*本次未能自动升级\s*seed-audio-1-5-pe[，,。.\s]*将按当前本地版本继续[。.]?\s*$",
    re.MULTILINE,
)
_CODE_FENCE_RE = re.compile(r"^\s*```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)\s*```\s*$")


def clean_optimized_seed_audio_prompt(raw_output: str) -> str:
    """剥离模型可能附带的升级回退提示或代码围栏，保留纯 SeedAudio-1.5 提示词正文。"""
    cleaned = (raw_output or "").replace("\r\n", "\n").strip()
    if not cleaned:
        return ""
    cleaned = _SELF_UPDATE_NOTICE_RE.sub("", cleaned).strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
        cleaned = _SELF_UPDATE_NOTICE_RE.sub("", cleaned).strip()
    return cleaned[:9800]


def is_generic_default_audio_prompt(text: str | None) -> bool:
    """判断输入是否仅为系统空白默认占位句（此时允许 AI 完全依据视频画面与快捷方向生成全新声音脚本）。"""
    normalized = (text or "").strip()
    if not normalized:
        return True
    defaults = {
        build_seed_audio_enhancement_script("", language="zh").strip(),
        build_seed_audio_enhancement_script("", language="en").strip(),
    }
    return normalized in defaults


def render_seed_audio_pe_optimization_prompt(
    *,
    skill_files: dict[str, str],
    user_input: str = "",
    intent_preset: AudioPromptIntentPreset = "auto_foley",
    duration_seconds: float | None = None,
    output_format: str | None = None,
    sample_rate: int | None = None,
    episode_script: str | None = None,
    has_visual_frames: bool = False,
    language: str = "zh",
) -> tuple[str, str]:
    """基于官方 `seed-audio-1-5-pe` 技能包渲染音频增强提示词智能生成/优化的 system 与 user 提示词。"""
    import json

    lang = normalize_prompt_language(language)
    preset_key = intent_preset if intent_preset in AUDIO_PROMPT_INTENT_DESCRIPTIONS else "auto_foley"
    preset_desc = AUDIO_PROMPT_INTENT_DESCRIPTIONS[preset_key][lang]
    effective_user_input = "" if is_generic_default_audio_prompt(user_input) else (user_input or "").strip()

    ordered_skill_blocks = "\n\n".join(
        f"=== OFFICIAL SKILL FILE: seed-audio-1-5-pe/{rel_path} ===\n{content}"
        for rel_path, content in sorted(skill_files.items())
    )

    if lang == "en":
        system_instructions = (
            "You are a professional sound director and SeedAudio-1.5 prompt specialist executing the official "
            "`seed-audio-1-5-pe` skill package inside a non-interactive web studio.\n"
            "CRITICAL RUNTIME RULES:\n"
            "1. The `seed-audio-1-5-pe` skill package below is already updated to latest by the host. NEVER attempt to run "
            "`npx` shell commands, and NEVER output any self-update notice (such as '本次未能自动升级 seed-audio-1-5-pe…'), "
            "preamble, explanation, diagnostic commentary, or Markdown code fences.\n"
            "2. Because this is a one-click studio button (not a multi-turn Q&A chat), do NOT stop to ask clarifying questions "
            "for ordinary missing details. Produce one complete, ready-to-submit SeedAudio-1.5 natural-language prompt directly.\n"
            "3. Strictly obey all `seed-audio-1-5-pe` principles:\n"
            "   - Preserve 100% of any user-supplied or episode-script spoken dialogue text, speaker assignment, numbers, and order verbatim (never invent new spoken lines, narration, or singing when none were given).\n"
            "   - If keyframe images extracted from the reference video are attached, use ONLY clearly visible scene environments, lighting/weather cues, and physical actions/materials from those frames to design authentic spatial ambience and action Foley (plus restrained mood music ONLY if the user or selected preset requests music). Do NOT invent unseen events or guess character voice age/pitch from appearance.\n"
            "   - Obey timestamp authorization: when only total duration (<= 360s) is given without explicit per-segment timestamps or timeline authorization, state total duration naturally at the start and organize by event order (`at the beginning`, `then`, `as the action unfolds`, `at the end`) — NEVER invent `[0s:Xs]` timestamp tags.\n"
            "   - Respect user delivery settings (sample rate / format): do not prepend a conflicting `~40.00 kHz` header if the user selected another sample rate.\n"
            "   - Output ONLY the final SeedAudio-1.5 prompt text in English (preserving any non-English dialogue in its original language).\n\n"
            f"{ordered_skill_blocks}"
        )
    else:
        system_instructions = (
            "你是专业影视声音导演与 SeedAudio-1.5 提示词专家，正在无交互式终端的创作工作台中执行官方 `seed-audio-1-5-pe` 技能包，帮助不熟悉声音提示词的用户一键生成或优化高质量音频增强提示词。\n"
            "【宿主运行时强制规则】\n"
            "1. 下方附带的官方 `seed-audio-1-5-pe` 技能包已由平台预置为最新版本：**严禁**尝试执行任何 `npx` 终端命令，也**严禁**在输出中出现「本次未能自动升级 seed-audio-1-5-pe，将按当前本地版本继续。」、开场白、修改说明、自检过程或 Markdown 代码块围栏（```）。\n"
            "2. 当前为工作台一键生成/润色场景（非多轮对话）：对于普通简略输入或未填写提示词的情况，切勿向用户反问追问，直接结合已提供的视频信息与增强方向输出一条可直接提交给 SeedAudio-1.5 的完整自然语言提示词正文。\n"
            "3. 严格遵守官方 `seed-audio-1-5-pe` 的全部创作与保真原则：\n"
            "   - **台词保真与禁编台词**：若用户输入或剧集脚本中包含待发声台词/旁白，100% 保留台词文字、说话人、数字与顺序（仅可按指南微调表演标点与引号外语气）；若用户与剧集脚本均未提供具体台词，**严禁凭画面编造任何新台词、旁白、唱词或语气词**，也不要从人物外貌臆测固有声线年龄/音高。\n"
            "   - **结合视频关键帧与剧集上下文**：若消息中附带了从参考视频提取的关键帧画面，请依据画面中**明确可见**的空间环境（室内外材质、天气光影氛围）、人物肢体动作与器物交互，结合用户所选「增强方向」写出具体、克制、有层次的环境底声与物理动作拟音（仅在增强方向或用户明确要求配乐时设计适量契合配乐，否则不强加配乐），同时保留“依据参考视频中的画面动作与节奏同步匹配声音”的锚定关系，不虚构关键帧未呈现的剧情事件。\n"
            "   - **时间编排红线**：总时长上限为 360 秒（6 分钟）。仅提供视频总时长而用户未给出分段秒数、也未要求拆分时间轴时，只在开头自然交代总时长（如“总时长 26.1 秒。”），后续用“开头、随后、伴随画面动作、结尾”等自然事件顺序组织，**绝不擅自新增 `[0.0s:5.0s]` 等时间戳区间标签**。\n"
            "   - **交付规格兼容**：若用户已选定特定采样率（如 24 kHz 或 48 kHz），不要机械冠以冲突的“采样率约为 40.00 kHz”头部；无冲突时可自然引导整体风格与清晰听感。\n"
            "   - **纯正文输出**：只输出最终的一条中文提示词正文（若原台词含外语则保留原台词语种）。\n\n"
            f"{ordered_skill_blocks}"
        )

    task_payload: dict[str, object] = {
        "selected_enhancement_direction": preset_desc,
        "has_extracted_video_keyframes": has_visual_frames,
    }
    if duration_seconds and duration_seconds > 0:
        task_payload["video_total_duration_seconds"] = round(min(float(duration_seconds), 360.0), 2)
    if sample_rate and sample_rate > 0:
        task_payload["target_sample_rate_hz"] = int(sample_rate)
    if output_format:
        task_payload["target_output_format"] = output_format
    if episode_script and episode_script.strip():
        task_payload["episode_storyboard_script"] = episode_script.strip()[:6000]
    if effective_user_input:
        task_payload["user_raw_prompt_or_wish"] = effective_user_input
    else:
        task_payload["user_raw_prompt_or_wish"] = (
            "（用户未手写提示词，请直接依据附带的视频画面/剧集脚本与所选增强方向，按照 seed-audio-1-5-pe 规范生成最贴合本视频的声音增强提示词）"
            if lang == "zh"
            else "(The user did not write a manual prompt; generate an idiomatic SeedAudio-1.5 audio enhancement prompt directly from the attached video frames / episode script and selected enhancement direction.)"
        )

    user_message = json.dumps(task_payload, ensure_ascii=False, indent=2)
    return system_instructions, user_message


_UPDATED_PROMPT_BLOCK_RE = re.compile(
    r"<updated_prompt>\s*([\s\S]*?)\s*</updated_prompt>",
    re.IGNORECASE,
)


def parse_agent_audio_turn_output(raw_text: str) -> tuple[str | None, str]:
    """从助手响应中分离 `<updated_prompt>...</updated_prompt>` 新提示词与对话回复说明。"""
    cleaned_raw = _SELF_UPDATE_NOTICE_RE.sub("", (raw_text or "").replace("\r\n", "\n")).strip()
    if not cleaned_raw:
        return None, ""
    match = _UPDATED_PROMPT_BLOCK_RE.search(cleaned_raw)
    if match:
        extracted_prompt = clean_optimized_seed_audio_prompt(match.group(1))
        reply = (cleaned_raw[: match.start()] + "\n" + cleaned_raw[match.end() :]).strip()
        reply = re.sub(r"\n{3,}", "\n\n", reply).strip()
        return (extracted_prompt or None), reply
    return None, cleaned_raw


def render_seed_audio_agent_turn_prompt(
    *,
    skill_files: dict[str, str],
    current_prompt: str = "",
    user_message: str = "",
    conversation_history: Sequence[dict[str, str]] = (),
    auto_initial: bool = False,
    intent_preset: AudioPromptIntentPreset = "auto_foley",
    initial_wish: str = "",
    duration_seconds: float | None = None,
    output_format: str | None = None,
    sample_rate: int | None = None,
    episode_script: str | None = None,
    has_visual_frames: bool = False,
    language: str = "zh",
) -> tuple[str, str]:
    """渲染详情页右侧「创作助手」的多轮声音提示词生成与协同修改提示词（基于官方 `seed-audio-1-5-pe`）。"""
    import json

    lang = normalize_prompt_language(language)
    preset_key = intent_preset if intent_preset in AUDIO_PROMPT_INTENT_DESCRIPTIONS else "auto_foley"
    preset_desc = AUDIO_PROMPT_INTENT_DESCRIPTIONS[preset_key][lang]
    effective_current = "" if is_generic_default_audio_prompt(current_prompt) else (current_prompt or "").strip()

    ordered_skill_blocks = "\n\n".join(
        f"=== OFFICIAL SKILL FILE: seed-audio-1-5-pe/{rel_path} ===\n{content}"
        for rel_path, content in sorted(skill_files.items())
    )

    if lang == "en":
        system_instructions = (
            "You are the right-side Creation Assistant in the Video Audio Enhancement studio, collaborating with the user "
            "to craft and refine the SeedAudio-1.5 prompt shown in the left-side prompt editor using the official `seed-audio-1-5-pe` skill.\n"
            "CRITICAL RUNTIME & OUTPUT PROTOCOL:\n"
            "1. The `seed-audio-1-5-pe` skill below is pre-installed at latest version. NEVER run or mention `npx` self-update commands, "
            "and NEVER output '本次未能自动升级 seed-audio-1-5-pe…' or Markdown code fences around XML tags.\n"
            "2. OUTPUT FORMAT:\n"
            "   - Whenever you create or modify the left-side audio enhancement prompt (including initial video analysis or applying user edits), "
            "output the COMPLETE ready-to-submit SeedAudio-1.5 prompt wrapped inside `<updated_prompt>...</updated_prompt>` first, "
            "followed by a concise 1–3 sentence reply explaining the sound design highlights and reminding the user they can tweak manually, ask for changes, or click 'Start Audio Enhancement' when satisfied.\n"
            "   - ONLY if the user asks a pure consultation question and explicitly asks NOT to modify the current prompt, reply directly without `<updated_prompt>`.\n"
            "3. Follow all `seed-audio-1-5-pe` rules strictly:\n"
            "   - Preserve 100% of any user-provided or episode-script spoken dialogue verbatim (never invent new dialogue/narration from visuals alone).\n"
            "   - Use attached video keyframes (if present) ONLY for clearly visible spatial ambience and physical action/material Foley (plus music ONLY when requested by preset or user).\n"
            "   - Obey timestamp authorization: with only total duration (<= 360s) and no user-authorized timeline split, state total duration naturally at the start and organize by event sequence without inventing `[0s:Xs]` tags.\n\n"
            f"{ordered_skill_blocks}"
        )
    else:
        system_instructions = (
            "你是视频编辑工作台右侧的「创作助手」，内置官方 `seed-audio-1-5-pe` 技能包，负责与用户协同生成和修改左侧编辑器中的「声音增强提示词」。\n"
            "【宿主运行时与输出协议】\n"
            "1. 下方官方 `seed-audio-1-5-pe` 技能包已预置为最新版：**严禁**执行或提及 `npx` 升级命令，**严禁**输出「本次未能自动升级 seed-audio-1-5-pe，将按当前本地版本继续。」。\n"
            "2. **左栏联动输出格式（必须严格遵守）**：\n"
            "   - 当你需要首次看片生成提示词，或按用户意见修改/重写左侧提示词时：必须先用 `<updated_prompt>完整的新提示词正文</updated_prompt>` 包裹可直接提交给 SeedAudio-1.5 的完整提示词正文（标签内只放纯提示词正文，不含解释或 ``` 代码围栏），然后在 `</updated_prompt>` 标签外写 1～3 句简洁自然的助手回复，向用户说明本次设计/调整的声音重点，并提示用户确认无误后即可点击左侧「确认提示词，开始音频增强」。\n"
            "   - 仅当用户只是单纯提问讨论（或明确表示“先别改提示词”），或者需求存在官方技能定义的硬冲突必须先向用户确认时，才不输出 `<updated_prompt>`，直接用简洁中文回复用户。\n"
            "3. 严格遵守官方 `seed-audio-1-5-pe` 全部创作与保真原则：\n"
            "   - **基于左侧当前最新文本迭代**：`current_left_editor_prompt` 是用户在左侧文本框中的最新内容（可能包含用户刚刚的手动修改）；修改时必须在保留用户已有有效设定的基础上按本轮要求调整，不丢失用户手改的台词或排除条件。\n"
            "   - **台词保真与禁编台词**：已有台词 100% 保真文字、说话人、数字与顺序；未给台词时**严禁凭画面编造任何新台词、旁白或唱词**，也不从外貌猜人物固有声线年龄/音高。\n"
            "   - **结合视频关键帧与剧集脚本**：附带视频关键帧时，依据画面中**明确可见**的空间环境、光影氛围与人物动作材质写出细腻克制的环境底声与动作拟音（仅在增强方向或用户要求配乐时设计适量契合配乐）。\n"
            "   - **时间编排红线**：总时长不超过 360 秒。仅已知总时长且用户未授权切分时间轴时，只在开头自然交代总时长（如“总时长 26.08 秒。”），按“开头、随后、伴随画面动作、结尾”顺序组织，**绝不擅自新增 `[0.0s:5.0s]` 等时间戳标签**。\n\n"
            f"{ordered_skill_blocks}"
        )

    recent_history = [
        {"role": str(item.get("role") or "user"), "content": str(item.get("content") or "")[:1500]}
        for item in list(conversation_history)[-8:]
        if str(item.get("content") or "").strip()
    ]

    payload: dict[str, object] = {
        "mode": "initial_video_analysis" if auto_initial else "conversational_refinement",
        "selected_enhancement_direction": preset_desc,
        "has_extracted_video_keyframes": has_visual_frames,
        "current_left_editor_prompt": effective_current or None,
    }
    if duration_seconds and duration_seconds > 0:
        payload["video_total_duration_seconds"] = round(min(float(duration_seconds), 360.0), 2)
    if sample_rate and sample_rate > 0:
        payload["target_sample_rate_hz"] = int(sample_rate)
    if output_format:
        payload["target_output_format"] = output_format
    if initial_wish and initial_wish.strip():
        payload["user_initial_note_from_entry_page"] = initial_wish.strip()
    if episode_script and episode_script.strip():
        payload["episode_storyboard_script"] = episode_script.strip()[:6000]
    if recent_history:
        payload["recent_conversation"] = recent_history
    payload["current_user_instruction"] = (
        user_message.strip()
        if user_message and user_message.strip()
        else (
            "请结合原片画面/剧集脚本、所选增强方向与补充要求，按官方 seed-audio-1-5-pe 规范为当前视频生成第一版具体、可直接使用的声音增强提示词，并填入左侧编辑器。"
            if lang == "zh"
            else "Analyze the attached video frames / episode script and selected enhancement direction to generate the initial concrete SeedAudio-1.5 prompt into the left editor."
        )
    )
    return system_instructions, json.dumps(payload, ensure_ascii=False, indent=2)

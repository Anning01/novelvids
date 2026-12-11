"""重制工坊视频拆解 Prompt 与严格 JSON 契约。

内容同步自 shengshimedia 无限画布复刻流水线；本模块保持无副作用，业务调用、
媒体加载、计费和持久化由 services/remake 负责。
"""

from typing import Any
from prompts.skill_pack import render_skill, task_facts


ASSET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "label": {"type": "string", "enum": ["人物", "动物", "群像"]},
                    "description": {"type": "string"},
                },
                "required": ["name", "label", "description"],
            },
        },
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["name", "description"],
            },
        },
        "objects": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["name", "description"],
            },
        },
    },
    "required": ["characters", "scenes", "objects"],
}

for group in ASSET_SCHEMA['properties'].values():
    group['items']['properties']['visual_fields'] = {'type': 'object', 'additionalProperties': {'type': 'string'}}
    group['items']['required'].append('visual_fields')


DIALOGUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "speaker_asset_id": {"type": "string"},
        "speaker_name": {"type": "string"},
        "delivery": {"type": "string"},
        "text": {"type": "string"},
    },
    "required": ["speaker_asset_id", "speaker_name", "delivery", "text"],
}

PROMPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "asset_refs": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "asset_id": {"type": "string"},
                    "asset_name": {"type": "string"},
                    "asset_type": {
                        "type": "string",
                        "enum": ["character", "scene", "object"],
                    },
                },
                "required": ["asset_id", "asset_name", "asset_type"],
            },
        },
        "style": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "visual_style": {"type": "string"},
                "cinematography": {"type": "string"},
                "color_tone": {"type": "string"},
            },
            "required": ["visual_style", "cinematography", "color_tone"],
        },
        "global_conditions": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "time_weather": {"type": "string"},
                "environment_light": {"type": "string"},
                "spatial_relationships": {"type": "string"},
            },
            "required": ["time_weather", "environment_light", "spatial_relationships"],
        },
        "audio": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "has_bgm": {"type": "boolean"},
                "bgm_description": {"type": "string"},
            },
            "required": ["has_bgm", "bgm_description"],
        },
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "order": {"type": "integer"},
                    "start_seconds": {"type": "number"},
                    "end_seconds": {"type": "number"},
                    "title": {"type": "string"},
                    "camera": {"type": "string"},
                    "description": {"type": "string"},
                    "environment_sound": {"type": "string"},
                    "dialogues": {"type": "array", "items": DIALOGUE_SCHEMA},
                },
                "required": [
                    "order",
                    "start_seconds",
                    "end_seconds",
                    "title",
                    "camera",
                    "description",
                    "environment_sound",
                    "dialogues",
                ],
            },
        },
        "transition": {"type": "string"},
        "effects": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "forbidden": {"type": "string"},
                "allowed": {"type": "string"},
            },
            "required": ["forbidden", "allowed"],
        },
        "confidence": {"type": "number"},
    },
    "required": [
        "asset_refs",
        "style",
        "global_conditions",
        "audio",
        "shots",
        "transition",
        "effects",
        "confidence",
    ],
}


def render_remake_request(prompt, *, context, index, schema, include_segment_metadata, language="zh"):
    return prompt + "\n" + task_facts({"assets": context, "segment": index, "schema": schema})


def render_remake_prompt(kind: str, language: str) -> str:
    output_kind = 'global_key_assets' if kind == 'assets' else 'professional_video_prompt_material'
    return render_skill("remake", language, output_kind=output_kind)


def render_remake_catalog(assets: list[dict], language: str) -> str:
    return task_facts({"assets": assets})


def shot_continuity(previous, index, language):
    """Only carry the immediately preceding confirmed shot, never the prompt history."""
    context = {'sequence': index}
    for field in ('actions', 'dialogue', 'narration'):
        context[field] = [line[-500:] for line in (previous.get(field) or [])[-2:] if isinstance(line, str)]
    for field in ('visual_prose', 'spatial_relationships'):
        value = previous.get(field)
        if isinstance(value, str):
            context[field] = value[-600:]
    context['asset_refs'] = [{k: ref.get(k) for k in ('asset_id', 'asset_name', 'asset_type')}
                             for ref in previous.get('asset_refs', []) if isinstance(ref, dict)]
    return {'previous_shot': context, 'continuity_rule': continuity_instruction(language)}


def continuity_instruction(language):
    return ('上一镜是已确认的历史。只写本段视频里实际发生的动作和听到的对白，承接上一镜结束时的人物、道具状态。'
            '上一镜的开场布局不能代替结束状态。物体移出特写画框不等于已放下；本镜开场已经握住的物体，不要再写一次拿起或递出。以本段画面和原声为准。对白跨切口时，只记本段实际听到的部分；字幕若继续停留，不等于台词又说了一遍。原片确实重放或再次说出时保留。'
            if language == 'zh' else
            'The preceding shot is confirmed history. Describe only what is seen and heard in this clip. Carry forward the ending state. '
            'The prior opening layout is not its ending state. Leaving a close-up does not establish that an object was put down. If it is already held at the new opening, do not invent a second pickup or handoff. For speech across a cut, include only the words audible in this clip. A lingering subtitle is not a second utterance. Preserve actual replays and spoken repetitions.')


def identity_instruction(language):
    return ('这是同项目已登记的资产。只有身份明确、且在本集出现时才沿用标准名。不要复制未出镜资产；'
            '同名但不同身份或无法确定的主体用能区分的名称。明确的换装或形态可写为“主体名#形态名”，优先沿用已登记形态。' if language == 'zh' else
            'These assets belong to this project. Use the canonical name only when the identity is clear and present in this episode. '
            'Omit absent assets. Use distinct names for different or uncertain identities. For an explicit outfit or form, use canonical name#form name, reusing known forms.')


def project_asset_context(catalog, language):
    return {'project_assets': catalog, 'identity_rule': identity_instruction(language)}



def continuity_audit_facts(index, previous, draft, context, language):
    return {
        "segment": index,
        "preceding": shot_continuity(previous, index - 1, language)["previous_shot"],
        "candidate": {key: draft.get(key) for key in ("description", "actions", "spatial_relationships",
                                                       "visual_prose", "dialogue", "narration", "asset_refs")},
        "source_interval": context.get("source_interval"),
    }


def continuity_audit_instruction(language, *, parallel_drafts=False):
    if parallel_drafts:
        return ("对照相邻两镜的初稿摘要和本镜原片。检查本镜是否准确承接所给上一镜末态，是否错误重复或漏掉动作、对白和旁白。"
                "保留原片有意回放和跨切点的真实语音。只返回本镜能否按原样保留及简短依据。" if language == "zh" else
                "Compare the adjacent drafts using this clip and its audio. Check the transition from the supplied "
                "previous ending for missing or repeated actions and speech. Preserve intentional replays and speech "
                "that crosses the cut. Return whether this draft can stand unchanged and a short reason.")
    if language == "zh":
        return ("仅校对当前候选与真实上一镜的衔接。以附带的本镜原片和原声为准。核对已完成动作、人物/道具状态、"
                "对白与旁白是否被错误重演或漏掉；保留原片刻意回放及跨切口的真实语音。只返回是否可以原样保留及简短依据。")
    return ("Review only continuity against the confirmed predecessor and this clip's actual footage and sound. "
            "Check for replayed or missing actions, states, speech and narration. Preserve real replays and speech across cuts. "
            "Return whether the draft can be kept unchanged, with a short reason.")


def speech_boundary_instruction(language):
    if language == "zh":
        return ("只核听这一段原声。相邻两份分镜都写出了同一句话。只返回这句话在当前片段实际听见的字词，"
                "保留说出口的顺序，不补全上下句，不照抄延续显示的字幕。原声明确没有这句时返回空串；"
                "听不清、音轨不可用或无法判断时标记不确定。不要改写画面或续写剧情。")
    return ("Listen only to this clip's audio. Two neighboring drafts contain the same line. Return only the words "
            "of that line actually heard here, in order. Do not complete words from lingering subtitles or context. "
            "Use an empty string if the line is clearly absent. Mark uncertain if inaudible or indeterminate.")


def independent_shot_instruction(language):
    if language == 'zh':
        return ('所附最后一段视频是本镜原片。若有两段，第一段只供判断上一镜已发生的动作、对白和末态。'
                '只写目标片段实际发生和听到的内容，镜内时间从零计。保留真正重演的动作，跨切口的话按目标原声归属。'
                '项目目录仅供辨认。引用写出可确认的名称、类型和本镜内唯一标识；新出场主体也按所见记录。遵循现有输出协议，同一事实只描述一次。')
    return ('The last video is the target shot. If two are attached, the first shows only the preceding action, '
            'speech and ending state. Describe only what the target actually shows and sounds, starting at time zero. '
            'Keep genuine replays and attribute speech across the cut by its audio. Use the project catalog for '
            'recognition. Give each reference its observed name, type and a unique shot-local ID. Follow the output contract without restating facts.')



def parallel_identity_instruction(language):
    if language == "zh":
        return ("各集同时分析。跨集身份若能从原片明确确认，在 visual_fields 的 cross_episode_identity 记录关系及有名对象："
                "人物用 spouse:配偶姓名、parent:孩子姓名、child:父母姓名、sibling:兄弟姐妹姓名。"
                "地点仅用 address:确切地址，道具仅用 serial:原片可见的唯一编号。换装仍沿用同一身份。"
                "通用称呼、外貌、颜色、款式和猜测均不作为凭据，缺乏依据时省略该字段。")
    return ("Episodes are analyzed independently. Only for a source-confirmed identity, put cross_episode_identity "
            "in visual_fields. For people use spouse:<spouse name>, parent:<child name>, child:<parent name>, "
            "or sibling:<sibling name>. Keep it through outfit changes. "
            "For places use address:<exact address>; for objects use serial:<visible unique serial>. "
            "Omit the field if evidence is missing. Generic roles, appearance, color or product style do not identify a subject.")


def short_storyboard_instruction(language):
    if language == 'zh':
        return ('同一条原片只附一次。按给定的半开时间区间和镜号逐一写齐，上一段只用来衔接，保留原片真实的重复。'
                '每段各写一份可直接使用的简明提示词：只写故事调度、出镜时机、站位动作、表情眼神、机位运镜、对白与声音；'
                '角色、场景、道具的外观完全由设定控制，正文中一律用 @资产名 指代，严禁描写人物衣着颜色款式、帽子头巾发型、外貌特征或写死场景/道具固有配色材质。'
                '每个描述字段用一句话写清可见事实，台词按 `<起秒>s-<止秒>s: @角色名（语气）：台词原文` 照录；动作、运镜和切换按段内时间描述。'
                '相同摄影风格写入 looks 一次，各镜按从 1 开始的序号引用，不同场景可用不同 look。'
                '只输出协议字段，不复述整版提示词，不展开额外的内部镜头表。')
    return ('The attached video is the entire source. Cover every supplied numbered half-open interval exactly once. '
            'Use adjacent footage for continuity, preserving genuine repeats. Write concise, usable material for '
            'each shot focusing strictly on story blocking, entry timing, actions, expressions, camera work, dialogue and sound; '
            'asset appearance belongs strictly to asset definitions—refer to registered subjects by @AssetName only and never describe character clothing, hats/headwear, hair, facial features or hardcoded setting/prop colors/materials. '
            'Use a short sentence per descriptive field, transcribe actual speech formatted as `<start>s-<end>s: @Speaker (tone): verbatim line`, and place actions, camera moves and cuts in shot-local time. Put shared '
            'photographic settings once in looks, referenced by a 1-based index. Return only the contract fields.')



def cast_appearance_instruction(language):
    if language == "zh":
        return ("为每个人物、群像或动物在 appearances 中标出其实际出镜或发声的原片起止秒数。"
                "离场后再出现要分段列出；仅被提及、相似服装或同类身份都不能算作出场。")
    return ("For each character, group or animal, list its actual visible or speaking intervals in appearances "
            "using seconds from the start of the source. Split separate appearances. A mention, similar clothing "
            "or a similar role is not an appearance.")



def cast_reference_instruction(language):
    if language == "zh":
        return ("每个分镜的 asset_refs 都要列出实际出镜或发声的角色，即使项目目录暂为空。"
                "使用本镜内唯一的标识和可辨认的角色称呼，并在正文中沿用该称呼。仅被谈及的角色不计入。")
    return ("In each shot's asset_refs list every character actually seen or heard, even when the project catalog "
            "is empty. Use a shot-local ID and an identifiable character name consistently in the shot text. "
            "Omit characters who are only mentioned.")



def visual_asset_instruction(language, *, inventory):
    if inventory:
        return ("每个场景和道具都按原片秒数填写 appearances。记录真正入画的起止时间，切走后再次出现要分段。"
                "同一分镜可以切换布景；只在对白提及、只出现在图案中或仅可推断为附近的实物不算出镜。"
                if language == 'zh' else
                "For settings and props give actual on-screen source-time intervals in appearances. Split separate "
                "appearances, including setting changes within a shot. Mentions, depictions of a prop and objects "
                "merely inferred to be nearby do not establish that the physical object is on screen.")
    return ("每镜 asset_refs 也列出实际入画的场景和道具，使用 scene 或 object 类型。镜内转场、产品特写与片尾卡分开辨认。"
            if language == 'zh' else
            "Include each actually visible setting and prop in each shot's asset_refs with type scene or object. "
            "Identify changes of setting inside the shot, product close-ups and end cards.")


def source_handoff_instruction(language):
    if language == "zh":
        return ("每个给定区间是一条完整生成分镜，internal_cuts 是镜内切换，output_seconds 是成品整数秒数。"
                "动作、旁白和对白每行以原片绝对起止秒数开头，仅写该区间实际发生的部分；其余文字不写时间码。"
                "visual_prose 只写开场静态画面；transition 只写最后实际可见的状态、持物者及动作是否完成，不预演下一镜。"
                "换机位或场景时按本镜取景。先确定上一镜的结束状态再写本镜；有 confirmed_handoff 时以其中已完成动作为历史，不能再从头演。抛出已完成则下一镜从飞行或接住开始；若抛掷跨切点，只写剩余阶段。"
                "原片确有第二次抛掷才写第二次。内部切镜可为小数秒，总时长按 output_seconds。")
    return ("Each supplied interval is one generation shot. internal_cuts are edits within it; output_seconds "
            "is the whole-second target. Prefix each action, dialogue and narration line with its absolute source "
            "start and end seconds. Describe only its part in this interval. Use no timecodes elsewhere. "
            "visual_prose is the static opening frame. transition is the actual closing state, including possession "
            "and completed actions; do not preview the next shot. In a batch establish each ending before writing the next opening. Treat confirmed_handoff as history when supplied. A completed throw is history: continue with the "
            "object in flight or caught, without throwing it again. Keep genuine repetitions and only the remaining "
            "phase of a movement crossing a cut. Internal cuts can have fractional durations.")


def motion_memory_instruction(language, *, batch):
    if language == "zh":
        media = ("所附整片与全部区间共用一条原片时间轴。按镜号写齐，摄影风格可共用 looks。"
                 if batch else "最后一段是目标原片，前一段只供衔接。以 source_interval 起点换算原片绝对时间。")
        return (media + "每个 actions 条目是一次观察。start/end 是这个画面的原片绝对秒数，onset 是动作第一次实际起手的原片秒数。"
                "逐个核对相邻画面（含镜内换机位）：同一主体、动作、物体沿用同一 key；换机位、字幕变化和短暂遮挡均沿用原 onset。"
                "movement 写首次执行；continuation 只写新机位下已经保持的姿态、仍在进行的部分和新可见细节，包括字幕变化。"
                "同一动作只在原片看见收回、复位、第二次起手或明确回放时才换 onset，在 restart 写该证据的原片秒数 at 和可见事实 seen，否则填 null。"
                "独立动作拆成不同条目，即便它们同时发生。人物或物体不要互换。先观察前一画面末态，confirmed_handoff 仅作历史。"
                "visual_prose 写本镜第一帧，last_visible_state 只写本镜最后可见的物理状态，不预告下一画面。"
                "对白、旁白以原片绝对起止秒开头；sound_design.ambience 写底噪或音乐，cues 填原片绝对起止秒及音效，文字中不嵌入时间码。"
                "internal_cuts 是参考切点，保留其他实际换机位。output_seconds 是成品整数时长。"
                "照录原声，使用资产名称与本镜唯一的引用标识，小镜头如需 segments，沿用同一动作时间轴。")
    media = ("Use the attached full source and all numbered intervals on one absolute clock. Share looks across shots. "
             if batch else "The last clip is the target; preceding footage is continuity evidence. Add the source_interval origin to clip times. ")
    return (media + "For each observed action view, start/end are absolute source seconds and onset is the original physical start. "
            "Check every consecutive view including edits within a shot. Reuse the same actor/action/object key and onset when "
            "the camera angle or caption changes or the object briefly leaves view. movement describes initial execution; "
            "continuation describes only the remaining motion or held pose, new framing and newly visible detail, including captions. "
            "Only assign a new onset to the same motion when an observable reset, second start or intentional replay occurs; provide its absolute second (at) and visible evidence (seen) in restart, otherwise use null. "
            "Split independent actions even when simultaneous. Use the preceding end state and any confirmed_handoff as history. "
            "visual_prose is the first frame; last_visible_state is only the last visible physical state without previewing the next image. "
            "Prefix actual narration and dialogue with absolute source times. Use sound_design.ambience for background audio and cues for timed sounds with absolute start/end fields. No embedded timecodes in prose. "
            "internal_cuts are guide edits, preserve other actual changes of angle. output_seconds is the whole-second target. "
            "Transcribe actual speech, use shot-local unique asset references and use the same action timeline for optional segments.")


def timeline_instruction(language, *, batch):
    if language == 'zh':
        source = ('整片只附一次。按给定区间和镜号依次写：写本镜时参考刚写完的上一镜内容，已经演完的动作从其结果接起。' if batch else
                  '最后一段是本镜原片；前一段及 confirmed_handoff 仅供你辨认本镜开场状态。')
        return (source + '每条提示词都要能单独使用。角色、场景和道具的外观完全由资产设定控制（支持用户替换任意角色/场景/道具形象），分镜所有字段一律只用 @资产名 指代已登记主体，只写故事调度、何时入画、相对站位、肢体动作、表情眼神、机位运镜、台词与声音，严禁描写人物穿什么衣服、戴什么帽子头巾、发型袖口、肤色皱纹，也严禁在调色、环境或动作中写死原片服饰与建筑/道具的固有颜色材质；前情仅供分析，正文不复述上一镜，也不假设有尾帧参考图。'
                '在 actions 中按发生顺序写最终画面，每条只填原片绝对秒数 start、end 和要保存的 text。'
                '先看切点两边：谁持有什么、手停在哪里、物体还在移动还是已经停下。换角度、换景别或出现字幕时，'
                '承接已经完成的部分，只写新的视角、剩余动作和新变化。比如手已经递到对方面前，反打时写手仍举着和对方的反应。'
                '原片确有第二次起手就照实写。visual_prose 只写本镜 0s 首格单一静态画面（严禁写“随后切/再切”），last_visible_state 只写末帧。'
                '声音底色写在 sound_design.ambience，物理动作音效和原片绝对起止秒写在 cues（cues 不重复写“某某同期对白”）。旁白和对白每条必须以原片绝对起止秒开头，写成 `<起秒>s-<止秒>s: @角色名（语气）：台词原文`。'
                'asset_refs、dialogue、narration、last_visible_state 都是分镜字段，与 sound_design 同级。')
    source = ('Use the full source once. Write each numbered interval in order, using the immediately preceding generated shot as context. Start from the result of any completed action. '
              if batch else 'The last clip is the target. Use the preceding clip and any confirmed_handoff for its opening state. ')
    return (source + 'Each prompt must stand alone. Appearance of characters, settings and props is controlled exclusively by asset definitions (so users can freely swap any asset); refer to registered subjects strictly by @AssetName across every field, describing only story blocking, entry timing, relative positions, actions, expressions, camera work, dialogue and sound while NEVER describing character clothing, hats/headwear, hair, sleeves, skin/wrinkles or hardcoding setting/prop colors and materials. Prior context is for analysis; never recap the preceding shot or assume a tail-frame reference image. '
            'Write each final action in order as absolute source seconds start, end and the text to save. '
            'At each edit observe possession, hand position and motion on both sides. After a reverse angle, framing change or '
            'caption, describe the held state, remaining motion and new details. If a hand is already extended, show the '
            'held hand and the recipient’s reaction. Preserve actual second starts. visual_prose is strictly the 0s single static opening frame (never preview later cuts); '
            'last_visible_state is the final frame. Put background audio in sound_design.ambience and physical action/ambient SFX in cues '
            'using absolute source seconds (never duplicate speech summaries in cues). Format every dialogue and narration entry with absolute source seconds as `<start>s-<end>s: @Speaker (tone): verbatim line`. asset_refs, dialogue, narration and last_visible_state '
            'belong to the shot alongside sound_design.')

def registered_catalog_instruction(language):
    return ("assets 是本集已经提取的资产。对本镜实际出现的已登记主体，使用目录中的 id、name 和 type。"
            "目标视频第 0 秒对应 source_interval.start_seconds，动作和声音的原片时间按此起点换算。"
            if language == "zh" else
            "The assets catalog contains the registered subjects for this episode. Use the supplied id, name and type "
            "for each registered subject present in the target clip. Clip time zero corresponds to source_interval.start_seconds; "
            "use that offset for absolute action and sound times.")


def frame_sheet_assets_instruction(language: str, *, has_asr: bool) -> str:
    if language == "zh":
        audio_rule = (
            "context.audio_transcript 是全集语音识别台词，仅供辅助核对角色称呼与身份，不把仅在台词提及而未出镜的对象列为资产。"
            if has_asr
            else "本次未附音轨转录，仅依据拼图可见画面与可读字幕确认资产身份，不编造未出镜对象。"
        )
        return (
            "所附图片是按时间顺序去重的全集代表帧网格拼图，每格左上角标有格号与原片秒数，context.overview_timeline 列出了各格出镜时间区间。"
            "请按「短剧制作」的高精度资产标准提取全集实际出镜的人物/群像/动物（characters）、场景（scenes）与关键道具（objects），结合 overview_timeline 填写 appearances 起止秒数。"
            "字段分工与统一画风：description 只写 1~2 句简短剧情定位说明（供界面简介栏展示）；design 与 visual_fields 则是直接送入生图模型的正向视觉提示词（若 project.image_style 非空则完整融入其渲染画风词，若为空则从原片画面归纳全片统一的精细渲染画风——如高品质写实3D国风CG建模、真人实拍电影摄影或2D动画的骨相比例、皮肤毛发着色、布料金属PBR材质与光影精度，并一致写入每份 design 中；只正向描述我们想要生成的画面，不要复述“不自动生成三视图/仅保留剧本文字”等规则口号）。"
            "三类资产必须视觉正交拆离并严格填齐 response_schema 必填项："
            "1) 人物/动物/群像（characters）：单人/动物必须完整填齐 asset_contract 的 14 项必填 visual_fields（时代基底、国家/朝代、人种、类型基底、脸型、发型、耳饰、身材、头身比、上身着装、下身着装、鞋子、性别、年龄；群像填齐 15 项），design 详写年龄骨相、眉眼鼻唇、肤色肌理、发型发丝、体态比例与服装材质剪裁磨损；角色一律自然站立、双手空手自然放松下垂，严禁包含任何手持或携带的武器、工具、食物、包袋等独立道具（所有手持道具必须拆分到 objects 单独建卡）；"
            "【多套造型自动拆变装 variants】：name 只填纯角色名（严禁带 `#` 或附加“某某化身”备注）；若角色全片仅 1 套服装，variants 必须填 `[]`；若同一角色在片中出现 N 套不同服装造型（例如 4 种装束形态），主条目的 design 与 visual_fields 只写第 1 套主形象服装，其余 N-1 套服装必须逐一拆入该角色的 variants 数组（共形成 1 个主形象 + N-1 个变装版本，严禁把多套服装写进同一段 design！每个 variant 保持与主形象完全一致的脸型五官、骨相肤色、身高体型与年龄，完整填写该套变装的 design、14 项 visual_fields、change_reason 与对应的 appearances）；"
            "2) 场景（scenes）：对齐短剧制作空场景标准，在 design 中写成连贯丰满的环境空间段落（无 visual_fields 标签）：融合项目渲染画风，交代时代地域建筑风格、室内/室外空间尺度与主轴纵深，按近景、中景、远景分层写清地形、建筑结构与固定陈设的前后左右具体方位、距离比例、数量与连接关系（确保空间拓扑可重建），写清材质配色、表面肌理、稳定光源方向色温与氛围；全程只写无人、无动物、无独立道具、无爆炸烟雾的静态空场景；"
            "3) 道具（objects）：只正向描述单件道具在浅灰白无缝背景下的静物外观，在 design 与 8 项必填 visual_fields 中写清品类数量、立体轮廓与尺寸比例、材质配色、部件结构连接、表面质感磨损及本体固有识别特征；严禁出现任何人物、手部、握持/瞄准/投递动作、火光硝烟或剧情环境。"
            + audio_rule
        )
    audio_rule = (
        "context.audio_transcript provides time-aligned ASR dialogue only to help confirm character names and identities; never list subjects only mentioned in speech."
        if has_asr
        else "No audio transcript is attached; identify subjects strictly from visible tiles and readable captions without inventing unseen assets."
    )
    return (
        "The attached images are deduplicated whole-episode representative frame contact sheets in chronological order. "
        "Each tile's top-left badge shows its tile number and source second, paired with context.overview_timeline intervals. "
        "Extract every actually visible character/group/animal (characters), setting (scenes) and key prop (objects) to short-drama production standards, populating appearances with source-time intervals. "
        "Field separation & unified style: description holds only a 1-2 sentence plot/role summary for UI display; design and visual_fields are positive image-generation prompts (incorporate project.image_style in full if set, or infer one unified fine-grained rendering style—3D CG modeling, live-action cinematography, or 2D animation with skin/fabric/PBR material and lighting fidelity—across every design; write positive visual requirements only without repeating meta- disclaimers about multi-view collages or screenplay rules). "
        "CRITICAL ORTHOGONAL SEPARATION & STRICT FIELDS: "
        "1) Characters/animals/groups (characters): fill all 14 required person visual_fields from asset_contract (or all 15 for group), detailing facial structure, eyes/nose/lips, skin, hair, build, proportions and outfit fabric/cut/wear in design; pose in a neutral standing posture with both hands empty and naturally relaxed, NEVER including handheld weapons, tools, food, bags or standalone props (extract every handheld object into objects); "
        "[Multi-outfit variants]: name must be a plain character name without '#' or plot incarnation suffixes; if the character wears only 1 outfit, set variants to []; if the same character visibly wears N distinct outfits across the episode (e.g. 4 outfits), put ONLY the 1st primary outfit in the main entry and split the remaining N-1 outfits into variants (forming N distinct outfit versions—never combine multiple outfits in one design! Each variant preserves identical face, bone structure, skin, build and age while updating hairstyle/headwear, clothing, 14 visual_fields, change_reason and appearances); "
        "2) Settings (scenes): write rich continuous spatial-topology prose in design (no visual_fields tags): include rendering style, era/architectural style, scale and main axis, foreground/midground/background layout with explicit left/right/front/back positions, proportions and counts of fixed furnishings, materials/colors/textures, and stable light direction/atmosphere for an unoccupied empty environment plate without people, animals, standalone props or explosion/smoke VFX; "
        "3) Props (objects): write positive standalone single-object studio descriptions in design and all 8 required visual_fields (identity/count, shape/dimensions, materials/colors, structure/connections, surface condition, identifying features/text, viewing angle, neutral studio composition), strictly excluding people, hands, holding/aiming/using actions, muzzle flash/smoke or story environments. "
        + audio_rule
    )


def frame_sheet_storyboard_instruction(
    language: str,
    *,
    has_asr: bool,
    has_previous_tail: bool,
) -> str:
    if language == "zh":
        media_order = (
            "所附第 1 张单帧图是上一分镜结束画面（仅供核对开场衔接，正文中严禁复述上一镜或假设存在参考尾帧）；其后每张网格拼图按顺序一一对应 intervals 中的一个分镜区间。"
            if has_previous_tail
            else "所附每张网格拼图按顺序一一对应 intervals 中的一个分镜区间。"
        )
        audio_rule = (
            "每个区间的 heard_utterances 来自原声毫秒级语音识别：请结合拼图口型、角色站位与画面烧录字幕校对同音专名，并将每句对白/旁白按 `<原片起秒>s-<原片止秒>s: @角色名（语气/语速）：台词原文` 写入 dialogue 或 narration（严禁漏写起止秒数！）；"
            "标有 crosses_from_previous 的句子只写落在本区间内的剩余字词与对应秒数，绝不重复上一镜已说完的台词。"
            if has_asr
            else "本次无原声语音识别：对白与旁白仅在拼图画面存在清晰可读对白字幕时按 `<原片起秒>s-<原片止秒>s: @角色名（语气）：台词原文` 照录，无可读对白字幕时留空数组，绝不凭画面口型编造台词。"
        )
        return (
            media_order
            + "拼图每格左上角标有 `#格号 原片秒数 (+段内秒数)`，带 `CUT` 与左侧亮色竖条的格子表示该处发生镜内机位切换。"
            "按 intervals 的 sequence 逐一输出完整分镜，摄影与画风相同者写入 looks 一次并按 1 起始序号引用："
            "【核心分工铁律：设定管外观长相，分镜只管故事、调度、表演、镜头与声音】："
            "context.assets 中的外观信息仅供你在看原片拼图时辨认“画面里是谁、哪套变装形态、哪个场景、哪件道具”；一旦辨认出主体，分镜所有输出字段必须彻底剥离原片主体的固有外观（以便用户在设定中随时替换为全新人物、场景或道具）："
            "• 在 visual_prose、actions、last_visible_state、description、sound_design 中，一律直接用 `@角色名`（或 `@角色名#形态名`）、`@道具名`、`@场景名` 指代，只写主体何时入画/出画、肢体与手部动作、与道具的交互或剧情状态变化（如剪断、拿起）、面部情绪神态与眼神视线，严禁描写任何角色的衣服颜色款式、帽子/头巾/发饰、发型、袖口材质、肤色皱纹/老年斑，也严禁给 `@道具名` 加原片固有颜色材质前缀；"
            "• 在 looks（visual_style、grade_and_palette 等）中，只写摄影机成像质感、景深焦段、光比反差与画面整体冷暖影调倾向，严禁列举任何角色的服装/头饰颜色或原片特定衣料材质；"
            "• 在 environment 与 spatial_relationships 中，用 `@场景名` 结合方位词交代光线明暗分区及各 `@角色名`、`@道具名` 的前后左右站位与朝向，不写死原片建筑的墙皮、瓦片、围栏等固定外观材质颜色；"
            "1) 每条分镜必须能独立成片，visual_prose 只允许写本区间第 0s 首格这一个静态画面的构图景别、在场 `@资产名` 的初始姿态站位与光线焦点（严禁出现“随后切、再切、接着”等后续切镜过程！），last_visible_state 只写末格的最终动作定格状态与表情视线；"
            "2) actions 按时间顺序连续不重叠地写清各 `@角色名` 的可见动作变化、表情反应与镜内切镜衔接，start/end 填原片绝对秒数（对齐对白时段时写明说话人的表情姿态及同框其他角色自然闭口聆听/反应，不用间接转述替代台词），参考 visual_hints 的实测运镜与切点线索（与画面冲突时以画面为准，严禁脑补未发生的转身或大幅位移，也不要把 1 秒拆成零碎高频动作）；"
            "3) "
            + audio_rule
            + "结合 audio_cues 的音量与突发声响秒数及画面动作填写 sound_design.ambience 与带原片绝对秒数的物理动作音效 cues（cues 只写剪断声、脚步声、碰撞声等物理音效，严禁在 cues 中重复写“某某同期对白”）；"
            "4) 优先使用 assets 已登记的 id、name、type 填写 asset_refs；若补充未登记的新可见场景或道具，其 visual_description 只写无人空环境或独立器物静态外观（严禁包含人物、手部、握持动作或瞬时火光烟雾）；所有分镜字段与 sound_design 同级。"
        )
    media_order = (
        "The first attached single-frame image is the preceding shot's closing frame (for continuity inspection only; never recap it or assume a reference tail frame in prose); each subsequent contact sheet corresponds 1-to-1 in order to an interval in intervals. "
        if has_previous_tail
        else "Each attached contact sheet corresponds 1-to-1 in order to an interval in intervals. "
    )
    audio_rule = (
        "Each interval's heard_utterances come from millisecond-aligned speech recognition: cross-check names/homophones against visible burned-in captions on the tiles and write every dialogue/narration entry strictly prefixed with absolute source timestamps as `<start>s-<end>s: @CharacterName (tone/pace): verbatim line` (never omit start/end seconds!); "
        "when crosses_from_previous is true, keep only the remaining words spoken inside this interval with their timestamps without repeating completed lines. "
        if has_asr
        else "No ASR transcript is available: record dialogue or narration strictly from clearly legible burned-in dialogue captions formatted as `<start>s-<end>s: @CharacterName (tone): verbatim line`, leaving empty arrays when none are legible without guessing from lip movement. "
    )
    return (
        media_order
        + "Each tile badge shows `#tile source_seconds (+offset_seconds)`, and `CUT` with a left accent bar marks an internal camera cut. "
        "Cover every requested sequence in intervals once, placing shared photographic settings in looks (1-based index): "
        "[STRICT APPEARANCE DECOUPLING — Asset Definitions Own Appearance; Storyboards Own Story, Blocking, Camera & Sound]: "
        "Appearance details in context.assets exist ONLY to recognize who/where/what appears on the tiles; because users freely replace characters, settings and props in asset settings, strip static source appearance out of every storyboard field: "
        "• In visual_prose, actions, last_visible_state, description and sound_design, refer to registered subjects strictly by `@CharacterName` (or `@CharacterName#FormName`), `@PropName` and `@SceneName`, describing ONLY entry/exit timing, posture, limb/hand actions, prop interactions/story state changes, facial expressions and gaze—NEVER describe character clothing colors/styles, hats/headscarves/headwear, hairstyles, sleeve fabrics, skin tone/wrinkles/age spots, or add static color/material prefixes to `@PropName`; "
        "• In looks (visual_style, grade_and_palette, etc.), describe only camera/film look, focal depth, lighting contrast and global highlight/midtone/shadow color temperature—NEVER list character outfit/headwear colors or garment fabrics; "
        "• In environment and spatial_relationships, use `@SceneName` with directional blocking, light/shadow zones and relative positions/orientations of `@CharacterName` and `@PropName` without hardcoding source wall/roof/fence materials or colors; "
        "1) Each shot must stand alone: visual_prose describes ONLY the single static 0s opening frame's framing, initial blocking/pose of `@AssetName` and focus/lighting (NEVER write 'then cut to / next cut to' inside visual_prose!), and last_visible_state describes only the closing tile's final pose, expression and gaze; "
        "2) Write contiguous non-overlapping actions with absolute source start/end seconds, noting the speaker's expression/pose while other on-screen characters listen naturally with mouths closed during dialogue beats (do not replace spoken lines with indirect summaries), and using visual_hints as measured camera/motion cues (frames win on conflict; never invent unseen limb actions); "
        "3) "
        + audio_rule
        + "Use audio_cues (sound presence, dB and transient timestamps) together with visible physical events to populate sound_design.ambience and physical action SFX cues in absolute source seconds (never duplicate speech summaries inside cues); "
        "4) Prefer registered assets catalog id, name and type in asset_refs; when adding a newly visible setting or prop, its visual_description must describe only the unoccupied environment or standalone static object appearance (never people, hands, holding actions or transient muzzle flash/smoke); keep asset_refs, dialogue, narration and last_visible_state as sibling shot fields alongside sound_design."
    )

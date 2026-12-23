"""Platform-owned wire schemas. Creative skills never supply these contracts."""

from copy import deepcopy


def _object(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties),
            'additionalProperties': False}


_STRING = {'type': 'string'}
_STRINGS = {'type': 'array', 'items': _STRING}


def _array(item):
    return {'type': 'array', 'items': item}


def _nullable(item):
    return {'anyOf': [item, {'type': 'null'}]}


def asset_contract(specifications):
    def design(kind):
        fields = {key: _STRING for key in specifications[kind]['fields']}
        return {'design': _STRING, 'visual_fields': _object(fields) if fields else {'type': 'null'}}

    def asset(kind, labels=None, label_description=None):
        base = {'name': {'type': 'string', 'pattern': r'^[\s\S]{1,100}$'},
            'aliases': _STRINGS, 'description': _STRING, **design(kind),
            **({'label': {'type': 'string', 'enum': labels,
                'description': label_description or '必填，按实体填写人物、动物或群像，不能省略。'}} if labels else {})}
        variant = _nullable(_object({
            'existing_variant_id': {'type': ['integer', 'null']},
            'name': base['name'], 'description': _STRING, 'change_reason': _STRING, **design(kind),
        }))
        # Strict providers require every declared property in each object branch.
        return [_object(base), _object({'variant': variant, **base})]

    return _object({
        'persons': {**_array({'anyOf': [
            *asset('person', ['人物', '动物'], '必填，按个体角色填写人物或动物，不能省略。'),
            *asset('group', ['群像'], '必填，仅用于多人或多生物组成的角色群像，严禁用于地点或环境场景。'),
        ]}), 'description': '仅限本集出场的人物、动物与多人/多生物角色群像；室内外地点、建筑与环境场景必须放入 scenes，禁止放入 persons。'},
        'scenes': {**_array({'anyOf': asset('scene')}),
                   'description': '本集出场的室内外地点、建筑与环境场景（空场景底图，visual_fields 固定填 null）。'},
        'items': {**_array({'anyOf': asset('item')}),
                  'description': '本集参与剧情的独立道具与物品。'},
    })


def _blocking_schema(blocking_maps: bool):
    if not blocking_maps:
        return {'type': 'null'}
    point_fields = {'x': {'type': 'integer', 'minimum': 0, 'maximum': 100},
                    'y': {'type': 'integer', 'minimum': 0, 'maximum': 100}}
    point = _object(point_fields)
    layout = _object({'id': _STRING, 'name': _STRING, 'orientation': _STRING,
        'features': _array(_object({'name': _STRING,
            'kind': {'type': 'string', 'enum': ['wall', 'opening', 'path', 'footprint', 'ground', 'solid', 'dimension']}, 'points': _array(point)}))})
    return _object({'orientation': _STRING, 'layout': _nullable(layout),
        'axis': _nullable(_object({'first': _STRING, 'second': _STRING})),
        'assets': _array(_object({**point_fields, 'name': _STRING, 'asset_name': {'type': ['string', 'null']},
            'end': _nullable(point), 'facing': _STRING,
            'kind': {'type': 'string', 'enum': ['person', 'animal', 'prop', 'anchor', 'light']},
            'heading': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 359}, 'route': _array(point),
            'move_camera': {'type': ['integer', 'null'], 'minimum': 1}})),
        'cameras': _array(_object({**point_fields, 'target': _STRING,
            'frame': _nullable(_object({'left': point, 'right': point})), 'framing': _STRING, 'beat': _STRING,
            'subjects': _STRINGS, 'screen_order': _STRINGS, 'phase': {'type': 'string', 'enum': ['start', 'move', 'end']},
            'cross_axis': {'type': 'boolean'}}))})


def storyboard_contract(duration_range, blocking_maps, *, include_model_prompt=False):
    duration = {'type': 'number', 'minimum': duration_range[0], 'maximum': duration_range[1]}
    time = {'type': 'number', 'minimum': 0, 'maximum': duration_range[1]}
    action = _object({'start': time, 'end': time, 'text': _STRING})
    speech = _object({'start': time, 'end': time, 'speaker': _STRING, 'delivery': _STRING, 'text': _STRING})
    blocking = _blocking_schema(blocking_maps)
    text_fields = ('description', 'shot_size_and_camera', 'visual_style', 'time_setting', 'environment',
        'spatial_relationships', 'visual_prose', 'format_and_look', 'lenses_and_filtration',
        'lighting_and_atmosphere', 'grade_and_palette', 'camera_movement', 'sound_design')
    segment = _object({'duration': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': duration_range[1]},
        'description': _STRING, 'shot_size_and_camera': _STRING, 'visual_prose': _STRING,
        'actions': _STRINGS, 'camera_movement': _STRING})
    shot = _object({'duration': duration, **{key: _STRING for key in text_fields},
        'transition': {**_STRING, 'description': '本段收尾画面或声音、具体剪辑点与下一段的承接；末段写收束。'},
        'effect_restrictions': _STRINGS, 'allowed_effects': _STRINGS,
        'visible_asset_names': {**_STRINGS, 'description': '本镜引用的全部角色、场景和道具，包含发声角色；名单不强制角色出现在画面中。'},
        'actions': _array(action), 'dialogue': _array(speech), 'narration': _array(speech),
        'source_scene_number': {'type': ['string', 'null']},
        'duration_split_part': {'type': ['integer', 'null'], 'minimum': 2},
        'segments': {**_array(segment), 'description': '同一次生成内的机位序列。观看重点改变并切机位时，依次写全各机位与切点动机，秒数合计为本段时长；连续单机位留空。'},
        **({'model_prompt': {
            'type': 'string',
            'minLength': 1,
            'description': '按所附目标视频模型专项优化 Skill 完整规范直出的本镜最终视频提示词正文；必须保留本镜全部 @{资产名} / @{资产名#形态名} 身份引用标记。',
        }} if include_model_prompt else {}),
        'blocking_map': blocking,
    })
    return _object({'shots': {'type': 'array', 'items': shot, 'minItems': 1, 'maxItems': 200}})


def storyboard_director_1_5_contract(duration_range, blocking_maps, *, include_model_prompt=False):
    duration = {'type': 'number', 'minimum': duration_range[0], 'maximum': duration_range[1]}
    cut = _object({
        'cut_number': {
            'type': 'integer',
            'minimum': 1,
            'description': '镜号。同一导演场号（source_scene_number）跨多条分镜拆段时连续递增编号；进入新场号时从 1 重新编号。',
        },
        'time_of_day': {'type': 'string', 'description': '场次时间，如 白天、清晨、黄昏、夜晚（英文：Day、Dawn、Dusk、Night）。'},
        'location': {'type': 'string', 'description': '本镜头所在场景标准名（优先使用已登记场景资产名）。'},
        'duration': {
            'type': 'number',
            'minimum': 0.5,
            'maximum': min(duration_range[1], 10),
            'description': '子镜头时长（秒，0.5s 精度，常规 1.5–6s）。本分镜全部子镜头时长之和须匹配本分镜总时长。',
        },
        'shot_size': {'type': 'string', 'description': '景别：远景、全景、中全景、中景、中近景、近景、特写、极特写。'},
        'camera_angle': {'type': 'string', 'description': '机位：平视、仰视、俯视、侧视、过肩镜头、主观视角。'},
        'camera_movement': {'type': 'string', 'description': '运镜：固定、推进、后退、平摇、上下摇、跟随、上升、下降、环绕。'},
        'opening_state': {
            'type': 'string',
            'description': '开镜第 0 帧的静态画面主体、位置与姿态（不含外层圆括号），如“靠窗长桌边，男人指尖停在牛皮档案袋上”“走廊尽头，穿风衣的女人背对镜头站定”。',
        },
        'visual_action': {
            'type': 'string',
            'description': '开镜后连续可见的物理动作、微表情、嘴唇开合、视线转移或景深移焦；严禁写不可拍摄的抽象心理总结词。',
        },
        'note': {
            'type': 'string',
            'description': '导演备注：常规镜头填“无”；特殊镜头填“内心独白（OS）”“闪回画面，做旧处理”“高空俯冲落定，省略中途细节”等。',
        },
        'dialogue_speaker': {
            'type': ['string', 'null'],
            'description': '已登记的发声角色标准名，或“旁白”（Narrator）；无对白（none）或未建卡画外声源发声时填 null。',
        },
        'offscreen_source': {
            'type': ['string', 'null'],
            'description': '仅当 dialogue_mode="offscreen" 且发声者不在已登记角色名单中（如电话语音、广播、路人画外声）时填写声源名；onscreen、os、narration 或已登记角色发声时必须填 null。',
        },
        'dialogue_mode': {
            'type': 'string',
            'enum': ['none', 'onscreen', 'offscreen', 'os', 'narration'],
            'description': 'none=无对白；onscreen=画内对白（须绑定已登记角色）；offscreen=画外对白；os=角色内心独白（须绑定已登记角色且画面闭口）；narration=旁白。',
        },
        'dialogue_tone': {
            'type': 'string',
            'description': '台词演绎语气状态（不含方括号），如“平静试探”“压低声音、急促”“自嘲苦笑”；无对白填“”。',
        },
        'dialogue_text': {
            'type': 'string',
            'description': '角色说出的剧本台词、内心独白或旁白原句（不含说话人名和外层引号）；无对白填“”。',
        },
        'sound_effects': {
            'type': 'string',
            'description': '同步动作音或环境声，如“档案袋滑过桌面声”“电梯抵达提示音”“急促的脚步声”；无特定音效填“无”。',
        },
    })
    shot = _object({
        'duration': duration,
        'title': {'type': 'string', 'description': '本分镜简短戏剧标题（4–12 字），如“走廊试探”“雨夜追截”“殿前受审”。'},
        'source_scene_number': {'type': ['string', 'null'], 'description': '剧本场号，如 "1-1"、"1-2"；若输入为无场号纯小说原文，按地点或时间切换顺次赋予 "1-1"、"1-2"…。'},
        'duration_split_part': {'type': ['integer', 'null'], 'minimum': 2},
        'style_label': {'type': 'string', 'description': '画风名称，优先与项目画风一致，如“写实都市”“电影感”“3D动画”“2D日漫”。'},
        'visual_aesthetic': {
            'type': 'string',
            'description': (
                '[画面美学风格] 的随场光影与材质后半句（英文，仅写本场次的主光质与方向、色调反差及环境表面材质/颗粒合成质感；'
                '无需重复顶层 visual_style_anchor 前缀，同一 source_scene_number 跨拆段保持一致；'
                '严禁写入 horror/drama/comedy/school 等题材类型词、人物动作姿态或 16:9/9:16 画幅参数）。'
            ),
        },
        'environment_lighting': {
            'type': 'string',
            'description': '[环境光影]：主光源方向与色温、辅光与光比强弱、人物受光面与环境阴影分布。',
        },
        'character_blocking': {
            'type': 'string',
            'description': '[人物站位]：本分镜开场时所有在场人物的精确空间位置、姿态、朝向、相对距离及道具归属；拆段续接时严格承接上一段末镜终态。',
        },
        'content_summary': {
            'type': 'string',
            'description': '[内容概述]：1–2 句话完整概括本分镜的戏剧动作因果、道具流转与人物反应转折。',
        },
        'emotional_tone': {
            'type': 'string',
            'description': '[情绪氛围]：3–4 个按本分镜戏剧递进排列的情绪氛围词（中文以顿号分隔）。',
        },
        'continuity_requirements': {
            'type': 'string',
            'description': '[要求]：一句话简明轴线与洁净度要求，标准填“保持轴线和视线方向一致，画面干净。”（不重复堆砌人物站位或禁字幕长句）。',
        },
        'visible_asset_names': {
            **_STRINGS,
            'description': '本分镜实际出镜、发声或可见交互的已登记角色、当前场景与可见道具标准名（已收起或未出场的道具严禁列入）。',
        },
        'cuts': {
            'type': 'array',
            'items': cut,
            'minItems': 1,
            'maxItems': 20,
            'description': '导演级连续子镜头序列，按剧情节奏编排多景别、俯仰/过肩机位与微表情动作。',
        },
        'transition': {'type': 'string', 'description': '本分镜末镜落幅姿态与下一分镜的接戏锚点。'},
        **({'model_prompt': {
            'type': 'string',
            'minLength': 1,
            'description': '按所附目标视频模型专项优化 Skill 完整规范，将本分镜全部子镜头（cuts）无损编译出的最终视频提示词正文；必须保留本分镜全部 @{资产名} / @{资产名#形态名} 身份引用标记。',
        }} if include_model_prompt else {}),
        'blocking_map': _blocking_schema(blocking_maps),
    })
    return _object({
        'visual_style_anchor': {
            'type': 'string',
            'minLength': 1,
            'description': (
                '全剧恒定的成像介质与镜头光学/作画渲染基准前缀（英文，2–3 个纯技术词组，依据 project.style_label 与 project.style 一次性定调，'
                '若上下文已给出 project.visual_style_anchor 则原样沿用；严禁包含 horror/drama/comedy/school 等题材类型词、人物动作姿态或单场昼夜光线）。'
            ),
        },
        'shots': {'type': 'array', 'items': shot, 'minItems': 1, 'maxItems': 200},
    })


CONTRACTS = {
    'story': _object({
        'book_types': _STRINGS,
        'story_outline': _STRING,
        'key_characters': {'type': 'array', 'items': _object({
            'name': _STRING, 'aliases': _STRINGS, 'role': _STRING, 'description': _STRING,
            'chapter_numbers': {'type': 'array', 'items': {'type': 'integer'}},
        })},
    }),
    'screenplay': _object({'screenplay': _STRING}),
    'image': _object({'prompt': _STRING}),
    'video': _object({'prompt': _STRING}),
}


def output_contract(
    task: str,
    *,
    asset_specifications=None,
    duration_range=(1, 30),
    blocking_maps=False,
    include_model_prompt=False,
    director_1_5=False,
) -> dict:
    if task == 'assets':
        schema = asset_contract(asset_specifications)
    elif task == 'storyboard':
        schema = (
            storyboard_director_1_5_contract(duration_range, blocking_maps, include_model_prompt=include_model_prompt)
            if director_1_5
            else storyboard_contract(duration_range, blocking_maps, include_model_prompt=include_model_prompt)
        )
    else:
        schema = CONTRACTS[task]
    return {
        'name': task,
        'version': 1,
        **({'rendering_profile': 'director_1_5'} if task == 'storyboard' and director_1_5 else {}),
        'schema': deepcopy(schema),
    }


def bind_storyboard_candidates(contract: dict, entities: list[dict]) -> dict:
    """Use the actual request context as the sole source of allowed references."""
    result = deepcopy(contract)
    names = list(dict.fromkeys(entity['name'] for entity in entities))
    speakers = list(dict.fromkeys([entity['name'] for entity in entities if entity['asset_type'] == '人物'] + ['旁白', 'Narrator']))
    fields = result['schema']['properties']['shots']['items']['properties']
    fields['visible_asset_names'] = ({'type': 'array', 'items': {'type': 'string', 'enum': names}}
                                     if names else {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 0})
    if 'cuts' in fields:
        cut_props = fields['cuts']['items']['properties']
        cut_props['dialogue_speaker'] = {'type': ['string', 'null'], 'enum': [*speakers, None]}
    else:
        for key in ('dialogue', 'narration'):
            fields[key]['items']['properties']['speaker'] = {'type': 'string', 'enum': speakers}
    if fields['blocking_map'].get('type') == 'object':
        fields['blocking_map']['properties']['assets']['items']['properties']['asset_name'] = (
            {'type': ['string', 'null'], 'enum': [*names, None]} if names else {'type': 'null'})
    return result


def scene_prompt_edit_contract():
    return {'name': 'scene_prompt_edit', 'schema': _object({
        'prompt': {
            'type': 'string', 'minLength': 1,
            'description': '修改后的完整分镜提示词，包含未修改的内容。',
        },
        'description': _nullable({
            'type': 'string', 'minLength': 1,
            'description': '当分镜画面段落、开场/结尾事件或出镜主体发生变化时，返回准确概括修改后分镜画面的简短分镜描述；若仅做光影/措辞微调且分镜剧情摘要无需改变，返回 null。',
        }),
    })}


def scene_prompt_batch_contract(scene_ids):
    return {'name': 'scene_prompt_edit', 'schema': _object({
        'prompts': _object({str(identifier): _nullable({
            'type': 'string', 'minLength': 1,
            'description': '修改后的完整提示词；无需修改时返回 null。',
        }) for identifier in scene_ids}),
        'reply': {'type': 'string', 'description': '简短说明修改内容或回答问题，不使用 Markdown。'},
    })}

"""Typed object discovery and change sets; no arbitrary database fields."""

from utils.messages import localized_message

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.creation_agent import AgentTarget, StoryboardVisualChanges
from schemas.scene import MAX_SHOT_DURATION_SECONDS, SoraScenePromptConfig


_ASSET_TYPE_ALIASES: dict[str, int] = {
    '1': 1, 'person': 1, 'character': 1, '人物': 1, '角色': 1,
    '2': 2, 'scene': 2, 'location': 2, '场景': 2, '地点': 2,
    '3': 3, 'item': 3, 'prop': 3, '道具': 3, '物品': 3,
}


def _coerce_asset_type_value(raw):
    if isinstance(raw, str):
        mapped = _ASSET_TYPE_ALIASES.get(raw.strip().lower())
        if mapped is not None:
            return mapped
    return raw


def _coerce_int_list(raw):
    if not isinstance(raw, list):
        return raw
    out = []
    for item in raw:
        if isinstance(item, str) and item.strip().isdigit():
            out.append(int(item.strip()))
        else:
            out.append(item)
    return out


class CreationObjectQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["all", "asset", "variant", "scene", "chapter"] = "all"
    scope: Literal["chapter", "project"] = "chapter"
    chapter_id: int | None = Field(None, gt=0)
    asset_type: Literal[1, 2, 3] | None = None
    search: str = Field("", max_length=200)
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=30)

    @model_validator(mode='before')
    @classmethod
    def normalize_query_asset_type(cls, value):
        if isinstance(value, dict) and 'asset_type' in value:
            return {**value, 'asset_type': _coerce_asset_type_value(value['asset_type'])}
        return value


ObjectRef = Annotated[int, Field(gt=0, strict=True)] | Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,39}$")]


class ChangeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateSetting(ChangeInput):
    operation: Literal['create_setting']
    client_ref: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,39}$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=8000)
    prompt: str = Field(min_length=1, max_length=32000)
    chapter_ids: list[Annotated[int, Field(gt=0, strict=True)]] | None = Field(None, max_length=100)

    @model_validator(mode='before')
    @classmethod
    def normalize_chapter_ids(cls, value):
        if not isinstance(value, dict):
            return value
        cleaned = dict(value)
        if 'chapter_id' in cleaned:
            single = cleaned.pop('chapter_id')
            if 'chapter_ids' not in cleaned and single is not None:
                cleaned['chapter_ids'] = [single] if not isinstance(single, list) else single
        if 'chapter_ids' in cleaned:
            cleaned['chapter_ids'] = _coerce_int_list(cleaned['chapter_ids'])
        return cleaned


class CreateAssetSetting(CreateSetting):
    """新增人物、场景或道具基础设定。"""
    kind: Literal['asset'] = 'asset'
    asset_type: Literal[1, 2, 3]
    reference_layout: Literal[
        'character_turnaround',
        'group_portrait',
        'prop_single_view',
        'scene_four_view',
        'scene_single_view',
    ] = 'character_turnaround'
    aliases: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=30)
    is_global: bool = False
    main_image: str | None = Field(None, min_length=1, max_length=2000)
    angle_image_1: str | None = Field(None, min_length=1, max_length=2000)
    angle_image_2: str | None = Field(None, min_length=1, max_length=2000)
    generation_reference_images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def normalize_asset_setting_inputs(cls, value):
        if not isinstance(value, dict):
            return value
        cleaned = dict(value)
        if 'asset_type' in cleaned:
            cleaned['asset_type'] = _coerce_asset_type_value(cleaned['asset_type'])
        if 'image_url' in cleaned:
            img_val = cleaned.pop('image_url')
            if 'main_image' not in cleaned and img_val:
                cleaned['main_image'] = img_val
        return cleaned


class CreateVariantSetting(CreateSetting):
    """已有角色的章内形态；父资产确定类型，没有 asset_type、aliases 或 is_global 参数。"""
    kind: Literal['variant']
    parent: ObjectRef
    images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def normalize_variant_setting_inputs(cls, value):
        if not isinstance(value, dict):
            return value
        cleaned = dict(value)
        for alias_key in ('main_image', 'image_url'):
            if alias_key in cleaned:
                single = cleaned.pop(alias_key)
                if 'images' not in cleaned and isinstance(single, str) and single.strip():
                    cleaned['images'] = [single.strip()]
        return cleaned


SettingCreation = Annotated[CreateAssetSetting | CreateVariantSetting, Field(discriminator='kind')]


class PromptReplacement(ChangeInput):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False)
    old: str = Field(min_length=1, max_length=8000)
    new: str = Field(max_length=8000)


class CreationPromptPatch(ChangeInput):
    target: AgentTarget
    replacements: list[PromptReplacement] = Field(min_length=1, max_length=30)


class SettingFields(ChangeInput):
    prompt_replacements: list[PromptReplacement] | None = Field(None, min_length=1, max_length=30)
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=8000)
    prompt: str | None = Field(None, min_length=1, max_length=32000)
    aliases: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(None, max_length=30)
    chapter_ids: list[Annotated[int, Field(gt=0, strict=True)]] | None = Field(None, max_length=100)
    is_global: bool | None = None
    main_image: str | None = Field(None, min_length=1, max_length=2000)
    angle_image_1: str | None = Field(None, min_length=1, max_length=2000)
    angle_image_2: str | None = Field(None, min_length=1, max_length=2000)
    images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)
    generation_reference_images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def normalize_setting_image_aliases(cls, value):
        if not isinstance(value, dict):
            return value
        cleaned = dict(value)
        if 'image_url' in cleaned:
            img_val = cleaned.pop('image_url')
            if 'main_image' not in cleaned and img_val:
                cleaned['main_image'] = img_val
        return cleaned

    @model_validator(mode='after')
    def nonempty(self):
        if self.prompt is not None and self.prompt_replacements is not None:
            raise ValueError(localized_message('完整提示词和片段替换二选一'))
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError(localized_message('提供实际修改字段，未修改的字段省略，不传 null'))
        return self


class UpdateSetting(ChangeInput):
    operation: Literal['update_setting']
    target: AgentTarget
    fields: SettingFields

    @model_validator(mode='before')
    @classmethod
    def hoist_top_level_setting_fields(cls, value):
        if not isinstance(value, dict):
            return value
        hoistable = (
            'prompt_replacements', 'name', 'description', 'prompt', 'aliases',
            'chapter_ids', 'is_global', 'main_image', 'angle_image_1', 'angle_image_2',
            'images', 'generation_reference_images', 'image_url',
        )
        if not any(k in value for k in hoistable):
            return value
        cleaned = dict(value)
        fields = dict(cleaned['fields']) if isinstance(cleaned.get('fields'), dict) else {}
        for key in hoistable:
            if key in cleaned:
                val = cleaned.pop(key)
                if key not in fields and val is not None:
                    fields[key] = val
        cleaned['fields'] = fields
        return cleaned

    @model_validator(mode='after')
    def image_target(self):
        if self.target.kind == 'scene':
            raise ValueError(localized_message('该工具只编辑设定和形态'))
        if self.target.kind == 'variant' and (self.fields.aliases is not None or self.fields.is_global is not None):
            raise ValueError(localized_message('形态的别名由父资产决定'))
        return self


class CreateScene(ChangeInput):
    operation: Literal['create_scene']
    client_ref: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,39}$")
    chapter_id: int | None = Field(None, gt=0)
    # None appends; zero inserts at the beginning; a ref inserts after that scene.
    after: ObjectRef | Literal[0] | None = None
    description: str = Field(min_length=1, max_length=8000)
    duration: float = Field(ge=1, le=MAX_SHOT_DURATION_SECONDS, allow_inf_nan=False)
    assets: list[ObjectRef] = Field(default_factory=list, max_length=30)
    variant_refs: list[ObjectRef] = Field(default_factory=list, max_length=30)
    prompt: str | None = Field(None, min_length=1, max_length=32000)
    structure: SoraScenePromptConfig | None = None
    first_frame_url: str | None = Field(None, min_length=1, max_length=2000)
    last_frame_url: str | None = Field(None, min_length=1, max_length=2000)
    reference_images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def fill_structure_header(cls, value):
        from schemas.scene_normalization import normalize_create_scene_payload
        return normalize_create_scene_payload(value)

    @model_validator(mode='after')
    def one_prompt(self):
        if (self.prompt is None) == (self.structure is None):
            raise ValueError(localized_message('新增分镜必须提供完整文本或完整结构，二选一'))
        return self


class SceneContentChanges(StoryboardVisualChanges):
    dialogue: list[str] | None = None
    narration: list[str] | None = None
    sound_design: str | None = Field(None, min_length=1)

    @model_validator(mode='before')
    @classmethod
    def coerce_voice_fields(cls, values):
        if isinstance(values, dict):
            from schemas.scene_normalization import coerce_string_list
            coerced = dict(values)
            for key, split_semi, drop_empty in (
                ('dialogue', False, True),
                ('narration', False, True),
                ('actions', False, False),
                ('effect_restrictions', True, True),
                ('allowed_effects', True, True),
            ):
                if key in coerced and coerced[key] is not None:
                    coerced[key] = coerce_string_list(
                        coerced[key],
                        split_semicolons=split_semi,
                        drop_placeholders=drop_empty,
                    )
            return coerced
        return values


_SCENE_FIELD_KEYS = (
    'prompt_replacements',
    'description',
    'duration',
    'assets',
    'variant_refs',
    'after',
    'prompt',
    'visual',
    'structure',
    'name',
    'first_frame_url',
    'last_frame_url',
    'reference_images',
)
_VISUAL_ONLY_KEYS = tuple(
    k for k in (
        'reference_only_types',
        'shot_size_and_camera',
        'visual_style',
        'effect_restrictions',
        'time_setting',
        'environment',
        'spatial_relationships',
        'visual_prose',
        'actions',
        'format_and_look',
        'lenses_and_filtration',
        'lighting_and_atmosphere',
        'grade_and_palette',
        'camera_movement',
        'sound_design',
        'narration',
        'dialogue',
        'transition',
        'allowed_effects',
        'blocking_map',
        'segments',
    )
)


class SceneFields(ChangeInput):
    prompt_replacements: list[PromptReplacement] | None = Field(None, min_length=1, max_length=30)
    description: str | None = Field(None, min_length=1, max_length=8000)
    duration: float | None = Field(None, ge=1, le=MAX_SHOT_DURATION_SECONDS, allow_inf_nan=False)
    assets: list[ObjectRef] | None = Field(None, max_length=30)
    variant_refs: list[ObjectRef] | None = Field(None, max_length=30)
    after: ObjectRef | Literal[0] | None = None
    prompt: str | None = Field(None, min_length=1, max_length=32000)
    visual: SceneContentChanges | None = None
    first_frame_url: str | None = Field(None, min_length=1, max_length=2000)
    last_frame_url: str | None = Field(None, min_length=1, max_length=2000)
    reference_images: list[Annotated[str, Field(min_length=1, max_length=2000)]] | None = Field(None, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def drop_redundant_scene_name(cls, value):
        if not isinstance(value, dict):
            return value
        from schemas.scene_normalization import parse_duration_seconds

        cleaned = dict(value)
        if 'name' in cleaned:
            extra_name = cleaned.pop('name')
            if 'description' not in cleaned and isinstance(extra_name, str) and extra_name.strip():
                cleaned['description'] = extra_name.strip()
        if 'structure' in cleaned:
            struct_val = cleaned.pop('structure')
            if ('visual' not in cleaned or cleaned['visual'] is None) and struct_val is not None:
                cleaned['visual'] = struct_val
        top_visual = {k: cleaned.pop(k) for k in _VISUAL_ONLY_KEYS if k in cleaned}
        if top_visual:
            if isinstance(cleaned.get('visual'), dict):
                cleaned['visual'] = {**top_visual, **cleaned['visual']}
            elif cleaned.get('visual') is None and cleaned.get('prompt') is None and cleaned.get('prompt_replacements') is None:
                cleaned['visual'] = top_visual
        if 'duration' in cleaned and isinstance(cleaned['duration'], str):
            parsed_dur = parse_duration_seconds(cleaned['duration'], default=-1.0)
            if parsed_dur > 0:
                cleaned['duration'] = parsed_dur
        if isinstance(cleaned.get('visual'), dict):
            vdict = dict(cleaned['visual'])
            if 'duration' in vdict:
                v_dur = vdict.pop('duration')
                if ('duration' not in cleaned or cleaned['duration'] is None) and v_dur is not None:
                    parsed_dur = parse_duration_seconds(v_dur, default=-1.0)
                    if parsed_dur > 0:
                        cleaned['duration'] = parsed_dur
            if 'description' in vdict:
                v_desc = vdict.pop('description')
                if ('description' not in cleaned or cleaned['description'] is None) and isinstance(v_desc, str) and v_desc.strip():
                    cleaned['description'] = v_desc.strip()
            for header_key in ('sequence', 'visible_asset_names', 'source_scene_number', 'duration_split_part'):
                vdict.pop(header_key, None)
            if 'prompt' in vdict:
                v_prompt = vdict.pop('prompt')
                if isinstance(v_prompt, str) and v_prompt.strip() and not vdict and 'prompt' not in cleaned:
                    cleaned['prompt'] = v_prompt.strip()
            if vdict:
                cleaned['visual'] = vdict
            else:
                cleaned.pop('visual', None)
        if 'prompt' in cleaned and isinstance(cleaned['prompt'], str) and not cleaned['prompt'].strip():
            if any(
                cleaned.get(k) is not None
                for k in (
                    'visual', 'prompt_replacements', 'description', 'duration',
                    'assets', 'variant_refs', 'first_frame_url', 'last_frame_url', 'reference_images',
                )
            ) or 'after' in cleaned:
                cleaned.pop('prompt', None)
        return cleaned

    @model_validator(mode='after')
    def nonempty(self):
        if not self.model_fields_set:
            raise ValueError(localized_message('至少提供一个修改字段'))
        if sum(value is not None for value in (self.prompt, self.visual, self.prompt_replacements)) > 1:
            raise ValueError(localized_message('纯文本和结构化 Prompt 修改二选一'))
        if any(getattr(self, key) is None for key in self.model_fields_set - {'after'}):
            raise ValueError(localized_message('未修改的字段省略，不传 null'))
        return self


class UpdateScene(ChangeInput):
    operation: Literal['update_scene']
    scene_id: int = Field(gt=0)
    fields: SceneFields

    @model_validator(mode='before')
    @classmethod
    def hoist_top_level_scene_fields(cls, value):
        if not isinstance(value, dict):
            return value
        cleaned = dict(value)
        if 'scene_id' not in cleaned:
            if isinstance(cleaned.get('id'), int):
                cleaned['scene_id'] = cleaned.pop('id')
            elif isinstance(cleaned.get('target'), int):
                cleaned['scene_id'] = cleaned.pop('target')
            elif (
                isinstance(cleaned.get('target'), dict)
                and cleaned['target'].get('kind') in {None, 'scene'}
                and isinstance(cleaned['target'].get('id'), int)
            ):
                cleaned['scene_id'] = cleaned.pop('target')['id']
        elif 'target' in cleaned:
            tgt = cleaned['target']
            if tgt == cleaned['scene_id'] or (
                isinstance(tgt, dict)
                and tgt.get('kind') in {None, 'scene'}
                and tgt.get('id') == cleaned['scene_id']
            ):
                cleaned.pop('target', None)
        for echo_key in ('chapter_id', 'sequence'):
            cleaned.pop(echo_key, None)
        has_top_fields = any(k in cleaned for k in _SCENE_FIELD_KEYS) or any(k in cleaned for k in _VISUAL_ONLY_KEYS)
        if not has_top_fields:
            return cleaned
        fields = dict(cleaned['fields']) if isinstance(cleaned.get('fields'), dict) else {}
        for key in _SCENE_FIELD_KEYS:
            if key in cleaned:
                val = cleaned.pop(key)
                if key not in fields and (val is not None or key == 'after'):
                    fields[key] = val
        top_visual = {k: cleaned.pop(k) for k in _VISUAL_ONLY_KEYS if k in cleaned}
        if top_visual:
            if isinstance(fields.get('visual'), dict):
                fields['visual'] = {**top_visual, **fields['visual']}
            elif fields.get('visual') is None and fields.get('prompt') is None and fields.get('prompt_replacements') is None:
                fields['visual'] = top_visual
        cleaned['fields'] = fields
        return cleaned


class DeleteObject(ChangeInput):
    operation: Literal['delete']
    target: AgentTarget

    @model_validator(mode='before')
    @classmethod
    def coerce_unambiguous_delete_id(cls, value):
        if not isinstance(value, dict) or 'target' in value:
            return value
        present = [
            (kind, key)
            for kind, key in (('scene', 'scene_id'), ('asset', 'asset_id'), ('variant', 'variant_id'))
            if key in value and isinstance(value[key], int)
        ]
        if len(present) != 1:
            return value
        kind, key = present[0]
        cleaned = dict(value)
        cleaned['target'] = {'kind': kind, 'id': cleaned.pop(key)}
        return cleaned


CreationOperation = Annotated[SettingCreation | UpdateSetting | CreateScene | UpdateScene | DeleteObject, Field(discriminator='operation')]


class CreationChangeSet(ChangeInput):
    operations: list[CreationOperation] = Field(min_length=1, max_length=100)

    @model_validator(mode='before')
    @classmethod
    def default_setting_kind(cls, value):
        # Preserve the existing asset shorthand while exposing separate schemas
        # for new base settings and variants to the model.
        if isinstance(value, dict) and isinstance(value.get('operations'), list):
            import hashlib
            import re as _re

            valid_ref_re = _re.compile(r'^[a-zA-Z][a-zA-Z0-9_-]{0,39}$')

            def _sanitize_ref_token(raw: str) -> str:
                token = raw.strip()
                if not token or valid_ref_re.match(token):
                    return token
                ascii_slug = _re.sub(r'[^a-zA-Z0-9_-]+', '_', token).strip('_')
                digest_tail = hashlib.sha1(token.encode('utf-8', errors='ignore')).hexdigest()[:8]
                if not ascii_slug:
                    return f"ref_{digest_tail}"
                if not ascii_slug[0].isalpha():
                    ascii_slug = f"ref_{ascii_slug}"
                if ascii_slug != token and any(ord(ch) > 127 for ch in token):
                    ascii_slug = f"{ascii_slug[:28]}_{digest_tail}"
                return ascii_slug[:40]

            def _remap_obj_ref(v):
                if isinstance(v, str) and v.strip():
                    return _sanitize_ref_token(v)
                return v

            normalized_ops = []
            for item in value['operations']:
                if not isinstance(item, dict):
                    normalized_ops.append(item)
                    continue
                cur = dict(item)
                if 'operation' not in cur:
                    if 'client_ref' in cur and (
                        'asset_type' in cur
                        or 'reference_layout' in cur
                        or cur.get('kind') in {'asset', 'variant'}
                        or 'parent' in cur
                    ):
                        cur['operation'] = 'create_setting'
                        if 'parent' in cur and 'kind' not in cur:
                            cur['kind'] = 'variant'
                    elif 'client_ref' in cur and ('structure' in cur or 'duration' in cur):
                        cur['operation'] = 'create_scene'
                    elif 'scene_id' in cur:
                        cur['operation'] = 'update_scene'
                    elif isinstance(cur.get('target'), dict) and (
                        'fields' in cur
                        or any(k in cur for k in ('prompt', 'prompt_replacements', 'description', 'name', 'aliases', 'chapter_ids', 'is_global'))
                    ):
                        cur['operation'] = 'update_setting'
                if isinstance(cur.get('client_ref'), str) and cur['client_ref'].strip():
                    cur['client_ref'] = _sanitize_ref_token(cur['client_ref'])
                if 'parent' in cur:
                    cur['parent'] = _remap_obj_ref(cur['parent'])
                if 'after' in cur:
                    cur['after'] = _remap_obj_ref(cur['after'])
                if isinstance(cur.get('assets'), list):
                    cur['assets'] = [_remap_obj_ref(x) for x in cur['assets']]
                if isinstance(cur.get('variant_refs'), list):
                    cur['variant_refs'] = [_remap_obj_ref(x) for x in cur['variant_refs']]
                if cur.get('operation') == 'create_setting' and 'kind' not in cur:
                    normalized_ops.append({**cur, 'kind': 'asset'})
                elif (
                    cur.get('operation') == 'update_setting'
                    and isinstance(cur.get('target'), dict)
                    and cur['target'].get('kind') == 'scene'
                    and isinstance(cur.get('fields'), dict)
                    and set(cur['fields']).issubset(
                        {'name', 'description', 'duration', 'prompt', 'prompt_replacements', 'visual', 'assets', 'variant_refs', 'after'}
                    )
                ):
                    normalized_ops.append({
                        'operation': 'update_scene',
                        'scene_id': cur['target'].get('id'),
                        'fields': cur['fields'],
                    })
                else:
                    normalized_ops.append(cur)
            value = {**value, 'operations': normalized_ops}
        return value

    @model_validator(mode='after')
    def unique_references(self):
        refs = [item.client_ref for item in self.operations if isinstance(item, (CreateSetting, CreateScene))]
        if len(set(refs)) != len(refs):
            raise ValueError(localized_message('同一批新增对象的 client_ref 不能重复'))
        return self

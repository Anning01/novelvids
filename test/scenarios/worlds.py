"""Starting project states that real users are in when they open the assistant.

Every scenario names one world. A world is rebuilt from scratch per run, so scenarios
never share state. All worlds use the same small story 《雾港来信》 so expectations can
name concrete characters, places and episodes.

Reference keys (used by catalog `targets`/`refs`):
  persons  linlan, zhouming, chenbo, suwan     scenes  dock, post_office, apartment
  item     letter                              variant linlan_raincoat (chapter 3)
  shots    c1s1..c1s6 (chapter 1), c2s1..c2s4 (chapter 2)
"""

import re
from dataclasses import dataclass, field
from uuid import uuid4

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.novel import Novel
from models.scene import Scene
from prompts.storyboard import format_storyboard_prompt
from schemas.scene import SceneEntity, SoraScenePromptConfig
from test.visual_fields import trait_labels

STORY_OUTLINE = (
    '《雾港来信》：记者林岚在雾港码头收到一封二十年前寄出、署名失踪父亲的信。'
    '她与刑警周鸣追查旧邮局的扣信记录，老邮差陈伯坦白当年受人胁迫扣下了信。'
    '暴雨夜林岚在码头找到父亲留下的第二封信，发现父亲失踪与港口走私案有关。'
)
PROJECT_SETTING = '现代港口悬疑短剧，写实冷色调。林岚：二十八岁记者，黑色齐肩短发，灰色风衣。周鸣：三十二岁刑警，深蓝色夹克。'

CHAPTER_TEXT = {
    1: ('雾夜来信',
        '雾港的夜雾压得很低，码头的灯只剩一圈昏黄。林岚裹紧灰色风衣，站在三号泊位等一个匿名爆料人。'
        '来的却是老邮差陈伯，他从绿色邮包里掏出一封泛黄的信，说这是二十年前就该送到她家的。'
        '信封上的字迹是父亲的。林岚的手指发抖，刚要拆开，一束手电光照了过来。'
        '刑警周鸣亮出证件，说这片码头今晚有走私交易，问她为什么在这里。林岚把信塞进风衣内袋，说自己只是来采访。'
        '周鸣盯着她看了很久，递给她一张名片：“有麻烦就打给我。”陈伯已经消失在雾里。'),
    2: ('旧邮局',
        '第二天，林岚拉着周鸣去了城西的旧邮局。邮局早已停业，柜台积着灰，墙上挂着停摆的挂钟。'
        '他们在档案柜里找到二十年前的扣信登记簿，林岚父亲那封信的那一页被人撕掉了。'
        '陈伯从后门进来，看见登记簿，脸色发白。在周鸣的追问下，他承认当年有人塞给他一笔钱，让他扣下这封信。'
        '“那人说，信送出去，你女儿就没命了。”林岚的手机响起，妹妹苏晚在电话里哭着说家里被人翻过。'),
    3: ('暴雨码头',
        '暴雨夜，林岚换上蓝色长雨衣，独自回到三号泊位。她按信里画的记号，在一排生锈的系缆桩下摸索。'
        '铁丝划破了她的左手，她用手帕草草缠住。缆桩底座里藏着一个铁盒，里面是父亲的第二封信和一张走私船的照片。'
        '周鸣赶到时，码头的探照灯忽然全部亮起，几个黑影从集装箱后面围了上来。'
        '周鸣把林岚护在身后，低声说：“信收好，别回头。”'),
}

SCREENPLAY = {
    1: '''第1集　雾夜来信

1-1　雾港码头三号泊位　外　夜
出场：林岚、陈伯
关键道具：泛黄的信封、绿色邮包

△ 浓雾压在海面上，码头灯只剩一圈昏黄。林岚裹紧灰色风衣，看了一眼手表。
△ 雾里传来自行车铃声。陈伯推着旧自行车出现，绿色邮包挂在车把上。
陈伯：林小姐，这封信，二十年前就该送到你家。
△ 陈伯把一封泛黄的信封递过去。林岚看清信封上的字迹，手指一抖。
林岚：这是……我爸的字。
【音效】远处货轮低沉的汽笛。

1-2　雾港码头三号泊位　外　夜
出场：林岚、周鸣、陈伯
关键道具：泛黄的信封、刑警证件

△ 一束手电光打在林岚脸上。周鸣从集装箱后走出，亮出证件。
周鸣：警察。今晚这片码头不太平，你在等谁？
林岚：我是记者，来采访。
△ 林岚把信塞进风衣内袋。周鸣的目光跟着她的手。
周鸣：有麻烦就打给我。
△ 周鸣递上名片。林岚回头，陈伯已经消失在雾里。
''',
    2: '''第2集　旧邮局

2-1　城西旧邮局　内　日
出场：林岚、周鸣
关键道具：扣信登记簿、停摆的挂钟

△ 灰尘在百叶窗透进的光里浮动。墙上的挂钟停在三点十分。
△ 林岚拉开档案柜，抽出一本发黄的扣信登记簿，飞快翻页。
林岚：就是这一年……这一页被撕了。
周鸣：撕得很整齐，是有人专门来过。

2-2　城西旧邮局　内　日
出场：林岚、周鸣、陈伯
仅声音：苏晚
关键道具：扣信登记簿、林岚的手机

△ 后门吱呀一声。陈伯站在门口，看见登记簿，脸色发白。
周鸣：陈伯，二十年前，是谁让你扣下这封信？
陈伯：那人说，信送出去，你女儿就没命了。
△ 林岚的手机响起。
苏晚（电话里，哭腔）：姐，家里被人翻过了！
''',
    3: '''第3集　暴雨码头

3-1　雾港码头三号泊位　外　夜（暴雨）
出场：林岚
关键道具：铁盒、第二封信

△ 暴雨砸在集装箱顶上。林岚穿着蓝色长雨衣，蹲在一排生锈的系缆桩前摸索。
△ 铁丝划开她的左手，血混着雨水流下。她咬牙用手帕缠住。
△ 缆桩底座里，她摸出一个铁盒。盒里是第二封信和一张走私船的照片。

3-2　雾港码头三号泊位　外　夜（暴雨）
出场：林岚、周鸣
关键道具：铁盒

△ 探照灯忽然全部亮起，几个黑影从集装箱后围上来。
△ 周鸣冲进光圈，把林岚护在身后。
周鸣：信收好，别回头。
''',
}

PERSONS = {
    'linlan': ('林岚', '二十八岁记者，追查父亲失踪真相的女主角。',
               ['现代都市', '中国', '东亚人', '写实悬疑', '瘦削鹅蛋脸，细长眉，眼神警觉', '黑色齐肩短发', '无耳饰',
                '纤瘦，中等身高', '七头身', '灰色粗纺长风衣，左衣领有缺口', '深色直筒长裤', '黑色短靴', '女', '28岁']),
    'zhouming': ('周鸣', '三十二岁刑警，追查港口走私案，保护林岚。',
                 ['现代都市', '中国', '东亚人', '写实悬疑', '方脸，浓眉，下颌线硬朗', '黑色短发', '无耳饰',
                  '高大结实', '七头半身', '深蓝色夹克，内搭灰色T恤', '黑色工装裤', '黑色作战靴', '男', '32岁']),
    'chenbo': ('陈伯', '老邮差，二十年前受胁迫扣下了林岚父亲的信。',
               ['现代都市', '中国', '东亚人', '写实悬疑', '瘦长脸，皱纹深，眼袋重', '花白短发', '无耳饰',
                '瘦小微驼', '六头半身', '洗旧的绿色邮差制服外套', '灰色长裤', '旧布鞋', '男', '67岁']),
    'suwan': ('苏晚', '林岚的妹妹，大学生，家中被人翻查。',
              ['现代都市', '中国', '东亚人', '写实悬疑', '圆脸，大眼睛，鼻尖小', '黑色长马尾', '小银耳钉',
               '娇小', '七头身', '米白色针织开衫', '浅蓝牛仔裤', '白色帆布鞋', '女', '20岁']),
}
PLACES = {
    'dock': ('雾港码头', 2, '走私线索所在的码头三号泊位。',
             '夜雾笼罩的港口三号泊位，湿漉漉的水泥地面，一排生锈的系缆桩，左侧堆叠红蓝集装箱，昏黄的钠灯，远处货轮剪影。'),
    'post_office': ('城西旧邮局', 2, '停业多年的邮局，存放二十年前的扣信登记簿。',
                    '停业的老邮局内部，木质柜台积灰，墙上挂着停在三点十分的挂钟，右侧一排绿色铁皮档案柜，百叶窗透进斜光。'),
    'apartment': ('林岚公寓', 2, '林岚与苏晚合住的公寓。',
                  '老式两居室客厅，米色墙面，布艺沙发，书架上堆满旧报纸，窗外是港口城市夜景。'),
    'letter': ('泛黄的信封', 3, '父亲二十年前寄出的信，故事核心线索。',
               '泛黄发脆的牛皮纸信封，左上角贴着褪色的旧邮票，邮戳模糊，正面是钢笔手写地址，封口火漆残缺。'),
}
RAINCOAT_TRAITS = '黑色齐肩短发，瘦削鹅蛋脸，穿蓝色长雨衣，左手缠着被血浸湿的白色手帕。'

SHOTS = {
    1: [('雾中等待', 'dock', ['linlan'], '@{林岚}独自站在@{雾港码头}昏黄的灯下，抬腕看表。', '中景，侧面机位'),
        ('邮差现身', 'dock', ['linlan', 'chenbo'], '@{陈伯}推着旧自行车从雾里出现，停在@{林岚}面前。', '全景，正面机位'),
        ('递信', 'dock', ['linlan', 'chenbo', 'letter'], '@{陈伯}把@{泛黄的信封}递给@{林岚}。', '近景，过肩机位'),
        ('认出字迹', 'dock', ['linlan', 'letter'], '@{林岚}盯着@{泛黄的信封}上的字迹，手指发抖。', '特写'),
        ('刑警出现', 'dock', ['linlan', 'zhouming'], '手电光打在@{林岚}脸上，@{周鸣}从集装箱后走出亮出证件。', '中景，正反打'),
        ('陈伯消失', 'dock', ['linlan'], '@{林岚}回头，雾里已经没有人影。', '全景，缓慢推镜')],
    2: [('翻找档案', 'post_office', ['linlan', 'zhouming'], '@{林岚}在@{城西旧邮局}的档案柜前翻登记簿，@{周鸣}举着手电。', '中景'),
        ('撕掉的一页', 'post_office', ['linlan'], '@{林岚}手指停在被撕掉的那一页残边上。', '特写'),
        ('陈伯进门', 'post_office', ['chenbo', 'zhouming'], '@{陈伯}站在后门口，脸色发白，@{周鸣}转身看他。', '全景'),
        ('电话响起', 'post_office', ['linlan'], '@{林岚}接起电话，表情骤变。', '近景')],
}


@dataclass
class World:
    name: str
    novel_id: int
    chapters: dict[int, int] = field(default_factory=dict)
    refs: dict[str, tuple[str, int]] = field(default_factory=dict)

    def ref(self, key: str) -> tuple[str, int]:
        if key in self.refs:
            return self.refs[key]
        if chapter_key(key) in self.chapters:
            return 'chapter', self.chapters[chapter_key(key)]
        raise KeyError(f'world {self.name!r} has no reference {key!r}')


def person_traits(values: list[str]) -> str:
    return '\n'.join(f'**{label}**: {value}' for label, value in zip(trait_labels(), values))


async def _novel(label: str, owner: dict, **overrides) -> Novel:
    values = dict(name=f'场景验收-{label}-{uuid4().hex[:6]}', author='场景验收', content='', total_chapters=0,
                  storyboard_strategy='cinematic', style_key='realistic-general', workflow_kind='script',
                  aspect_ratio='16:9', resolution='720p', shot_duration_max=15,
                  storyboard_setting='沿用当前电影化分镜规则，强调连续动作、景别变化与情绪转折，以电影感画面和人物表演推进剧情。',
                  team_id=owner.get('team_id'), created_by=owner.get('user_id'))
    values.update(overrides)
    return await Novel.create(**values)


async def _chapters(world: World, novel: Novel, numbers, *, screenplay: set[int] = frozenset(), text=CHAPTER_TEXT):
    for number in numbers:
        name, content = text[number] if number in text else (f'第{number}章', f'第{number}章正文：' + CHAPTER_TEXT[1 + (number - 1) % 3][1])
        chapter = await Chapter.create(novel=novel, number=number, name=name, content=content,
                                       screenplay=SCREENPLAY.get(1 + (number - 1) % 3) if number in screenplay else None)
        world.chapters[number] = chapter.id
    await Novel.filter(id=novel.id).update(total_chapters=len(world.chapters))


async def _assets(world: World, novel: Novel, chapters=(1, 2, 3)) -> dict[str, Asset]:
    assets = {}
    for key, (name, description, values) in PERSONS.items():
        traits = person_traits(values)
        assets[key] = await Asset.create(novel=novel, canonical_name=name, asset_type=1, description=description,
            base_traits=traits, main_image=f'synthetic/{key}.png', source_chapters=list(chapters), last_updated_chapter=max(chapters))
    for key, (name, kind, description, traits) in PLACES.items():
        assets[key] = await Asset.create(novel=novel, canonical_name=name, asset_type=kind, description=description,
            base_traits=traits, main_image=f'synthetic/{key}.png', source_chapters=list(chapters), last_updated_chapter=max(chapters))
    for key, asset in assets.items():
        world.refs[key] = ('asset', asset.id)
    if 3 in chapters:
        variant = await AssetVariant.create(asset=assets['linlan'], name='暴雨雨衣', description='第3集暴雨夜造型，左手受伤。',
                                            base_traits=RAINCOAT_TRAITS, chapter_numbers=[3], images=['synthetic/raincoat.png'])
        world.refs['linlan_raincoat'] = ('variant', variant.id)
    return assets


def _entity(asset: Asset) -> SceneEntity:
    kind = {1: '人物', 2: '场景', 3: '物品'}[asset.asset_type]
    return SceneEntity(asset_id=asset.id, name=asset.canonical_name, aliases=[], asset_type=kind, description=asset.base_traits)


def _shot_config(sequence: int, title: str, prose: str, camera: str) -> SoraScenePromptConfig:
    return SoraScenePromptConfig(
        sequence=sequence, description=title, duration='5s', shot_size_and_camera=camera,
        visual_style='冷色写实悬疑风', effect_restrictions=['禁止廉价发光特效'], time_setting='深夜，浓雾',
        environment='海雾缓慢流动，灯光被雾晕开', spatial_relationships='人物位于画面中央，入口在画面左侧',
        visual_prose=prose, actions=[f'0s-5s: {prose}'], format_and_look='35mm 数字摄影颗粒',
        lenses_and_filtration='35mm 球面镜头', lighting_and_atmosphere='昏黄钠灯与冷色雾气',
        grade_and_palette='青灰阴影，低饱和', camera_movement='缓慢推镜', sound_design='海浪、远处汽笛',
        narration=[], dialogue=[], transition='沿推镜方向承接下一镜头')


async def _storyboard(world: World, assets: dict[str, Asset], chapter_numbers=(1, 2), *, legacy: bool = False):
    for number in chapter_numbers:
        chapter = await Chapter.get(id=world.chapters[number])
        for index, (title, place, people, prose, camera) in enumerate(SHOTS[number], start=1):
            bound = [assets[place], *(assets[key] for key in people)]
            shot = _shot_config(index, title, prose, camera)
            values = dict(prompt_params=shot.model_dump(mode='json'),
                          prompt=format_storyboard_prompt(shot, entities=[_entity(a) for a in bound]))
            if legacy and number == 1 and index in (2, 5):
                values = dict(prompt_params={}, prompt='')            # never generated
            elif legacy and number == 1 and index == 3:
                values = dict(prompt_params={}, prompt=f'{title}：{prose.replace("@{", "").replace("}", "")}')  # hand-typed text
            scene = await Scene.create(chapter=chapter, sequence=index, description=title, duration=5,
                                       metadata={'synthetic': True}, **values)
            if not (legacy and number == 1 and index == 4):            # missing reference bindings
                await scene.assets.add(*bound)
            world.refs[f'c{number}s{index}'] = ('scene', scene.id)


async def build_world(name: str, owner: dict, label: str) -> World:
    """Create the named starting state; `owner` carries team_id/user_id of the runner."""
    if name not in WORLDS:
        raise KeyError(f'unknown world {name!r}')
    return await WORLDS[name](owner, label)


async def blank(owner, label):
    novel = await _novel(label, owner)
    return World('blank', novel.id)


async def outline_only(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    return World('outline_only', novel.id)


async def novel_raw(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    world = World('novel_raw', novel.id)
    await _chapters(world, novel, (1, 2, 3))
    return world


async def screenplay_partial(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    world = World('screenplay_partial', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1})
    return world


async def screenplay_all(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    world = World('screenplay_all', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    return world


async def assets_ready(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    world = World('assets_ready', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    await _assets(world, novel)
    return world


async def storyboard_ready(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING, storyboard_enabled=True)
    world = World('storyboard_ready', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    assets = await _assets(world, novel)
    await _storyboard(world, assets)
    return world


async def storyboard_legacy(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING, storyboard_enabled=True)
    world = World('storyboard_legacy', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    assets = await _assets(world, novel)
    await _storyboard(world, assets, legacy=True)
    return world


async def episodes_managed(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING,
                         episodes_managed=True, project_type='short_drama', aspect_ratio='9:16')
    world = World('episodes_managed', novel.id)
    await _chapters(world, novel, (1, 2, 3, 4, 5), screenplay={1, 2, 3})
    await _assets(world, novel)
    return world


async def large(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING)
    world = World('large', novel.id)
    await _chapters(world, novel, range(1, 31), screenplay=set(range(1, 11)))
    assets = await _assets(world, novel)
    for index in range(1, 33):
        chapter = (index - 1) % 30 + 1
        asset = await Asset.create(novel=novel, canonical_name=f'码头工人{index:02d}', asset_type=1,
            description=f'第{chapter}章出场的码头工人。', base_traits=person_traits(PERSONS['zhouming'][2]),
            source_chapters=[chapter], last_updated_chapter=chapter)
        world.refs[f'worker{index:02d}'] = ('asset', asset.id)
    await _storyboard(world, assets, chapter_numbers=(1,))
    return world


async def anime_vertical(owner, label):
    novel = await _novel(label, owner, story_outline=STORY_OUTLINE, project_setting=PROJECT_SETTING, style_key=None,
                         custom_style_prompt='日系赛璐璐动画风格，明快高饱和配色，清晰描线。', aspect_ratio='9:16',
                         storyboard_enabled=True)
    world = World('anime_vertical', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    assets = await _assets(world, novel)
    await _storyboard(world, assets, chapter_numbers=(1,))
    return world


async def storyboard_video_refs(owner, label):
    """Storyboard world with canvas-indexed reference videos (6s bound, 8s unbound, 22s >15s limit)."""
    from models.config import AiModelConfig
    from services.video.reference_media import reference_mention_syntax
    from utils.enums import AiTaskTypeEnum, VideoGenerationModelTypeEnum

    video_cfg = await AiModelConfig.filter(
        task_type=AiTaskTypeEnum.video.value,
        video_model_type__in=[
            VideoGenerationModelTypeEnum.seedance_2.value,
            VideoGenerationModelTypeEnum.seedance_2_fast.value,
            VideoGenerationModelTypeEnum.seedance_2_mini.value,
            VideoGenerationModelTypeEnum.seedance_2_5_flash.value,
            VideoGenerationModelTypeEnum.minimax_h3.value,
        ],
        is_active=True,
    ).first()
    if video_cfg is None:
        video_cfg = await AiModelConfig.create(
            task_type=AiTaskTypeEnum.video.value,
            name='Seedance 2.0 验收配置',
            model='doubao-seedance-2.0',
            api_key='synthetic-key',
            base_url='https://example.test/v1',
            api_protocol='volcengine_ark',
            video_model_type=VideoGenerationModelTypeEnum.seedance_2.value,
            is_active=True,
        )

    novel = await _novel(
        label,
        owner,
        story_outline=STORY_OUTLINE,
        project_setting=PROJECT_SETTING,
        storyboard_enabled=True,
        video_model_config_id=video_cfg.id,
    )
    world = World('storyboard_video_refs', novel.id)
    await _chapters(world, novel, (1, 2, 3), screenplay={1, 2, 3})
    assets = await _assets(world, novel)
    await _storyboard(world, assets, chapter_numbers=(1, 2))

    # c1s1: 已在提示词中绑定 6 秒参考视频
    s1 = await Scene.get(id=world.refs['c1s1'][1])
    s1_url = '/media/ref_fog_push_6s.mp4'
    s1_marker = reference_mention_syntax('video', s1_url)
    s1_params = {**(s1.prompt_params or {}), 'camera_movement': f'参考 {s1_marker} 缓慢推镜'}
    s1_shot = SoraScenePromptConfig.model_validate(s1_params)
    await s1.fetch_related('assets')
    s1_prompt = format_storyboard_prompt(s1_shot, entities=[_entity(a) for a in s1.assets])
    await Scene.filter(id=s1.id).update(
        prompt=s1_prompt,
        prompt_params=s1_params,
        metadata={
            **(s1.metadata or {}),
            'video_reference_media': [
                {
                    'type': 'video',
                    'url': s1_url,
                    'mention_url': s1_url,
                    'name': '夜雾推镜参考.mp4',
                    'duration': 6.0,
                    'width': 1280,
                    'height': 720,
                }
            ],
        },
    )

    # c1s2: 画布连线索引了 8 秒参考视频（仅在 metadata.video_reference_media 中，尚未写进 prompt）
    s2 = await Scene.get(id=world.refs['c1s2'][1])
    await Scene.filter(id=s2.id).update(
        metadata={
            **(s2.metadata or {}),
            'video_reference_media': [
                {
                    'type': 'video',
                    'url': '/media/ref_side_follow_8s.mp4',
                    'mention_url': '/media/ref_side_follow_8s.mp4',
                    'name': '侧面跟拍参考.mp4',
                    'duration': 8.0,
                    'width': 1280,
                    'height': 720,
                }
            ],
        }
    )

    # c1s3: 画布连线索引了 22 秒（>15s）参考视频（模拟用户反馈：画布索引后分镜出现，测试小助手识别与超限诊断）
    s3 = await Scene.get(id=world.refs['c1s3'][1])
    await Scene.filter(id=s3.id).update(
        metadata={
            **(s3.metadata or {}),
            'video_reference_media': [
                {
                    'type': 'video',
                    'url': '/media/ref_long_chase_22s.mp4',
                    'mention_url': '/media/ref_long_chase_22s.mp4',
                    'name': '长镜头追逐参考.mp4',
                    'duration': 22.0,
                    'width': 1280,
                    'height': 720,
                }
            ],
        }
    )
    return world


WORLDS = {
    'blank': blank,
    'outline_only': outline_only,
    'novel_raw': novel_raw,
    'screenplay_partial': screenplay_partial,
    'screenplay_all': screenplay_all,
    'assets_ready': assets_ready,
    'storyboard_ready': storyboard_ready,
    'storyboard_legacy': storyboard_legacy,
    'storyboard_video_refs': storyboard_video_refs,
    'episodes_managed': episodes_managed,
    'large': large,
    'anime_vertical': anime_vertical,
}

# Which reference keys each world provides; the catalog validator uses this offline.
_ASSET_KEYS = set(PERSONS) | set(PLACES)
_SHOT_KEYS = {f'c{n}s{i}' for n, shots in SHOTS.items() for i in range(1, len(shots) + 1)}
WORLD_REFS: dict[str, set[str]] = {
    'blank': set(), 'outline_only': set(),
    'novel_raw': {'ch1', 'ch2', 'ch3'}, 'screenplay_partial': {'ch1', 'ch2', 'ch3'}, 'screenplay_all': {'ch1', 'ch2', 'ch3'},
    'assets_ready': {'ch1', 'ch2', 'ch3', 'linlan_raincoat'} | _ASSET_KEYS,
    'storyboard_ready': {'ch1', 'ch2', 'ch3', 'linlan_raincoat'} | _ASSET_KEYS | _SHOT_KEYS,
    'storyboard_legacy': {'ch1', 'ch2', 'ch3', 'linlan_raincoat'} | _ASSET_KEYS | _SHOT_KEYS,
    'storyboard_video_refs': {'ch1', 'ch2', 'ch3', 'linlan_raincoat'} | _ASSET_KEYS | _SHOT_KEYS,
    'episodes_managed': {f'ch{n}' for n in range(1, 6)} | {'linlan_raincoat'} | _ASSET_KEYS,
    'large': {f'ch{n}' for n in range(1, 31)} | {'linlan_raincoat'} | _ASSET_KEYS | {f'worker{i:02d}' for i in range(1, 33)}
             | {f'c1s{i}' for i in range(1, 7)},
    'anime_vertical': {'ch1', 'ch2', 'ch3', 'linlan_raincoat'} | _ASSET_KEYS | {f'c1s{i}' for i in range(1, 7)},
}
def chapter_key(key: str) -> int | None:
    return int(key[2:]) if re.fullmatch(r'ch\d+', key) else None


WORLD_CHAPTERS = {name: {chapter_key(key) for key in refs if chapter_key(key)} for name, refs in WORLD_REFS.items()}

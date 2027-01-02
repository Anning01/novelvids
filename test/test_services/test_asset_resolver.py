import pytest

from models.novel import Novel
from models.asset import Asset
from models.asset_variant import AssetVariant
from services.video.asset_resolver import (
    MENTION_PATTERN,
    normalize_selected_variant_ids,
    resolve_assets,
)
from services.video.seedance import SeedanceGenerator
from utils.enums import AssetTypeEnum


@pytest.mark.asyncio
async def test_bound_multiple_forms_are_all_resolved_without_losing_base_or_order():
    novel = await Novel.create(name='Selected simultaneous forms')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='苏玄', main_image='https://example.test/base.png')
    young = await AssetVariant.create(asset=asset, name='少年', images=['https://example.test/young.png'])
    baby = await AssetVariant.create(asset=asset, name='婴儿', images=['https://example.test/baby.png'])
    selected = normalize_selected_variant_ids({str(asset.id): [None, young.id, baby.id, young.id]})
    assert selected == {asset.id: [None, young.id, baby.id]}
    subjects = await resolve_assets('@{苏玄}同框', novel.id, selected_asset_ids=[asset.id], selected_variant_ids=selected)
    assert [subject['name'] for subject in subjects] == ['苏玄', '苏玄#少年', '苏玄#婴儿']
    assert [subject['images'] for subject in subjects] == [[asset.main_image], young.images, baby.images]
    from services.video.content import process_subject_prompt
    prepared, images = process_subject_prompt('@{苏玄}与@{苏玄#少年}、@{苏玄#婴儿}同框', subjects, 9)
    assert prepared == '[图1]与[图2]、[图3]同框'
    assert images == [asset.main_image, *young.images, *baby.images]
    subjects = await resolve_assets('@{苏玄#婴儿}抬头', novel.id, selected_asset_ids=[asset.id], selected_variant_ids=selected, include_selected=True)
    assert [subject['name'] for subject in subjects] == ['苏玄#婴儿', '苏玄', '苏玄#少年']


@pytest.mark.asyncio
async def test_one_shot_can_reference_base_and_multiple_variants_without_collapsing_identity():
    novel = await Novel.create(name='同镜多形态')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='苏玄', main_image='https://example.test/base.png')
    young = await AssetVariant.create(asset=asset, name='少年', images=['https://example.test/young.png'], chapter_numbers=[1])
    adult = await AssetVariant.create(asset=asset, name='成年', images=['https://example.test/adult.png'], chapter_numbers=[1])
    subjects = await resolve_assets('@{苏玄}与@{苏玄#少年}、@{苏玄#成年}同框，@{苏玄#少年}抬头。', novel.id,
        chapter_number=1, selected_asset_ids=[asset.id], selected_variant_ids={asset.id: adult.id})
    assert [subject['name'] for subject in subjects] == ['苏玄', '苏玄#少年', '苏玄#成年']
    assert [subject['images'] for subject in subjects] == [[asset.main_image], list(young.images), list(adult.images)]


@pytest.mark.asyncio
async def test_multiple_referenced_variants_keep_empty_variant_empty():
    novel = await Novel.create(name='空形态不串图')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='苏玄', main_image='https://example.test/base.png')
    await AssetVariant.create(asset=asset, name='待生成', images=[])
    subjects = await resolve_assets('@{苏玄}与@{苏玄#待生成}', novel.id, selected_asset_ids=[asset.id])
    assert len(subjects) == 2
    assert subjects[1]['images'] == []


@pytest.mark.asyncio
async def test_解析单个资产引用():
    """@张三 解析为一个 subject。"""
    novel = await Novel.create(name="Resolver Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
    )

    subjects = await resolve_assets("@张三 在大殿中行走", novel.id)
    assert len(subjects) == 1
    assert subjects[0]["name"] == "张三"
    print(f"    单个资产引用: {subjects[0]['name']}")


@pytest.mark.asyncio
async def test_解析多个资产引用():
    """@张三 和 @李四 解析为两个 subject。"""
    novel = await Novel.create(name="Multi Resolver Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
    )
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李四",
    )

    subjects = await resolve_assets("@张三 和 @李四 在大殿中行走", novel.id)
    assert len(subjects) == 2
    names = {s["name"] for s in subjects}
    assert "张三" in names
    assert "李四" in names
    print(f"    多个资产引用: {names}")


@pytest.mark.asyncio
async def test_通过别名解析资产():
    """@小张 通过 aliases 匹配到 张三。"""
    novel = await Novel.create(name="Alias Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
        aliases=["小张", "张大侠"],
    )

    subjects = await resolve_assets("@小张 在大殿中行走", novel.id)
    assert len(subjects) == 1
    assert subjects[0]["name"] == "张三"
    print(f"    别名解析: @小张 -> {subjects[0]['name']}")


@pytest.mark.asyncio
async def test_解析后面紧接中文动作的旧格式资产引用():
    novel = await Novel.create(name="Attached Mention Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="羽宁",
        main_image="https://example.com/yuning.png",
    )

    subjects = await resolve_assets("走出单元楼。@羽宁沿着步道走。", novel.id)

    assert len(subjects) == 1
    assert subjects[0]["name"] == "羽宁"
    assert subjects[0]["images"] == ["https://example.com/yuning.png"]


@pytest.mark.asyncio
async def test_无引用返回空列表():
    """prompt 不含 @ 时返回空。"""
    novel = await Novel.create(name="Empty Novel", author="Author")
    subjects = await resolve_assets("在大殿中行走", novel.id)
    assert subjects == []
    print(f"    无引用: subjects={subjects}")


@pytest.mark.asyncio
async def test_未匹配资产被忽略():
    """@不存在 不在数据库中，被忽略。"""
    novel = await Novel.create(name="No Match Novel", author="Author")
    subjects = await resolve_assets("@不存在的角色 在大殿", novel.id)
    assert subjects == []
    print(f"    未匹配: subjects={subjects}")


@pytest.mark.asyncio
async def test_重复引用不重复():
    """同一个 @张三 出现两次只产生一个 subject。"""
    novel = await Novel.create(name="Dedup Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
    )

    subjects = await resolve_assets("@张三 走到 @张三 面前", novel.id)
    assert len(subjects) == 1
    print(f"    去重: subjects count={len(subjects)}")


@pytest.mark.asyncio
async def test_通过形态名称选择资产多图():
    novel = await Novel.create(name="Variant Resolver Novel", author="Author")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李火旺",
        main_image="https://example.com/base.png",
    )
    await AssetVariant.create(
        asset=asset,
        name="红衣变装",
        description="红色道袍造型",
        images=[
            "https://example.com/red-front.png",
            "https://example.com/red-side.png",
        ],
    )

    subjects = await resolve_assets("@{李火旺#红衣变装} 进入大殿", novel.id)

    assert subjects == [{
        "name": "李火旺#红衣变装",
        "variant_name": "红衣变装",
        "images": [
            "https://example.com/red-front.png",
            "https://example.com/red-side.png",
        ],
        "description": "红色道袍造型",
    }]


@pytest.mark.asyncio
async def test_按章节自动采用资产升级形态():
    novel = await Novel.create(name="Chapter Variant Novel", author="Author")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.scene.value,
        canonical_name="白玉京",
        main_image="https://example.com/base.png",
    )
    await AssetVariant.create(
        asset=asset,
        name="战后废墟",
        description="坍塌后的白玉京",
        chapter_numbers=[205],
        images=["https://example.com/ruin.png"],
    )

    subjects = await resolve_assets("@白玉京", novel.id, chapter_number=205)

    assert subjects[0]["name"] == "白玉京"
    assert subjects[0]["variant_name"] == "战后废墟"
    assert subjects[0]["images"] == ["https://example.com/ruin.png"]


@pytest.mark.asyncio
async def test_分镜显式选择的资产形态优先于章节默认形态():
    novel = await Novel.create(name="Explicit Variant Novel", author="Author")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="艾伦",
        main_image="https://example.com/base.png",
    )
    chapter_variant = await AssetVariant.create(
        asset=asset,
        name="冬季披风",
        chapter_numbers=[5],
        images=["https://example.com/winter.png"],
    )
    selected_variant = await AssetVariant.create(
        asset=asset,
        name="负伤便装",
        images=["https://example.com/injured.png"],
    )

    subjects = await resolve_assets(
        "@艾伦 穿过街道",
        novel.id,
        chapter_number=5,
        selected_asset_ids=[asset.id],
        selected_variant_ids={asset.id: selected_variant.id},
    )

    assert chapter_variant.id != selected_variant.id
    assert subjects[0]["variant_name"] == "负伤便装"
    assert subjects[0]["images"] == ["https://example.com/injured.png"]


@pytest.mark.asyncio
async def test_分镜绑定但提示词未引用的资产不会作为参考素材():
    novel = await Novel.create(name="Bound Asset Novel", author="Author")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="长剑",
        main_image="https://example.com/sword.png",
    )

    subjects = await resolve_assets(
        "雨夜中的决斗",
        novel.id,
        selected_asset_ids=[asset.id],
        selected_variant_ids={asset.id: None},
    )

    assert subjects == []


@pytest.mark.asyncio
async def test_提示词引用未绑定到分镜的资产不会越权提交():
    novel = await Novel.create(name="Unbound Asset Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="路人",
        main_image="https://example.com/person.png",
    )

    subjects = await resolve_assets("@路人 走入画面", novel.id, selected_asset_ids=[])

    assert subjects == []


def test_标准化分镜资产形态映射():
    assert normalize_selected_variant_ids({"1": 11, 2: None, "bad": 3, "4": -1}) == {
        1: 11,
        2: None,
    }


@pytest.mark.asyncio
async def test_多图资产默认只采用当前主图():
    novel = await Novel.create(name="Primary Image Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="女主",
        main_image="https://example.com/main.png",
        angle_image_1="https://example.com/side.png",
        metadata={
            "image_gallery": [
                "https://example.com/main.png",
                "https://example.com/side.png",
                "https://example.com/back.png",
            ],
        },
    )

    subjects = await resolve_assets("@女主 走入画面", novel.id)

    assert subjects[0]["images"] == ["https://example.com/main.png"]


@pytest.mark.asyncio
async def test_多图资产采用显式选择的图片():
    novel = await Novel.create(name="Selected Images Novel", author="Author")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.product.value,
        canonical_name="面膜",
        main_image="https://example.com/front.png",
        angle_image_1="https://example.com/side.png",
        metadata={
            "image_gallery": [
                "https://example.com/front.png",
                "https://example.com/side.png",
                "https://example.com/back.png",
            ],
            "selected_image_urls": [
                "https://example.com/side.png",
                "https://example.com/back.png",
            ],
        },
    )

    subjects = await resolve_assets("@面膜 产品特写", novel.id)

    assert subjects[0]["images"] == [
        "https://example.com/side.png",
        "https://example.com/back.png",
    ]


def test_mention正则匹配():
    """验证 MENTION_PATTERN 能匹配中英文。"""
    text = "@张三 和 @Alice 在 @大殿 里"
    matches = [braced or plain for braced, plain in MENTION_PATTERN.findall(text)]
    assert "张三" in matches
    assert "Alice" in matches
    assert "大殿" in matches
    print(f"    正则匹配: {matches}")


def test_seedance_传递资产显式选择的多张图片():
    prompt, images = SeedanceGenerator._process_prompt(
        "@面膜 产品特写",
        [{
            "name": "面膜",
            "images": [
                "https://example.com/front.png",
                "https://example.com/side.png",
            ],
            "description": "白色面膜包装",
        }],
    )

    assert prompt == "[图1] 产品特写"
    assert images == [
        "https://example.com/front.png",
        "https://example.com/side.png",
    ]


@pytest.mark.asyncio
async def test_未绑定同名道具或别名碰撞不得遮蔽分镜已绑定角色与音色(monkeypatch):
    from models.audio_reference import AudioReference
    from models.chapter import Chapter
    from models.scene import Scene
    from services.video.capabilities import capabilities_for
    from services.video.voice_references import resolve_voice_references

    novel = await Novel.create(name="同名跨类型资产遮蔽回归")
    chapter = await Chapter.create(novel=novel, number=23, name="第23集", content="")
    voices = [
        await AudioReference.create(
            nickname=f"音色{i}",
            gender="male",
            audio_url=f"https://cdn.example.com/v{i}.wav",
            avatar_url="",
            asset_id=f"shadow-v{i}",
        )
        for i in range(1, 5)
    ]
    names = ["林砚", "苏萤", "老周", "阿豆"]
    characters = []
    for idx, name in enumerate(names):
        characters.append(
            await Asset.create(
                novel=novel,
                asset_type=AssetTypeEnum.person.value,
                canonical_name=name,
                main_image=f"https://example.com/char-{idx}.png",
                metadata={"voice_reference_id": voices[idx].id},
            )
        )
    # 模拟后续集误建的同名道具（未绑定到当前分镜），以及包含其他资产标准名作为别名的场景
    unbound_prop_1 = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="林砚",
        main_image="https://example.com/prop-linyan.png",
    )
    unbound_prop_4 = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="阿豆",
        main_image="https://example.com/prop-adou.png",
    )
    alias_collider = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.scene.value,
        canonical_name="外院",
        aliases=["老周"],
        main_image="https://example.com/yard.png",
    )

    prompt = (
        "角色音色参考：\n"
        "@音频1 对应角色 @{林砚}\n"
        "@音频2 对应角色 @{苏萤}\n"
        "@音频3 对应角色 @{老周}\n"
        "@音频4 对应角色 @{阿豆}\n"
        "画面：@{林砚}、@{苏萤}、@老周 与 @{阿豆} 站在院中。"
    )
    scene = await Scene.create(chapter=chapter, sequence=1, prompt=prompt, duration=10)
    await scene.assets.add(*characters)

    # 强制模拟 PostgreSQL 无序扫描把未绑定同名道具排在已绑定角色前面
    original_filter = Asset.filter

    def reversed_heap_scan(*args, **kwargs):
        qs = original_filter(*args, **kwargs)
        if kwargs.get("novel_id") == novel.id and len(kwargs) == 1:
            class _UnorderedProxy:
                def order_by(self, *order_args):
                    return qs.order_by(*order_args)

                def prefetch_related(self, *pref_args):
                    return qs.order_by("-id").prefetch_related(*pref_args)
            return _UnorderedProxy()
        return qs

    monkeypatch.setattr(Asset, "filter", reversed_heap_scan)

    bound_ids = [c.id for c in characters]
    assert unbound_prop_1.id not in bound_ids and unbound_prop_4.id not in bound_ids and alias_collider.id not in bound_ids
    subjects = await resolve_assets(
        prompt,
        novel.id,
        chapter_number=23,
        selected_asset_ids=bound_ids,
        selected_variant_ids={cid: None for cid in bound_ids},
    )
    assert [s["name"] for s in subjects] == ["林砚", "苏萤", "老周", "阿豆"]
    assert [s["images"] for s in subjects] == [[f"https://example.com/char-{i}.png"] for i in range(4)]

    resolved_voices = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=subjects,
        capabilities=capabilities_for("happywan"),
    )
    assert len(resolved_voices) == 4
    assert [v.subjects for v in resolved_voices] == [("林砚",), ("苏萤",), ("老周",), ("阿豆",)]

    # 即便同一分镜同时勾选了角色“林砚”与同名道具“林砚”，两者参考图都保留，且角色音色不被同名道具覆盖
    await scene.assets.add(unbound_prop_1)
    both_bound_ids = [*bound_ids, unbound_prop_1.id]
    both_subjects = await resolve_assets(
        prompt,
        novel.id,
        chapter_number=23,
        selected_asset_ids=both_bound_ids,
        selected_variant_ids={cid: None for cid in both_bound_ids},
    )
    assert [s["images"] for s in both_subjects] == [
        ["https://example.com/char-0.png"],
        ["https://example.com/prop-linyan.png"],
        ["https://example.com/char-1.png"],
        ["https://example.com/char-2.png"],
        ["https://example.com/char-3.png"],
    ]
    both_voices = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=both_subjects,
        capabilities=capabilities_for("happywan"),
    )
    assert len(both_voices) == 4
    assert [v.subjects for v in both_voices] == [("林砚",), ("苏萤",), ("老周",), ("阿豆",)]

    from services.video.content import process_subject_prompt

    dual_section_prompt = (
        "【人物】\n<林砚>对应 @{林砚}，只采用外貌。\n"
        "【道具】\n<林砚>对应 @{林砚}，只采用器物外形。\n"
        "### 画面描写\n@{林砚} 手持同名法器，@{苏萤} 在旁观察。"
    )
    rendered_prompt, ref_images = process_subject_prompt(dual_section_prompt, both_subjects, max_ref_images=10)
    assert ref_images[:3] == [
        "https://example.com/char-0.png",
        "https://example.com/prop-linyan.png",
        "https://example.com/char-1.png",
    ]
    assert "【人物】\n<林砚>对应 [图1]" in rendered_prompt
    assert "【道具】\n<林砚>对应 [图2]" in rendered_prompt
    assert "### 画面描写\n[图1] 手持同名法器，[图3] 在旁观察。" in rendered_prompt

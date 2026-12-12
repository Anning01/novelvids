from unittest.mock import AsyncMock, patch

import pytest
from tortoise import Tortoise

from models.asset import Asset
from models.novel import Novel
from services.creation_objects import CreationObjects, project_write
from services.extraction.extractor import (
    AssetExtractionResult,
    Item,
    Person,
    Scene,
)
from services.extraction.persistence import AssetUpsertService
from utils.enums import AssetTypeEnum


PERSON_TRAITS = """时代基底: modern
国家/朝代: China
人种: Chinese
类型基底: realistic
脸型: oval face, calm dark eyes
发型: short black hair
耳饰: does not wear earrings
身材: medium height, lean build
头身比: realistic seven-and-a-half-head proportion
上身着装: charcoal cotton jacket
下身着装: straight black trousers
鞋子: brown leather shoes
性别: male
年龄: young adult"""

UPDATED_PERSON_TRAITS = """时代基底: modern
国家/朝代: China
人种: Chinese
类型基底: realistic
脸型: angular face, focused dark eyes
发型: short black hair
耳饰: does not wear earrings
身材: tall, lean build
头身比: realistic eight-head proportion
上身着装: navy cotton jacket
下身着装: straight black trousers
鞋子: black leather shoes
性别: male
年龄: young adult"""

GROUP_TRAITS = """人物特征: a disciplined office team
年龄段: adults from 25 to 45 years old
性别: mixed genders
种族: Chinese
人数规模: twelve people
身材: varied realistic builds
脸型: varied adult facial structures
眉毛: naturally varied dark eyebrows
眼镜: several people wear glasses
鼻子: naturally varied nose shapes
嘴唇: naturally varied lip shapes
皮肤: natural East Asian skin tones
特殊标记: no shared special marking
发型: varied professional hairstyles
服饰和道具: coordinated modern business clothing"""


def _person_traits(*, gender: str, age: str) -> str:
    return PERSON_TRAITS.replace("性别: male", f"性别: {gender}").replace(
        "年龄: young adult",
        f"年龄: {age}",
    )


def _person(
    *,
    name: str = "宫平",
    aliases: list[str] | None = None,
    description: str = "本章明确出现的人物",
    base_traits: str = PERSON_TRAITS,
) -> Person:
    return Person(
        name=name,
        aliases=aliases or [],
        description=description,
        base_traits=base_traits,
    )


def _result(
    *,
    persons: list[Person] | None = None,
    scenes: list[Scene] | None = None,
    items: list[Item] | None = None,
) -> AssetExtractionResult:
    return AssetExtractionResult(
        persons=persons or [],
        scenes=scenes or [],
        items=items or [],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("matching_people", [0, 2])
async def test_removed_prop_conflict_is_preserved_without_a_unique_local_character(matching_people):
    novel = await Novel.create(name="已移除的道具")
    other = await Novel.create(name="另一作品")
    name = "纸鸢"
    await Asset.create(novel=other, asset_type=AssetTypeEnum.person.value, canonical_name=name)
    for index in range(matching_people):
        await Asset.create(novel=novel, asset_type=AssetTypeEnum.person.value,
            canonical_name=f"人物{index + 1}", aliases=[name])
    prop = await Asset.create(novel=novel, asset_type=AssetTypeEnum.item.value, canonical_name=name)
    async with project_write(novel.id):
        await CreationObjects(novel.id).archive("asset", prop.id)

    with pytest.raises(ValueError, match="已移除的同名设定（纸鸢）"):
        await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=3,
            result=_result(items=[Item(name=name, base_traits="纸制风筝")]))

    assert await Asset.with_deleted().filter(id=prop.id, deleted_at__not_isnull=True).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gender_value", "age_value", "expected_gender", "expected_age"),
    [
        ("女性", "19岁", "女", "青年"),
        ("女", "二十三四岁", "女", "青年"),
        ("male", "middle-aged", "男", "中年"),
        ("男", "二十四五岁", "男", "青年"),
        ("woman", "32-year-old", "女", "青年"),
        ("男性", "七十多岁", "男", "老年"),
    ],
)
async def test_人物提取结果自动归一化性别和年龄元数据(
    gender_value,
    age_value,
    expected_gender,
    expected_age,
):
    novel = await Novel.create(name="人物元数据归一化")

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=_result(
            persons=[
                _person(
                    base_traits=_person_traits(
                        gender=gender_value,
                        age=age_value,
                    )
                )
            ]
        ),
    )

    person = await Asset.get(novel=novel, canonical_name="宫平")
    assert person.metadata["gender"] == expected_gender
    assert person.metadata["age_group"] == expected_age


@pytest.mark.asyncio
async def test_动物和群像不会被误写为单个人类字段():
    novel = await Novel.create(name="人物形态元数据")

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=_result(
            persons=[
                Person(
                    name="小白",
                    label="动物",
                    base_traits=_person_traits(gender="female", age="child"),
                ),
                Person(
                    name="物业团队",
                    label="群像",
                    base_traits=GROUP_TRAITS,
                ),
            ]
        ),
    )

    animal = await Asset.get(novel=novel, canonical_name="小白")
    group = await Asset.get(novel=novel, canonical_name="物业团队")
    assert animal.metadata["gender"] == "其他（动物）"
    assert animal.metadata["age_group"] == "儿童"
    assert group.metadata == {"reference_layout": "group_portrait"}


@pytest.mark.asyncio
async def test_较早章节重跑不会回滚人物归一化元数据():
    novel = await Novel.create(name="人物元数据防回滚")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        base_traits=_person_traits(gender="female", age="middle-aged"),
        metadata={"gender": "女", "age_group": "中年"},
        source_chapters=[8],
        last_updated_chapter=8,
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=_result(
            persons=[
                _person(
                    base_traits=_person_traits(gender="male", age="young adult")
                )
            ]
        ),
    )
    await existing.refresh_from_db()

    assert existing.metadata["gender"] == "女"
    assert existing.metadata["age_group"] == "中年"


@pytest.mark.asyncio
async def test_保存结果返回三类资产摘要():
    novel = await Novel.create(name="事务保存小说")
    await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        aliases=["宫先生"],
        description="旧描述",
        base_traits=PERSON_TRAITS,
        source_chapters=[1],
        last_updated_chapter=1,
    )
    result = _result(
        persons=[_person(aliases=["宫先生"])],
        scenes=[
            Scene(
                name="办公室",
                aliases=[],
                description="公司办公室",
                base_traits="modern office, fluorescent ceiling lights",
            )
        ],
        items=[
            Item(
                name="黑色自行车",
                aliases=[],
                description="宫平的通勤工具",
                base_traits="black steel commuter bicycle",
            )
        ],
    )

    summary = await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=result,
    )

    assert summary == {
        "persons": [{"name": "宫平", "action": "updated"}],
        "scenes": [{"name": "办公室", "action": "created"}],
        "items": [{"name": "黑色自行车", "action": "created"}],
    }


@pytest.mark.asyncio
async def test_增量提取_合并别名和章节():
    novel = await Novel.create(name="章节合并小说")
    service = AssetUpsertService()

    await service.save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=_result(persons=[_person(aliases=["宫先生"])]),
    )
    summary = await service.save_result(
        novel_id=novel.id,
        chapter_number=2,
        result=_result(persons=[_person(aliases=["小宫"])]),
    )

    assert summary["persons"] == [{"name": "宫平", "action": "updated"}]
    persons = await Asset.filter(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
    )
    assert len(persons) == 1
    assert persons[0].source_chapters == [1, 2]
    assert persons[0].last_updated_chapter == 2
    assert persons[0].aliases == ["宫先生", "小宫"]


@pytest.mark.asyncio
async def test_增量提取_宽容规范化历史来源章节():
    novel = await Novel.create(name="历史来源章节小说")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        source_chapters=["9", 2, None, "bad"],
        last_updated_chapter=2,
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=3,
        result=_result(persons=[_person()]),
    )
    await existing.refresh_from_db()

    assert existing.source_chapters == [2, 3, 9]


@pytest.mark.asyncio
async def test_增量提取_伪章节不会持久化():
    novel = await Novel.create(name="伪章节清理小说")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        source_chapters=[
            True,
            False,
            2.9,
            float("nan"),
            float("inf"),
            float("-inf"),
            4.0,
            "5",
            "6.0",
        ],
        last_updated_chapter=5,
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=7,
        result=_result(persons=[_person()]),
    )
    await existing.refresh_from_db()

    assert existing.source_chapters == [4, 5, 7]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored_json",
    ['"10"', "10"],
    ids=["string-scalar", "number-scalar"],
)
async def test_增量提取_真实ORM标量来源章节按单值合并(stored_json):
    novel = await Novel.create(name=f"ORM 标量来源章节-{stored_json}")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        source_chapters=[],
        last_updated_chapter=2,
    )
    connection = Tortoise.get_connection("default")
    await connection.execute_query(
        'UPDATE "assets" SET "source_chapters" = ? WHERE "id" = ?',
        [stored_json, existing.id],
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=3,
        result=_result(persons=[_person()]),
    )
    await existing.refresh_from_db()

    assert existing.source_chapters == [3, 10]
    assert 0 not in existing.source_chapters
    assert 1 not in existing.source_chapters


@pytest.mark.asyncio
async def test_增量提取_同一章节重复提取不重复追加():
    novel = await Novel.create(name="重复提取小说")
    service = AssetUpsertService()
    result = _result(persons=[_person()])

    await service.save_result(novel_id=novel.id, chapter_number=1, result=result)
    await service.save_result(novel_id=novel.id, chapter_number=1, result=result)

    person = await Asset.get(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
    )
    assert person.source_chapters == [1]


@pytest.mark.asyncio
async def test_增量提取_别名命中且空字段不覆盖旧资料():
    novel = await Novel.create(name="别名合并小说")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李火旺",
        aliases=["红中"],
        description="保留的旧描述",
        base_traits="保留的旧视觉资料",
        main_image="/media/li-huowang.png",
        source_chapters=[1],
        last_updated_chapter=1,
    )

    summary = await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=9,
        result=_result(
            persons=[
                _person(
                    name="红中",
                    aliases=["李兄"],
                    description="",
                    base_traits="",
                )
            ]
        ),
    )
    await existing.refresh_from_db()

    assert summary["persons"] == [{"name": "红中", "action": "updated"}]
    assert await Asset.filter(novel=novel).count() == 1
    assert existing.description == "保留的旧描述"
    assert existing.base_traits == "保留的旧视觉资料"
    assert existing.main_image == "/media/li-huowang.png"
    assert existing.source_chapters == [1, 9]
    assert set(existing.aliases) == {"红中", "李兄"}


@pytest.mark.asyncio
async def test_增量提取_较早章节重跑不会回滚较新资料():
    novel = await Novel.create(name="状态机防回滚")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="桃木牌",
        aliases=["洞窟铭牌"],
        description="第八十八章确认的完整新资料",
        base_traits="完整的新形态",
        source_chapters=[88],
        last_updated_chapter=88,
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=1,
        result=_result(
            items=[
                Item(
                    name="洞窟铭牌",
                    aliases=[],
                    description="第一章的早期旧资料",
                    base_traits="旧形态",
                )
            ]
        ),
    )
    await existing.refresh_from_db()

    assert existing.description == "第八十八章确认的完整新资料"
    assert existing.base_traits == "完整的新形态"
    assert existing.source_chapters == [1, 88]
    assert existing.last_updated_chapter == 88


@pytest.mark.asyncio
async def test_正式提取覆盖项目分析的临时人物描述():
    novel = await Novel.create(name="临时视觉资料升级")
    existing = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="云薇子",
        aliases=[],
        description="项目分析生成的人物小传",
        base_traits="气质优雅的年轻女性，长发飘飘，常穿素雅连衣裙。",
        source_chapters=[236, 239, 240],
        last_updated_chapter=240,
        metadata={
            "role": "关键人物",
            "analysis_source": "project_analysis",
        },
    )

    await AssetUpsertService().save_result(
        novel_id=novel.id,
        chapter_number=236,
        result=_result(
            persons=[
                _person(
                    name="云薇子",
                    description="本章明确出现的人物",
                    base_traits=UPDATED_PERSON_TRAITS,
                )
            ]
        ),
    )
    await existing.refresh_from_db()

    assert existing.base_traits == UPDATED_PERSON_TRAITS
    assert existing.description == "本章明确出现的人物"
    assert existing.last_updated_chapter == 236
    assert existing.metadata["role"] == "关键人物"
    assert existing.metadata["reference_layout"] == "character_turnaround"
    assert "analysis_source" not in existing.metadata


@pytest.mark.asyncio
async def test_增量提取_合并别名去重():
    novel = await Novel.create(name="别名去重小说")
    service = AssetUpsertService()
    result = _result(persons=[_person(aliases=["宫先生", "宫先生"])])

    await service.save_result(novel_id=novel.id, chapter_number=1, result=result)
    await service.save_result(novel_id=novel.id, chapter_number=2, result=result)

    person = await Asset.get(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
    )
    assert person.aliases == ["宫先生"]


@pytest.mark.asyncio
async def test_后续分类保存失败时回滚先前分类更新():
    novel = await Novel.create(name="事务回滚小说")
    original = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="宫平",
        aliases=["宫先生"],
        description="事务前描述",
        base_traits=PERSON_TRAITS,
        source_chapters=[7],
        last_updated_chapter=7,
    )
    original_count = await Asset.filter(novel=novel).count()
    original_traits = original.base_traits
    original_source_chapters = list(original.source_chapters)
    result = _result(
        persons=[
            _person(
                aliases=["小宫"],
                description="事务中更新",
                base_traits=UPDATED_PERSON_TRAITS,
            )
        ],
        scenes=[
            Scene(
                name="办公室",
                aliases=[],
                description="触发创建失败",
                base_traits="modern office",
            )
        ],
    )
    service = AssetUpsertService()

    with patch(
        "services.extraction.persistence.Asset.create",
        new=AsyncMock(side_effect=RuntimeError("forced save failure")),
    ):
        with pytest.raises(RuntimeError, match="forced save failure"):
            await service.save_result(
                novel_id=novel.id,
                chapter_number=9,
                result=result,
            )

    assert await Asset.filter(novel=novel).count() == original_count
    await original.refresh_from_db()
    assert original.description == "事务前描述"
    assert original.base_traits == original_traits
    assert original.source_chapters == original_source_chapters
    assert original.last_updated_chapter == 7


@pytest.mark.asyncio
async def test_shared_relationship_alias_does_not_merge_master_into_disciple():
    novel = await Novel.create(name="Shared title identities")
    disciple = await Asset.create(novel=novel, asset_type=1, canonical_name="苏玄",
        aliases=["师父", "无极宗第七十二代宗主"], description="十六岁少年",
        base_traits="少年形象", source_chapters=[1, 2], last_updated_chapter=2,
        metadata={"analysis_source": "project_analysis", "voice_reference_id": 73},
        main_image="/media/disciple.png")
    summary = await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=1,
        result=_result(persons=[_person(name="赵无垢", aliases=["师父", "老头儿", "无极宗第七十一代宗主"],
            description="六十四岁师父，在回忆中抱回婴儿并教他识字", base_traits="六十四岁老者形象")]))
    await disciple.refresh_from_db()
    master = await Asset.get(novel=novel, canonical_name="赵无垢")
    assert summary["persons"] == [{"name": "赵无垢", "action": "created"}]
    assert master.id != disciple.id
    assert master.base_traits == "六十四岁老者形象"
    assert disciple.base_traits == "少年形象"
    assert disciple.description == "十六岁少年"
    assert disciple.aliases == ["师父", "无极宗第七十二代宗主"]
    assert disciple.metadata["voice_reference_id"] == 73
    assert disciple.main_image == "/media/disciple.png"


@pytest.mark.asyncio
async def test_canonical_name_wins_over_another_assets_polluted_alias():
    novel = await Novel.create(name="Exact name precedence")
    first = await Asset.create(novel=novel, asset_type=1, canonical_name="苏玄",
        aliases=["师父", "赵无垢"], base_traits="少年形象")
    master = await Asset.create(novel=novel, asset_type=1, canonical_name="赵无垢",
        aliases=["师父"], base_traits="原师父形象")
    await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=1,
        result=_result(persons=[_person(name="赵无垢", aliases=["师父"], base_traits="更新师父形象")]))
    await first.refresh_from_db()
    await master.refresh_from_db()
    assert first.base_traits == "少年形象"
    assert master.base_traits == "原师父形象"
    assert master.source_chapters == [1]
    assert await Asset.filter(novel=novel, asset_type=1).count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse_order", [False, True])
async def test_repeated_extraction_keeps_named_people_with_shared_titles_separate(reverse_order):
    novel = await Novel.create(name="Repeated identities")
    persons = [_person(name="苏玄", aliases=["师父"], base_traits="少年形象"),
        _person(name="赵无垢", aliases=["师父", "老头儿"], base_traits="老者形象")]
    if reverse_order:
        persons.reverse()
    service = AssetUpsertService()
    for _ in range(2):
        await service.save_result(novel_id=novel.id, chapter_number=1, result=_result(persons=persons))
    saved = await Asset.filter(novel=novel).order_by("canonical_name")
    assert {a.canonical_name: a.base_traits for a in saved} == {"苏玄": "少年形象", "赵无垢": "老者形象"}
    assert all(a.source_chapters == [1] for a in saved)


@pytest.mark.asyncio
async def test_name_alias_match_reuses_identity_without_using_alias_to_alias_overlap():
    novel = await Novel.create(name="Renamed identity")
    existing = await Asset.create(novel=novel, asset_type=1, canonical_name="宫平", aliases=["小宫"], base_traits="旧形象")
    await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=2,
        result=_result(persons=[_person(name="宫先生", aliases=["宫平"], base_traits="新形象")]))
    await existing.refresh_from_db()
    assert existing.canonical_name == "宫平"
    assert existing.base_traits == "旧形象"
    assert existing.aliases == ["小宫", "宫先生", "宫平"]
    assert existing.source_chapters == [2]
    assert await Asset.filter(novel=novel).count() == 1


@pytest.mark.asyncio
async def test_ambiguous_name_alias_rejects_the_entire_result_without_overwriting_anyone():
    novel = await Novel.create(name="Ambiguous identities")
    people = [await Asset.create(novel=novel, asset_type=1, canonical_name=name,
        aliases=["师父"], base_traits=name) for name in ("苏玄", "赵无垢")]
    with pytest.raises(ValueError, match="资产名称匹配到多个对象"):
        await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=2,
            result=_result(persons=[_person(name="苏玄", base_traits="应回滚的修改"),
                _person(name="师父", base_traits="无法确定属于谁")]))
    for person in people:
        await person.refresh_from_db()
        assert person.base_traits == person.canonical_name
    assert await Asset.filter(novel=novel).count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse_order", [False, True])
async def test_distinct_canonical_names_in_one_response_resist_old_polluted_aliases(reverse_order):
    novel = await Novel.create(name="Explicit response identities")
    await Asset.create(novel=novel, asset_type=1, canonical_name="苏玄", aliases=["赵无垢"], base_traits="少年形象")
    persons = [_person(name="苏玄", base_traits="少年形象"), _person(name="赵无垢", base_traits="老者形象")]
    if reverse_order:
        persons.reverse()
    await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=1, result=_result(persons=persons))
    assert {a.canonical_name: a.base_traits for a in await Asset.filter(novel=novel)} == {"苏玄": "少年形象", "赵无垢": "老者形象"}


@pytest.mark.asyncio
@pytest.mark.parametrize("asset_type,result_key,model", [(2, "scenes", Scene), (3, "items", Item)])
async def test_shared_scene_or_prop_alias_does_not_collapse_different_named_assets(asset_type, result_key, model):
    novel = await Novel.create(name="Shared object labels")
    existing = await Asset.create(novel=novel, asset_type=asset_type, canonical_name="东门", aliases=["入口"], base_traits="东门原貌")
    result = _result(**{result_key: [model(name="西门", aliases=["入口"], base_traits="西门原貌")]})
    await AssetUpsertService().save_result(novel_id=novel.id, chapter_number=1, result=result)
    await existing.refresh_from_db()
    assert existing.base_traits == "东门原貌"
    assert await Asset.filter(novel=novel, asset_type=asset_type).count() == 2

import pytest
from httpx import AsyncClient
from models.novel import Novel
from models.asset import Asset
from models.ai_task import AiTask
from models.chapter import Chapter
from models.config import GeneralConfig
from utils.enums import AiTaskTypeEnum, AssetTypeEnum, TaskStatusEnum


@pytest.mark.asyncio
async def test_api_create_asset(client: AsyncClient):
    """创建资产。"""
    novel = await Novel.create(name="Asset Novel", author="Author")
    payload = {
        "asset_type": AssetTypeEnum.person.value,
        "novel_id": novel.id,
        "canonical_name": "张三",
        "aliases": ["小张", "张哥"],
        "description": "主角，性格沉稳",
        "base_traits": "young man, calm expression",
    }
    response = await client.post("/api/asset", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["canonical_name"] == "张三"
    assert data["asset_type"] == AssetTypeEnum.person.value


@pytest.mark.asyncio
async def test_repeated_asset_paste_numbers_copies_within_project(client: AsyncClient):
    novel = await Novel.create(name="Copies", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="当前章", content="")
    name = "长" * 96 + "（副本）"
    payload = {"novel_id": novel.id, "chapter_id": chapter.id, "asset_type": 1,
               "canonical_name": name, "base_traits": "原卡提示词"}
    first = await client.post("/api/asset?number_if_taken=true", json=payload)
    second = await client.post("/api/asset?number_if_taken=true", json=payload)
    assert first.status_code == second.status_code == 200
    a, b = first.json()["data"], second.json()["data"]
    assert a["id"] != b["id"]
    assert a["canonical_name"] == name
    assert b["canonical_name"] == name[:98] + " 2"
    assert b["source_chapters"] == [1] and b["base_traits"] == "原卡提示词"
    edited = await client.patch(f"/api/asset/{b['id']}", json={"base_traits": "只改第二张"})
    assert edited.json()["data"]["base_traits"] == "只改第二张"
    original = await client.get(f"/api/asset/{a['id']}")
    assert original.json()["data"]["base_traits"] == "原卡提示词"
    assert (await client.post("/api/asset", json=payload)).json()["code"] == 409
    archived = await client.post(f"/api/asset/{b['id']}/archive")
    assert archived.json()["code"] == 0
    canvas_url = f"/api/workbench/bootstrap?novel_id={novel.id}&chapter_id={chapter.id}"
    canvas = await client.get(canvas_url)
    assert [item["id"] for item in canvas.json()["data"]["assets"]] == [a["id"]]
    restored = await client.post(f"/api/asset/{b['id']}/restore")
    assert restored.json()["data"]["id"] == b["id"]
    assert restored.json()["data"]["base_traits"] == "只改第二张"
    canvas = await client.get(canvas_url)
    assert [item["id"] for item in canvas.json()["data"]["assets"]] == [a["id"], b["id"]]



@pytest.mark.asyncio
async def test_api_create_product_asset(client: AsyncClient):
    """商品资产使用稳定的扩展枚举值。"""
    novel = await Novel.create(name="Product Asset Novel", author="Author")

    response = await client.post(
        "/api/asset",
        json={
            "novel_id": novel.id,
            "asset_type": 4,
            "canonical_name": "示例商品",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["asset_type"] == 4


@pytest.mark.asyncio
async def test_api_get_asset_list(client: AsyncClient):
    """获取资产列表。"""
    novel = await Novel.create(name="List Asset Novel", author="Author")
    await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="人物A",
    )
    await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.scene.value,
        canonical_name="场景A",
    )

    response = await client.get("/api/asset")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["pagination"]["total"] >= 2


@pytest.mark.asyncio
async def test_asset_list_includes_existing_variants_for_target_selection(client: AsyncClient):
    from models.asset_variant import AssetVariant

    novel = await Novel.create(name="Variant target catalog")
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name="女主")
    variant = await AssetVariant.create(asset=asset, name="雨夜风衣", base_traits="黑色短发，深灰风衣", chapter_numbers=[1])
    other = await Asset.create(novel=novel, asset_type=2, canonical_name="站台")
    response = await client.get('/api/asset', params={'novel_id': novel.id})
    assert response.json()['code'] == 0
    items = {item['id']: item for item in response.json()['data']['items']}
    assert items[asset.id]['variants'][0]['id'] == variant.id
    assert items[asset.id]['variants'][0]['asset_id'] == asset.id
    assert items[asset.id]['variants'][0]['name'] == '雨夜风衣'
    assert items[asset.id]['variants'][0]['base_traits'] == '黑色短发，深灰风衣'
    assert items[other.id]['variants'] == []


@pytest.mark.asyncio
async def test_api_get_asset_detail(client: AsyncClient):
    """获取资产详情。"""
    novel = await Novel.create(name="Detail Asset Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="宝剑",
        description="削铁如泥的宝剑",
        base_traits="a shining sword with golden handle",
    )

    response = await client.get(f"/api/asset/{asset.id}")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["id"] == asset.id
    assert data["canonical_name"] == "宝剑"


@pytest.mark.asyncio
async def test_api_get_asset_generation_history_is_scoped_and_sanitized(
    client: AsyncClient,
):
    novel = await Novel.create(name="Generation History Novel")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="历史人物",
    )
    other_asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="其他人物",
    )
    completed = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.completed.value,
        request_params={
            "asset_id": asset.id,
            "variant_id": None,
            "api_key": "secret-must-not-leak",
            "base_url": "https://private.example.test",
            "model": "image-model",
            "clarity": "2K",
            "aspect_ratio": "16:9",
            "output_format": "png",
        },
        response_data={"images": ["/media/assets/history.png"]},
    )
    failed = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.failed.value,
        request_params={"asset_id": asset.id, "variant_id": None},
        error_message="生成失败",
    )
    other_record = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.completed.value,
        request_params={"asset_id": other_asset.id},
        response_data={"images": ["/media/assets/other.png"]},
    )

    response = await client.get(f"/api/asset/{asset.id}/generation-history")

    assert response.status_code == 200, response.text
    records = response.json()["data"]
    assert len(records) == 2
    completed_record = next(record for record in records if record["id"] == str(completed.id))
    assert completed_record["images"] == ["/media/assets/history.png"]
    assert completed_record["model"] == "image-model"
    assert completed_record["clarity"] == "2K"
    assert completed_record["is_current"] is False
    assert "secret-must-not-leak" not in response.text
    assert "private.example.test" not in response.text

    restore_response = await client.post(
        f"/api/asset/{asset.id}/generation-history/{completed.id}/restore"
    )
    assert restore_response.status_code == 200, restore_response.text
    restored = restore_response.json()["data"]
    assert restored["main_image"] == "/media/assets/history.png"
    assert restored["metadata"]["restored_generation_task_id"] == str(completed.id)

    current_history_response = await client.get(
        f"/api/asset/{asset.id}/generation-history"
    )
    current_records = current_history_response.json()["data"]
    current_record = next(
        record for record in current_records if record["id"] == str(completed.id)
    )
    assert current_record["is_current"] is True

    failed_response = await client.post(
        f"/api/asset/{asset.id}/generation-history/{failed.id}/restore"
    )
    assert failed_response.json()["code"] == 400
    assert "Only successful generations" in failed_response.json()["message"]

    foreign_response = await client.post(
        f"/api/asset/{asset.id}/generation-history/{other_record.id}/restore"
    )
    assert foreign_response.json()["code"] == 404


@pytest.mark.asyncio
async def test_delete_failed_generation_removes_history_but_retains_task(client):
    novel = await Novel.create(name='删除失败记录')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='人物', main_image='/media/current.png')
    task = await AiTask.create(task_type=2, status=4, request_params={'asset_id': asset.id},
        response_data={'usage': {'tokens': 10}}, error_message='失败')
    url = f'/api/asset/{asset.id}/generation-history'
    for _ in range(2):
        response = await client.delete(f'{url}/{task.id}')
        assert response.json()['code'] == 0
    assert (await client.get(url)).json()['data'] == []
    await task.refresh_from_db()
    await asset.refresh_from_db()
    assert task.status == 4 and task.error_message == '失败'
    assert task.response_data['usage'] == {'tokens': 10}
    assert asset.main_image == '/media/current.png'


@pytest.mark.asyncio
@pytest.mark.parametrize('status,params,task_type,expected', [
    (1, {}, 2, 400), (2, {}, 2, 400), (3, {}, 2, 400), (5, {}, 2, 400), (6, {}, 2, 400),
    (4, {'asset_id': -1}, 2, 404), (4, {'variant_id': 1}, 2, 404), (4, {}, 4, 404),
])
async def test_delete_generation_rejects_other_records(client, status, params, task_type, expected):
    novel = await Novel.create(name='删除范围')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='人物')
    task = await AiTask.create(task_type=task_type, status=status, request_params={'asset_id': asset.id, **params})
    response = await client.delete(f'/api/asset/{asset.id}/generation-history/{task.id}')
    assert response.json()['code'] == expected
    await task.refresh_from_db()
    assert not (task.response_data or {}).get('generation_history_deleted')


@pytest.mark.asyncio
async def test_api_asset_generation_history_resolves_oss_object_keys(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    novel = await Novel.create(name="OSS Generation History Novel")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="OSS 历史人物",
    )
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.completed.value,
        request_params={"asset_id": asset.id, "variant_id": None},
        response_data={"images": ["uploads/1/20260829/history.png"]},
    )
    monkeypatch.setattr(
        "schemas.asset.resolve_media_url",
        lambda value: (
            f"https://media.example.test/{value}"
            if value and value.startswith("uploads/")
            else value
        ),
    )

    response = await client.get(f"/api/asset/{asset.id}/generation-history")

    assert response.status_code == 200, response.text
    records = response.json()["data"]
    record = next(item for item in records if item["id"] == str(task.id))
    assert record["images"] == [
        "https://media.example.test/uploads/1/20260829/history.png",
    ]


@pytest.mark.asyncio
async def test_api_get_variant_generation_history_includes_reference_records(client: AsyncClient):
    from models.asset_variant import AssetVariant
    novel = await Novel.create(name="Variant Reference History Novel")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="余白",
        main_image="/media/assets/yubai.png",
    )
    variant = await AssetVariant.create(
        asset=asset,
        name="少年余白",
        images=["/media/assets/yubai_young.png"],
    )
    variant_task = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.completed.value,
        request_params={
            "asset_id": asset.id,
            "variant_id": variant.id,
            "reference_images": ["/media/assets/yubai.png"],
            "image_reference_bindings": [
                {"asset_id": asset.id, "variant_id": None, "image_number": 1, "name": "余白"},
            ],
        },
        response_data={"images": ["/media/assets/yubai_young.png"]},
    )

    base_resp = await client.get(f"/api/asset/{asset.id}/generation-history")
    assert base_resp.status_code == 200
    assert base_resp.json()["data"] == []

    variant_resp = await client.get(f"/api/asset/{asset.id}/generation-history", params={"variant_id": variant.id})
    assert variant_resp.status_code == 200, variant_resp.text
    records = variant_resp.json()["data"]
    assert len(records) == 1
    assert records[0]["id"] == str(variant_task.id)
    assert records[0]["is_current"] is True
    assert records[0]["reference_images"] == ["/media/assets/yubai.png"]
    assert records[0]["image_reference_bindings"] == [
        {"asset_id": asset.id, "variant_id": None, "image_number": 1, "name": "余白"},
    ]


@pytest.mark.asyncio
async def test_api_records_annotated_asset_image_as_generation_history(
    client: AsyncClient,
):
    novel = await Novel.create(name="Annotated Asset Novel")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="标注人物",
        main_image="/media/assets/original.png",
        metadata={"image_gallery": ["/media/assets/original.png"]},
    )

    response = await client.post(
        f"/api/asset/{asset.id}/generation-history/edit",
        json={
            "image_url": "/media/assets/annotated.png",
            "source_image_url": "/media/assets/original.png",
            "output_format": "png",
        },
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["main_image"] == "/media/assets/annotated.png"
    assert data["metadata"]["image_gallery"] == [
        "/media/assets/annotated.png",
        "/media/assets/original.png",
    ]
    task_id = data["metadata"]["edited_generation_task_id"]
    task = await AiTask.get(id=task_id)
    assert task.status == TaskStatusEnum.completed.value
    assert task.request_params["operation"] == "image_annotation"
    assert task.request_params["model"] == "图片标注编辑"
    assert task.request_params["source_image_url"] == "/media/assets/original.png"
    assert task.response_data == {"images": ["/media/assets/annotated.png"]}

    history_response = await client.get(
        f"/api/asset/{asset.id}/generation-history"
    )
    assert history_response.status_code == 200, history_response.text
    history = history_response.json()["data"]
    assert history[0]["id"] == task_id
    assert history[0]["images"] == ["/media/assets/annotated.png"]
    assert history[0]["model"] == "图片标注编辑"

    invalid_response = await client.post(
        f"/api/asset/{asset.id}/generation-history/edit",
        json={"image_url": "assets/annotated.png"},
    )
    assert invalid_response.status_code == 200
    assert invalid_response.json()["code"] == 422
    assert "Annotated image URL must be a local media path, object storage key or full URL" in invalid_response.json()["message"]

    # OSS 直传的标注图：key（uploads/...）也允许，本地模式不校验对象存在性
    oss_response = await client.post(
        f"/api/asset/{asset.id}/generation-history/edit",
        json={
            "image_url": "uploads/0/20260820/abc-annotated.png",
            "source_image_url": "/media/assets/original.png",
            "output_format": "png",
        },
    )
    assert oss_response.status_code == 200, oss_response.text
    assert oss_response.json()["code"] == 0
    assert oss_response.json()["data"]["main_image"] == "uploads/0/20260820/abc-annotated.png"


@pytest.mark.asyncio
async def test_api_previews_exact_reference_prompt_without_narrative_description(
    client: AsyncClient,
):
    await GeneralConfig.create(id=1, prompt_language="zh")

    custom_prompt = "单人半身肖像，正面看向镜头，不要三视图，暖灰背景。"
    response = await client.post(
        "/api/asset/reference-prompt/preview",
        json={
            "asset_type": AssetTypeEnum.person.value,
            "canonical_name": "李火旺",
            "base_traits": custom_prompt,
            "description": "被困在诡异溶洞中的少年，性格偏执。",
            "metadata": {"reference_layout": "character_turnaround"},
            "aspect_ratio": "16:9",
        },
    )

    assert response.status_code == 200, response.text
    prompt = response.json()["data"]["prompt"]
    assert prompt == custom_prompt
    assert "三视图" in prompt
    assert "全身三视图" not in prompt
    assert "被困在诡异溶洞" not in prompt


@pytest.mark.asyncio
async def test_api_merge_assets_keeps_target_id_and_incremental_fields(
    client: AsyncClient,
):
    novel = await Novel.create(name="Merge API Novel")
    target = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="旧腰牌",
        description="旧资料",
        main_image="/media/waist-token.png",
        source_chapters=[1],
        last_updated_chapter=1,
    )
    source = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.item.value,
        canonical_name="腐朽桃木腰牌",
        description="新资料",
        source_chapters=[8],
        last_updated_chapter=8,
    )

    response = await client.post(
        "/api/asset/merge",
        json={
            "source_asset_id": source.id,
            "target_asset_id": target.id,
        },
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["asset"]["id"] == target.id
    assert data["asset"]["canonical_name"] == "腐朽桃木腰牌"
    assert data["asset"]["description"] == "新资料"
    assert data["asset"]["main_image"] == "/media/waist-token.png"
    assert data["asset"]["source_chapters"] == [1, 8]
    assert data["removed_asset_id"] == source.id


@pytest.mark.asyncio
async def test_api_asset_variants_support_multiple_images(client: AsyncClient):
    """同一资产可以保存人物变装、场景升级或道具形态的多张参考图。"""
    novel = await Novel.create(name="Variant Asset Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李火旺",
    )

    response = await client.post(
        f"/api/asset/{asset.id}/variants",
        json={
            "name": "红衣变装",
            "description": "进入后期后的红色道袍造型",
            "chapter_numbers": [101, 102, 103],
            "images": ["/media/a.png", "/media/b.png", "/media/c.png"],
        },
    )

    assert response.status_code == 200, response.text
    variant = response.json()["data"]
    assert variant["asset_id"] == asset.id
    assert variant["images"] == ["/media/a.png", "/media/b.png", "/media/c.png"]

    editor_form = {
        "version": 1,
        "canonical_name": "李火旺",
        "description": "后期形态说明",
        "base_traits": "红色道袍，黑色长发",
        "prompt_touched": True,
        "creation_mode": "ai",
        "gender": "男",
        "age_group": "青年",
        "voice": "",
        "reference_layout": "character_turnaround",
        "model_config_id": 12,
        "image_parameters": {
            "clarity": "1.5K",
            "aspect_ratio": "16:9",
            "output_format": "png",
            "generation_count": 1,
        },
        "library_selection": {"key": "", "scope": "all"},
    }
    patch_response = await client.patch(
        f"/api/asset/{asset.id}/variants/{variant['id']}",
        json={
            "base_traits": editor_form["base_traits"],
            "metadata": {
                "editor_form": editor_form,
                "model_config_id": 12,
                "clarity": "1.5K",
                "aspect_ratio": "16:9",
                "output_format": "png",
            },
        },
    )
    assert patch_response.status_code == 200, patch_response.text

    # The edit drawer reloads this collection after a browser refresh.  Keep the
    # response at the API boundary as serializable schemas instead of raw ORM rows.
    variants_response = await client.get(f"/api/asset/{asset.id}/variants")
    assert variants_response.status_code == 200, variants_response.text
    persisted_variant = variants_response.json()["data"][0]
    assert persisted_variant["metadata"]["editor_form"] == editor_form
    assert persisted_variant["base_traits"] == "红色道袍，黑色长发"

    assignment_response = await client.post(
        f"/api/asset/{asset.id}/variants/{variant['id']}/chapter",
        json={"chapter_number": 104},
    )
    assert assignment_response.status_code == 200, assignment_response.text
    assert assignment_response.json()["data"][0]["chapter_numbers"] == [
        101,
        102,
        103,
        104,
    ]

    refreshed_response = await client.get(f"/api/asset/{asset.id}/variants")
    assert refreshed_response.status_code == 200, refreshed_response.text
    assert refreshed_response.json()["data"][0]["name"] == "红衣变装"
    assert refreshed_response.json()["data"][0]["chapter_numbers"] == [
        101,
        102,
        103,
        104,
    ]

    detail = await client.get(f"/api/asset/{asset.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["data"]["variants"][0]["name"] == "红衣变装"


@pytest.mark.asyncio
async def test_api_reuse_asset_in_chapter_is_idempotent(client: AsyncClient):
    """复用项目资产只追加章节关联，重复操作不会复制资产或章节号。"""
    novel = await Novel.create(name="Reusable Asset Novel", author="Author")
    first_chapter = await Chapter.create(
        novel=novel,
        number=1,
        name="第一章",
        content="第一章内容",
    )
    second_chapter = await Chapter.create(
        novel=novel,
        number=205,
        name="第二百零五章",
        content="第二百零五章内容",
    )
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李火旺",
        source_chapters=[first_chapter.number],
        last_updated_chapter=first_chapter.number,
    )

    first_response = await client.post(
        f"/api/asset/{asset.id}/chapters/{second_chapter.id}"
    )
    second_response = await client.post(
        f"/api/asset/{asset.id}/chapters/{second_chapter.id}"
    )

    assert first_response.status_code == 200, first_response.text
    assert second_response.status_code == 200, second_response.text
    assert second_response.json()["data"]["source_chapters"] == [1, 205]
    assert await Asset.filter(novel=novel, canonical_name="李火旺").count() == 1


@pytest.mark.asyncio
async def test_api_reuse_asset_rejects_cross_project_chapter(client: AsyncClient):
    """资产不能复用到其他项目的章节。"""
    source_novel = await Novel.create(name="Source Novel", author="Author")
    target_novel = await Novel.create(name="Target Novel", author="Author")
    target_chapter = await Chapter.create(
        novel=target_novel,
        number=1,
        name="目标章节",
        content="目标章节内容",
    )
    asset = await Asset.create(
        novel=source_novel,
        asset_type=AssetTypeEnum.scene.value,
        canonical_name="白玉京",
    )

    response = await client.post(
        f"/api/asset/{asset.id}/chapters/{target_chapter.id}"
    )

    assert response.status_code == 200, response.text
    assert response.json()["code"] == 400
    await asset.refresh_from_db()
    assert asset.source_chapters == []


@pytest.mark.asyncio
async def test_api_update_asset(client: AsyncClient):
    """全量更新资产。"""
    novel = await Novel.create(name="Update Asset Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="旧名",
    )

    payload = {
        "asset_type": AssetTypeEnum.person.value,
        "novel_id": novel.id,
        "canonical_name": "新名",
        "description": "更新后的描述",
    }
    response = await client.put(f"/api/asset/{asset.id}", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["canonical_name"] == "新名"


@pytest.mark.asyncio
async def test_api_patch_asset(client: AsyncClient):
    """局部更新资产。"""
    novel = await Novel.create(name="Patch Asset Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="Patch Name",
        description="原始描述",
    )

    response = await client.patch(
        f"/api/asset/{asset.id}",
        json={"description": "新描述"},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["description"] == "新描述"
    assert data["canonical_name"] == "Patch Name"  # 未改动


@pytest.mark.asyncio
async def test_api_get_asset_list_with_invalid_chapter_filter(client: AsyncClient):
    """chapter_id 无效时忽略过滤，正常返回列表。"""
    novel = await Novel.create(name="Filter Asset Novel", author="Author")
    await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="过滤测试",
    )

    # 传入无效 chapter_id，应被忽略，正常返回
    response = await client.get("/api/asset?chapter_id=abc")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["pagination"]["total"] >= 1


@pytest.mark.asyncio
async def test_api_get_asset_list_filters_any_selected_source_chapter_before_pagination(client: AsyncClient):
    novel = await Novel.create(name="Source Chapter Filter", author="Author")
    other = await Novel.create(name="Other Chapter Filter", author="Author")
    for name, chapters, project in [
        ("01 山门", [2], novel),
        ("02 山门", [1], novel),
        ("03 山门", [3], novel),
        ("04 山门", [1, 3], novel),
        ("05 市集", [1], novel),
        ("00 山门", [3], other),
    ]:
        await Asset.create(novel=project, asset_type=AssetTypeEnum.scene.value, canonical_name=name, source_chapters=chapters)

    filters = [
        ("novel_id", str(novel.id)),
        ("source_chapter_number", "1"),
        ("source_chapter_number", "3"),
        ("sort", "canonical_name"),
        ("search", "山门"),
        ("page_size", "2"),
    ]
    first_response = await client.get("/api/asset", params=filters)
    second_response = await client.get("/api/asset", params=[*filters, ("page", "2")])
    first = first_response.json()["data"]
    second = second_response.json()["data"]
    assert first["pagination"]["total"] == 3
    assert [item["canonical_name"] for item in first["items"]] == ["02 山门", "03 山门"]
    assert [item["canonical_name"] for item in second["items"]] == ["04 山门"]

    invalid = await client.get("/api/asset", params=[("source_chapter_number", "0")])
    assert invalid.json()["code"] == 422


@pytest.mark.asyncio
async def test_api_delete_asset(client: AsyncClient):
    """删除资产。"""
    novel = await Novel.create(name="Delete Asset Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="待删除",
    )

    response = await client.delete(f"/api/asset/{asset.id}")
    assert response.status_code == 200, response.text

    exists = await Asset.filter(id=asset.id).exists()
    assert not exists


@pytest.mark.asyncio
async def test_api_reference_asset(client: AsyncClient, configured_creation_agent):
    """提交参考图生成任务。"""
    from models.config import AiModelConfig
    from models.ai_task import AiTask
    from utils.enums import AiTaskTypeEnum, TaskStatusEnum

    novel = await Novel.create(name="Ref API Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="API参考图测试",
    )
    await AiModelConfig.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        name="test-ref-api",
        base_url="https://mock.api.com/v1",
        api_key="sk-test",
        model="mock-model",
        image_model_type="gpt_image_2",
        is_active=True,
    )

    response = await client.get(f"/api/asset/reference/{asset.id}")
    assert response.status_code == 200, response.text

    data = response.json()["data"]
    assert data["task_type"] == AiTaskTypeEnum.reference_image.value
    assert data["status"] == TaskStatusEnum.pending.value
    print(f"    GET /api/asset/reference/{asset.id} -> 200, 任务 id={data['id']}, status=pending")


@pytest.mark.asyncio
async def test_api_reference_asset_with_image_inputs(client: AsyncClient, configured_creation_agent):
    from models.config import AiModelConfig
    from models.ai_task import AiTask
    from utils.enums import AiTaskTypeEnum

    novel = await Novel.create(name="Ref Image Input API Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="API图生图测试",
        base_traits="保留 @{参考图2} 的服饰",
        metadata={"generation_reference_images": ["/media/face.png", "/media/clothes.png"]},
    )
    await AiModelConfig.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        name="test-image-input-api",
        base_url="https://mock.api.com/v1",
        api_key="sk-test",
        model="mock-model",
        image_model_type="gpt_image_2",
        is_active=True,
    )

    response = await client.post(
        f"/api/asset/reference/{asset.id}",
        json={"reference_images": ["/media/clothes.png", "/media/reference.png"]},
    )

    assert response.status_code == 200, response.text
    task_id = response.json()["data"]["id"]
    task = await AiTask.get(id=task_id)
    assert task.request_params["reference_images"] == ["/media/face.png", "/media/clothes.png", "/media/reference.png"]


@pytest.mark.asyncio
async def test_api_reference_no_config(client: AsyncClient):
    """无参考图配置时返回 404。"""
    novel = await Novel.create(name="No Config Ref API Novel", author="Author")
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="API无配置测试",
    )

    response = await client.get(f"/api/asset/reference/{asset.id}")
    body = response.json()
    assert body["code"] == 404
    print(f"    GET /api/asset/reference/{asset.id} -> 404: {body['message']}")

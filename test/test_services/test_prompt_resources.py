import json
import shutil

import pytest

import prompts.skill_pack as pack


@pytest.fixture
def rules(tmp_path, monkeypatch):
    for filename in pack.FILES.values():
        (tmp_path / filename).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pack.ROOT / filename, tmp_path / filename)
    monkeypatch.setattr(pack, "ROOT", tmp_path)
    return tmp_path


def test_new_runs_and_style_options_read_only_the_canonical_files(rules):
    from prompts.styles import get_style

    before = pack.snapshot_skills()
    (rules / "assets.anning.md").write_text("obsolete local instructions")
    (rules / "styles.anning.json").write_text('{"obsolete": {}}')
    assert pack.snapshot_skills() == before
    assert get_style("obsolete") is None
    (rules / pack.FILES["assets"]).write_text("Updated asset instructions")
    after = pack.snapshot_skills()
    assert after["revision"] != before["revision"]
    assert after["contents"]["assets"] == "Updated asset instructions"
    assert before["contents"]["assets"] != after["contents"]["assets"]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_published_rules_supply_the_full_contract_to_new_tasks(rules, language):
    snapshot = pack.SkillSnapshot.model_validate(pack.snapshot_skills())
    assets = json.loads(snapshot.read("asset_contract"))[language]
    assert set(assets) == {"person", "group", "scene", "item"}
    assert len(assets["person"]["fields"]) == 14
    assert len(assets["group"]["fields"]) == 15
    rendered = pack.instructions(snapshot, language, "assets")
    assert all(spec["heading"] in rendered for spec in assets.values())
    storyboard = json.loads(snapshot.read("storyboard_contract"))
    assert len(storyboard["sections"]) == 8
    assert storyboard["speech_baseline"]["characters_per_second"] == 3.5


@pytest.mark.parametrize(("name", "content"), [
    ("assets", "  "), ("strategies", "[]"), ("strategies", "{broken"),
])
def test_invalid_rule_reports_its_name(rules, name, content):
    (rules / pack.FILES[name]).write_text(content)
    with pytest.raises(ValueError, match=f"Invalid {name}"):
        pack.read_skill(name)


def test_experience_and_image_reference_prompt_contracts():
    from prompts.experience import opening_message, render_named_references
    from prompts.image_references import render_image_reference_mentions

    msg = opening_message(
        mode="agent",
        task_type="video",
        prompt="参考 @图片1 与 @{视频1} 生成镜头",
        scene_id=12,
        asset_id=None,
        aspect_ratio="16:9",
        duration=5,
        reference_media=[
            {"type": "image", "url": "/media/a.png", "mention_name": "图片1"},
            {"type": "video", "url": "/media/v.mp4", "mention_name": "视频1"},
        ],
    )
    assert '"reference_media": [{"name": "图片1", "type": "image"}, {"name": "视频1", "type": "video"}]' in msg

    compiled = render_named_references(
        "让@图片1中的人物按【@图片10】转身，忽略@图片12，台词说：“图片1保持不变。”",
        {"图片1": "@{参考图片:one}", "图片10": "@{参考图片:ten}"},
    )
    assert compiled == "让@{参考图片:one}中的人物按@{参考图片:ten}转身，忽略@图片12，台词说：“图片1保持不变。”"
    assert render_image_reference_mentions("主体用 @图片1，姿态用 @参考图 2，风格用 @{参考图2}", 2, "zh") == "主体用 参考图 1，姿态用 参考图 2，风格用 参考图 2"
    assert render_image_reference_mentions("Subject @{图片1}, pose @图片2, style @{参考图2}", 2, "en") == "Subject reference image 1, pose reference image 2, style reference image 2"

"""Resolve editable reference markers against the submitted image order."""

import re


def render_image_reference_mentions(prompt: str, reference_count: int, language: str) -> str:
    def replace(match: re.Match) -> str:
        number = int(match[1] or match[2])
        if not 1 <= number <= reference_count:
            raise ValueError("参考图片已移除，请重新选择引用")
        return f"参考图 {number}" if language == "zh" else f"reference image {number}"

    return re.sub(r"@\{(?:参考图\s*|图片\s*)(\d+)\}|@(?:参考图\s*|图片)(\d+)(?![0-9])", replace, prompt)


def _reference_token(image_number: int, language: str, *, use_mentions: bool) -> str:
    if use_mentions:
        return f"@{{参考图{image_number}}}"
    return f"参考图 {image_number}" if language == "zh" else f"reference image {image_number}"


def render_identity_references(
    bindings: list[dict],
    language: str,
    *,
    asset_type: str = "person",
    use_mentions: bool = False,
    change_reason: str | None = None,
) -> str:
    if not bindings:
        return ""
    kind = asset_type if asset_type in {"person", "scene", "item"} else "person"
    reason = str(change_reason or "").strip().rstrip("。.")
    if language == "zh":
        labels = "；".join(
            f"{_reference_token(item['image_number'], language, use_mentions=use_mentions)}：{item['name']}"
            for item in bindings
        )
        reason_clause = f"本次形态变化：{reason}。" if reason else ""
        if kind == "scene":
            return (
                f"场景一致性参考：{labels}。沿用参考图未受损区域的地理方位、建筑材质风格与整体空间朝向以确认同一地点；"
                "严禁照搬参考图原有的完整地形、建筑、陈设轮廓或旧光影状态。"
                f"{reason_clause}必须按下方目标设定彻底重绘地形削平、建筑坍塌、损毁残骸、年代沧桑或环境光影变化。"
            )
        if kind == "item":
            return (
                f"道具一致性参考：{labels}。仅保留参考图同一器物的核心材质纹理、配色与工艺识别特征；"
                "严禁照搬参考图原有的完整几何轮廓、数量或摆放做局部修补。"
                f"{reason_clause}必须按下方目标设定重新绘制改变后的外形轮廓、数量、断裂/开合或状态。"
            )
        return (
            f"资产一致性参考：{labels}。仅从参考图提取核心五官骨相与面部辨识特征以保持同一人物身份；"
            "严禁在参考图原像素上做局部修补，彻底废弃参考图原有的年龄感、身高头身比、体态、旧发型轮廓与旧装束，"
            "参考图中的旧年龄与装束不能覆盖当前目标形态设定。"
            f"{reason_clause}必须按下方目标设定从头重新绘制该年龄与形态下的完整角色形象。"
        )
    labels = "; ".join(
        f"{_reference_token(item['image_number'], language, use_mentions=use_mentions)}: {item['name']}"
        for item in bindings
    )
    reason_clause = f" Target change: {reason}." if reason else ""
    if kind == "scene":
        return (
            f"Location consistency references: {labels}. Retain the geography, architectural material style and spatial "
            "orientation of undamaged areas from the reference image so this remains the same place. Do not copy the "
            "reference image's intact terrain, buildings, furnishings or old lighting; reference geometry or condition "
            f"must not override the target form.{reason_clause} "
            "Redraw any terrain alteration, collapse, structural destruction, aging or lighting change fully according to the target design below."
        )
    if kind == "item":
        return (
            f"Prop consistency references: {labels}. Preserve only the same prop's core material texture, palette "
            "and craftsmanship cues. Discard the reference image's original intact silhouette, count and arrangement; "
            f"do not merely inpaint over the original shape, and reference condition or count must not override the target form.{reason_clause} "
            "Redraw the updated geometry, count, fracture, open/closed state or wear fully according to the target design below."
        )
    return (
        f"Asset identity references: {labels}. Extract only the core facial bone structure and recognizable identity "
        "landmarks from the reference image so this remains the same person. Do not locally inpaint over the reference "
        "image's pixels; discard the reference image's original age, height, head-to-body ratio, posture, hairstyle "
        f"silhouette and outfit. Reference age and clothing must not override the target form.{reason_clause} "
        "Redraw the character's age, proportions, hairstyle and full attire fresh according to the target design below."
    )

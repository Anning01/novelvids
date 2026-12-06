from services.platform.call_errors import platform_error_text


def test_native_nested_error_preserves_each_diagnosis_and_ignores_successful_choices():
    payload = {"choices": [
        {"message":{"role":"assistant","content":"private generated text"}},
        {"error":{"code":"FutureCode","details":[{"fieldViolations":[
            {"description":"音轨累计 16.44 秒，最多 15 秒。"},
            {"description":"素材总计 54 MB，最多 50 MB。"}]}]}}]}
    text = platform_error_text(payload, request_id="cat-123")
    assert text.split("\n\n")[0] == "音轨累计 16.44 秒，最多 15 秒。\n素材总计 54 MB，最多 50 MB。"
    assert "FutureCode" in text and "cat-123" in text and "private" not in text


def test_keep_upstream_language_and_strip_private_values():
    assert platform_error_text({"message":{"en-US":"Maximum is 15 s."}}) == "Maximum is 15 s."
    assert platform_error_text({"message":"English","message_zh":"最多 15 秒。"}) == "最多 15 秒。"
    assert "nv_secret" not in platform_error_text({"error":{"message":"nv_secret"}})


def test_public_video_keeps_review_words_and_formats_legacy_structured_records():
    from schemas.video import _resolve_video_metadata
    from utils.messages import public_generation_error
    for message in ["请核对参考音频时长：16.44 秒，最多 15 秒。", "Pending review: audio is 16.44 s; maximum 15 s."]:
        assert public_generation_error(message) == message
        legacy = _resolve_video_metadata({"error":{"code":"FutureRule","message":message}})
        assert legacy["error"].partition("\n\n")[0] == message and "error_code=FutureRule" in legacy["error"]

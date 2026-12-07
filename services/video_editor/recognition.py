"""AI 语音识别生成智能字幕编排逻辑。"""
import logging
from uuid import uuid4
from fastapi import HTTPException

from auth.deps import AuthContext
from models.config import AiModelConfig
from models.video_edit import ChapterEditDraft
from schemas.video_edit import EditDocument, SubtitleClip
from services.audio_recognition.extractor import extract_timeline_audio
from services.audio_recognition.volc_seedasr import RecognitionRejected, VolcSeedAsrClient
from services.billing.recorder import billing_recorder
from controllers.config import ai_model_config_controller
from services.balance import ensure_solvent
from services.video.base import VideoProviderError
from services.video_editor.drafts import chapter_scope, initial_document
from services.video_editor.sources import EditSources
from services.video_editor.captions import split_utterance
from utils.enums import AiTaskTypeEnum
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message as msg

logger = logging.getLogger(__name__)


async def _resolve_asr_config(team_id: int | None) -> AiModelConfig:
    """Reuse the shared team/official model selection policy."""
    config = await ai_model_config_controller.get_active(AiTaskTypeEnum.audio_recognition.value, team_id=team_id)
    if not config.api_key:
        raise HTTPException(400, msg("请先配置语音识别模型的 API Key"))
    return config


async def recognize_and_apply_subtitles(
    chapter_id: int,
    ctx: AuthContext,
    client_document: EditDocument | None = None,
) -> dict:
    """从时间线视频提取原声音频，调用 ASR 识别并生成字幕片段。

    - 自动清空已有字幕片段；
    - 生成一段一段与发音时间对齐的字幕片段；
    - 返回待应用结果，由编辑器通过现有草稿保存流程持久化；
    - 记录 ASR 计费。
    """
    chapter = await chapter_scope(chapter_id, ctx, write=True)

    # 1. 确定当前工作时间线文档
    draft = await ChapterEditDraft.get_or_none(chapter_id=chapter.id)
    if client_document is not None:
        document = client_document.model_copy(deep=True)
    elif draft is not None:
        document = EditDocument.model_validate(draft.document)
    else:
        resolver = EditSources(chapter.novel_id, chapter.id)
        catalog = await resolver.catalog()
        document = await initial_document(chapter, catalog)

    # 2. 匹配已启用的语音识别模型
    config = await _resolve_asr_config(ctx.team_id)

    # Use the existing balance and member-limit preflight.
    if config.scope != "team":
        await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None)

    # 4. 提取时间线主轨音频
    audio_bytes, duration = await extract_timeline_audio(
        document=document,
        chapter_id=chapter.id,
        novel_id=chapter.novel_id,
    )

    # CAT uses the same SeedASR request format with a previously uploaded audio reference.
    try:
        if is_cat_media_model(config):
            from services.oss.studio_client import MediaBytes, cat_api_base_url, studio_client
            media = studio_client(ctx.team_id, base_url=config.base_url, api_key=config.api_key)
            if media is None:
                raise ValueError(msg("本地猫影的平台密钥尚未配置"))
            audio_ref = await media.resolve(MediaBytes(audio_bytes, "audio/mpeg"))
            client = VolcSeedAsrClient(api_key=config.api_key, cat_model=config.model,
                base_url=cat_api_base_url(config.base_url) + "/api/v3/auc/bigmodel")
            utterances = await client.recognize(audio_url=audio_ref, format="mp3")
        else:
            client = VolcSeedAsrClient(api_key=config.api_key, model=config.model,
                base_url=config.base_url or "https://openspeech.bytedance.com/api/v3/auc/bigmodel")
            utterances = await client.recognize(audio_bytes=audio_bytes, format="mp3")
    except (RecognitionRejected, VideoProviderError) as exc:
        raise HTTPException(502, str(exc)) from None
    except Exception as exc:
        logger.warning("asr recognition failed chapter_id=%d error_type=%s", chapter.id, type(exc).__name__)
        raise HTTPException(502, msg("语音识别服务处理异常，请稍后重试")) from None

    # 6. 将分句转换为 SubtitleClip，并清洗文本末尾标点
    new_subtitles: list[SubtitleClip] = []
    fps = document.fps or 24
    for item in utterances:
        for segment in split_utterance(item):
            new_subtitles.append(SubtitleClip(
                id=uuid4().hex, type="subtitle", name="", start=round(segment.start, 3),
                duration=round(max(1/fps, segment.end-segment.start), 3), text=segment.text,
                font="sans", font_size=42, color="#ffffff", stroke_color="#000000",
                stroke_width=2, shadow=1, bottom=10, align="center",
            ))

    # 7. 同时清空已有字幕，并追加生成的一段一段字幕
    non_subtitle_clips = [c for c in document.clips if c.type != "subtitle"]
    if new_subtitles:
        document.clips = non_subtitle_clips + new_subtitles

    # 9. 记录用量流水并扣除团队余额
    record = await billing_recorder.record_asr(
        novel_id=chapter.novel_id,
        seconds=duration,
        model_config_id=config.id,
        config_snapshot=config,
        fallback_model=config.model,
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    if record and ctx.team_id:
        # 「平台 Key 不扣团队余额、但成员累计两种来源都要记」这个分支只允许存在于
        # _consume_team_balance 内部；在这里提前短路会把成员消耗一起吞掉。
        from services.billing.recorder import _consume_team_balance
        await _consume_team_balance(record, ctx.team_id, ctx.user.id if ctx.user else None)

    return {
        "document": document.model_dump(mode="json"),
        "subtitles_created": len(new_subtitles),
        "revision": draft.revision if draft else 0,
    }


async def split_document_subtitles(chapter_id: int, ctx: AuthContext, document: EditDocument, ids: list[str] | None = None) -> dict:
    """Split existing captions locally, retaining their style and their original interval."""
    await chapter_scope(chapter_id, ctx, write=True)
    chosen = set(ids) if ids else None
    clips, count = [], 0
    for clip in document.clips:
        if clip.type != 'subtitle' or chosen is not None and clip.id not in chosen:
            clips.append(clip)
            continue
        pieces = split_utterance({'text': clip.text, 'start_time': clip.start*1000, 'end_time': (clip.start+clip.duration)*1000})
        if len(pieces) <= 1:
            clips.append(clip)
            continue
        count += 1
        for index, piece in enumerate(pieces):
            clips.append(clip.model_copy(update={'id': clip.id if index == 0 else uuid4().hex, 'text': piece.text, 'start': piece.start, 'duration': max(1/document.fps, piece.end-piece.start)}))
    if len(clips)>500:
        raise HTTPException(422, msg('拆分后片段数量超过单集上限，请缩小选择范围'))
    result = EditDocument.model_validate({**document.model_dump(), 'clips': clips})
    return {'document': result.model_dump(mode='json'), 'split_count': count}

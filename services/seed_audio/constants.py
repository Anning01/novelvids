"""Official Doubao-Seed-Audio-1.5 capabilities, 30 target languages, and SRT validation rules."""
from __future__ import annotations

import re

from schemas.drama_dubbing import DubbingLanguageItem

SEED_AUDIO_DEFAULT_MODEL = "doubao-seed-audio-1-5-261128"
SEED_AUDIO_MIN_VIDEO_SECONDS = 4.0
SEED_AUDIO_MAX_VIDEO_SECONDS = 360.0
SEED_AUDIO_MIN_PIXELS = 172_800       # 480 * 360
SEED_AUDIO_MAX_PIXELS = 2_086_876     # ~1920 * 1086 (official Ark pixel ceiling)
SEED_AUDIO_MAX_VIDEO_BYTES = 200 * 1024 * 1024
SEED_AUDIO_MAX_SUBTITLE_BYTES = 5 * 1024 * 1024
SEED_AUDIO_MAX_CUE_SECONDS = 15.0
SEED_AUDIO_MAX_REFERENCE_AUDIOS = 6
SEED_AUDIO_MAX_GLOSSARIES = 20

DIALOGUE_ENHANCEMENTS: tuple[str, ...] = ("off", "low", "medium", "high")
AUDIO_OUTPUT_FORMATS: tuple[str, ...] = ("wav", "mp3", "ogg_opus")
SAMPLE_RATES: tuple[int, ...] = (16000, 24000, 32000, 44100, 48000)

# Official 30 dubbing target languages supported by Doubao-Seed-Audio-1.5 (`dubbing_config.target_language`)
DUBBING_LANGUAGES: tuple[DubbingLanguageItem, ...] = (
    DubbingLanguageItem(code="en", name="英语", native_name="English", region="北美 / 全球", popular=True),
    DubbingLanguageItem(code="id", name="印尼语", native_name="Bahasa Indonesia", region="东南亚", popular=True),
    DubbingLanguageItem(code="th", name="泰语", native_name="ไทย", region="东南亚", popular=True),
    DubbingLanguageItem(code="vi", name="越南语", native_name="Tiếng Việt", region="东南亚", popular=True),
    DubbingLanguageItem(code="ja", name="日语", native_name="日本語", region="日韩", popular=True),
    DubbingLanguageItem(code="ko", name="韩语", native_name="한국어", region="日韩", popular=True),
    DubbingLanguageItem(code="pt-BR", name="葡萄牙语（巴西）", native_name="Português (Brasil)", region="拉美", popular=True),
    DubbingLanguageItem(code="es-MX", name="西班牙语（拉美）", native_name="Español (Latinoamérica)", region="拉美", popular=True),
    DubbingLanguageItem(code="es-ES", name="西班牙语（西班牙）", native_name="Español (España)", region="欧洲", popular=True),
    DubbingLanguageItem(code="ar", name="阿拉伯语", native_name="العربية", region="中东", popular=True),
    DubbingLanguageItem(code="ms", name="马来语", native_name="Bahasa Melayu", region="东南亚", popular=True),
    DubbingLanguageItem(code="fil", name="菲律宾语", native_name="Filipino", region="东南亚", popular=True),
    DubbingLanguageItem(code="de", name="德语", native_name="Deutsch", region="欧洲", popular=True),
    DubbingLanguageItem(code="fr", name="法语", native_name="Français", region="欧洲", popular=True),
    DubbingLanguageItem(code="it", name="意大利语", native_name="Italiano", region="欧洲"),
    DubbingLanguageItem(code="ru", name="俄语", native_name="Русский", region="独联体 / 东欧"),
    DubbingLanguageItem(code="tr", name="土耳其语", native_name="Türkçe", region="中东 / 欧亚"),
    DubbingLanguageItem(code="hi", name="印地语", native_name="हिन्दी", region="南亚"),
    DubbingLanguageItem(code="nl", name="荷兰语", native_name="Nederlands", region="欧洲"),
    DubbingLanguageItem(code="pl", name="波兰语", native_name="Polski", region="欧洲"),
    DubbingLanguageItem(code="pt-PT", name="葡萄牙语（葡萄牙）", native_name="Português (Portugal)", region="欧洲"),
    DubbingLanguageItem(code="sv", name="瑞典语", native_name="Svenska", region="北欧"),
    DubbingLanguageItem(code="fi", name="芬兰语", native_name="Suomi", region="北欧"),
    DubbingLanguageItem(code="da", name="丹麦语", native_name="Dansk", region="北欧"),
    DubbingLanguageItem(code="no", name="挪威语", native_name="Norsk", region="北欧"),
    DubbingLanguageItem(code="cs", name="捷克语", native_name="Čeština", region="欧洲"),
    DubbingLanguageItem(code="hu", name="匈牙利语", native_name="Magyar", region="欧洲"),
    DubbingLanguageItem(code="el", name="希腊语", native_name="Ελληνικά", region="欧洲"),
    DubbingLanguageItem(code="ro", name="罗马尼亚语", native_name="Română", region="欧洲"),
    DubbingLanguageItem(code="zh", name="中文", native_name="中文", region="华语地区"),
)

DUBBING_LANGUAGE_MAP: dict[str, DubbingLanguageItem] = {item.code: item for item in DUBBING_LANGUAGES}


def language_label(code: str) -> str:
    item = DUBBING_LANGUAGE_MAP.get(code)
    return f"{item.name} ({item.code})" if item else code


_SRT_TIMESTAMP_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def _to_seconds(hours: str, minutes: str, seconds: str, millis: str) -> float:
    ms = int(millis.ljust(3, "0")[:3])
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + ms / 1000.0


def validate_srt_bytes(raw: bytes) -> tuple[int, float]:
    """校验 UTF-8 SRT 字幕格式（无重叠、时间递增、单条 <= 15s），返回 (字幕条数, 最大结束秒数)。"""
    if not raw or not raw.strip():
        raise ValueError("SRT 字幕文件内容为空")
    if len(raw) > SEED_AUDIO_MAX_SUBTITLE_BYTES:
        raise ValueError("SRT 字幕文件不能超过 5 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("SRT 字幕文件必须采用 UTF-8 编码") from None

    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n\s*\n", normalized)
    cue_count = 0
    prev_end = 0.0
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        ts_idx = next((idx for idx, line in enumerate(lines) if "-->" in line), -1)
        if ts_idx < 0:
            raise ValueError(f"SRT 字幕块缺少时间轴：{lines[0][:40]}")
        match = _SRT_TIMESTAMP_RE.match(lines[ts_idx])
        if not match:
            raise ValueError(f"SRT 时间轴格式无效：{lines[ts_idx][:50]}")
        start = _to_seconds(match.group(1), match.group(2), match.group(3), match.group(4))
        end = _to_seconds(match.group(5), match.group(6), match.group(7), match.group(8))
        if end <= start:
            raise ValueError(f"SRT 字幕结束时间必须大于开始时间：{lines[ts_idx][:50]}")
        if end - start > SEED_AUDIO_MAX_CUE_SECONDS + 0.05:
            raise ValueError(f"单条 SRT 字幕跨度不能超过 15 秒：{lines[ts_idx][:50]}")
        if start < prev_end - 0.02:
            raise ValueError(f"SRT 字幕时间轴必须递增且不可重叠：{lines[ts_idx][:50]}")
        content_lines = lines[ts_idx + 1:]
        if not content_lines or not "".join(content_lines).strip():
            raise ValueError(f"SRT 字幕块缺少文本内容：{lines[ts_idx][:50]}")
        prev_end = end
        cue_count += 1

    if cue_count == 0:
        raise ValueError("未解析到有效的 SRT 字幕条目")
    return cue_count, round(prev_end, 3)

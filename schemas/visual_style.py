"""自定义视觉风格请求校验模型。"""

from pydantic import BaseModel, Field, field_validator


def _validate_safe_media_url(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if cleaned.startswith("/") and not cleaned.startswith("//"):
        return cleaned
    if cleaned.startswith("uploads/") and ".." not in cleaned:
        return cleaned
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    raise ValueError("图片地址仅支持本地上传路径、对象存储 key 或 http/https 链接")


class CustomVisualStyleInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="风格名称")
    image_prompt: str = Field(..., min_length=1, max_length=2000, description="画面/生图风格提示词")
    video_prompt: str = Field(default="", max_length=2000, description="视频运动/镜头风格提示词（选填）")
    cover_url: str = Field(default="", max_length=500, description="封面示例图 URL（选填）")
    feature_image_urls: list[str] = Field(default_factory=list, max_length=3, description="悬停示例图 URL 列表（选填）")

    @field_validator("name", "image_prompt")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("必填字段不能为空")
        return stripped

    @field_validator("video_prompt")
    @classmethod
    def _strip_optional(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("cover_url")
    @classmethod
    def _check_cover_url(cls, value: str) -> str:
        return _validate_safe_media_url(value or "")

    @field_validator("feature_image_urls")
    @classmethod
    def _check_feature_urls(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values or []:
            url = _validate_safe_media_url(str(item or ""))
            if url:
                cleaned.append(url)
        return cleaned[:3]

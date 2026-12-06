"""Use account-scoped CAT references for media attached to model messages."""

from dataclasses import replace
from functools import cached_property

from pydantic_ai import AudioUrl, BinaryContent, DocumentUrl, ImageUrl, VideoUrl

from services.creation_agent.model_usage import UsagePreservingChatModel, UsagePreservingResponsesModel
from services.oss.studio_client import MediaBytes
from services.video.base import VideoProviderError


class PlatformMediaMessages:
    audio_type = AudioUrl

    def __init__(self, *args, media_config, **kwargs):
        super().__init__(*args, **kwargs)
        self.media_config = media_config

    @cached_property
    def media_client(self):
        from services.oss.studio_client import studio_client
        config = self.media_config
        return studio_client(getattr(config, "team_id", None), base_url=config.base_url, api_key=config.api_key)

    async def _resolve_user_prompt(self, part):
        if isinstance(part.content, str):
            return part

        content = []
        media_types = {"image": ImageUrl, "audio": self.audio_type, "video": VideoUrl}
        for item in part.content:
            if isinstance(item, BinaryContent) and (url_type := media_types.get(item.media_type.partition("/")[0])):
                source = MediaBytes(item.data, item.media_type)
            elif isinstance(item, (ImageUrl, AudioUrl, VideoUrl)):
                url_type = media_types[item.kind.removesuffix("-url")]
                source = item.url
            else:
                content.append(item)
                continue

            if self.media_client is None:
                raise VideoProviderError("本地猫影的平台密钥尚未配置")
            url = await self.media_client.resolve(source)
            metadata = dict(item.vendor_metadata or {})
            metadata.pop("url", None)
            content.append(url_type(url, vendor_metadata=metadata))

        return replace(part, content=content)


class PlatformChatModel(PlatformMediaMessages, UsagePreservingChatModel):
    async def _map_user_prompt(self, part):
        return await super()._map_user_prompt(await self._resolve_user_prompt(part))

    async def _map_audio_url_item(self, item):
        return {"type": "audio_url", "audio_url": {"url": item.url}}


class PlatformResponsesModel(PlatformMediaMessages, UsagePreservingResponsesModel):
    audio_type = DocumentUrl

    async def _map_user_prompt(self, part):
        part = await self._resolve_user_prompt(part)
        if isinstance(part.content, str):
            return await super()._map_user_prompt(part)

        # The SDK has no Responses video part. Keep CAT's video type and let
        # the SDK encode other content, including items it filters out.
        content = []
        for item in part.content:
            if isinstance(item, VideoUrl):
                video = {"type": "input_video", "video_url": item.url}
                if (fps := (item.vendor_metadata or {}).get("fps")) is not None:
                    video["fps"] = fps
                content.append(video)
            else:
                mapped = await super()._map_user_prompt(replace(part, content=[item]))
                content.extend(mapped["content"])
        return {"role": "user", "content": content}

"""Upload model inputs and return account-scoped CAT media references."""
import asyncio
import base64
import binascii
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import md5, sha256
from io import BytesIO
import json
import mimetypes
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
from urllib.parse import urljoin, urlsplit
from weakref import WeakValueDictionary

import httpx
from pydantic_ai._ssrf import build_url_with_ip, validate_and_resolve_url
from config import settings
from utils.image_protocol import cat_api_root
from services.video.base import VideoProviderError
from services.oss.temporary import suppress_signed_queries

_locks = WeakValueDictionary()
BLOCK = 1024 * 1024
MAX_SOURCE_REDIRECTS = 10
MAX_UPLOAD_BYTES = 5 * 1024**3  # CAT UploadSpec.byte_length
MIME_ALIASES = {
    "audio/mp3": "audio/mpeg",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/x-flac": "audio/flac",
    "image/jpg": "image/jpeg",
}


@dataclass(frozen=True)
class MediaBytes:
    content: bytes
    content_type: str


@dataclass(frozen=True)
class Original:
    path: Path
    content_type: str
    byte_length: int
    content_md5: str


@contextmanager
def open_source(source):
    if isinstance(source, MediaBytes):
        mime, file = source.content_type, BytesIO(source.content)
    elif isinstance(source, Path):
        # Internal callers may upload private exports without publishing them under /media/.
        mime = "application/x-subrip" if source.suffix.lower() == ".srt" else (mimetypes.guess_type(source.name)[0] or "application/octet-stream")
        file = source.open("rb")
    elif source.startswith("data:"):
        header, separator, encoded = source.partition(",")
        if not separator or not header.endswith(";base64"):
            raise VideoProviderError("参考素材编码无效")
        try:
            file = BytesIO(base64.b64decode(encoded, validate=True))
        except (ValueError, binascii.Error):
            raise VideoProviderError("参考素材编码无效") from None
        mime = header[5:-7]
    else:
        root = Path(settings.MEDIA_PATH).resolve()
        path = (root / source.removeprefix("/media/")).resolve()
        if not source.startswith("/media/") or not path.is_relative_to(root) or not path.is_file():
            raise VideoProviderError("本地参考素材不存在")
        mime = "application/x-subrip" if path.suffix.lower() == ".srt" else (mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        file = path.open("rb")
    with file:
        yield mime, file


def inline_local_image(source):
    with open_source(source) as (mime, stream):
        if not mime.startswith("image/"):
            raise VideoProviderError("参考图需要图片文件")
        return f"data:{mime};base64," + base64.b64encode(stream.read()).decode()


class OriginalWriter:
    def __init__(self, file, mime):
        mime = mime.partition(";")[0].strip().lower()
        if mime.split("/", 1)[0] not in {"image", "video", "audio"} and mime not in {"application/x-subrip", "text/srt"}:
            raise VideoProviderError("仅模型使用的图片、视频、音频和 SRT 字幕可申请临时上传")
        self.content_type = MIME_ALIASES.get(mime, mime)
        self.file = file
        self.digest = sha256()
        self.checksum = md5(usedforsecurity=False)
        self.size = 0

    def write(self, chunk):
        self.size += len(chunk)
        if self.size > MAX_UPLOAD_BYTES:
            raise VideoProviderError("参考素材超过 CAT 单文件上传上限")
        self.file.write(chunk)
        self.digest.update(chunk)
        self.checksum.update(chunk)

    def finish(self):
        if not self.size:
            raise VideoProviderError("参考素材为空")
        self.file.close()
        temp = Path(self.file.name)
        dest = temp.with_name(self.digest.hexdigest())
        if not dest.exists():
            temp.replace(dest)
        checksum = base64.b64encode(self.checksum.digest()).decode()
        return Original(dest, self.content_type, self.size, checksum)


@contextmanager
def original_writer(directory, mime):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False) as file:
        try:
            yield OriginalWriter(file, mime)
        finally:
            file.close()
            Path(file.name).unlink(missing_ok=True)


def retain_original(source, directory):
    with open_source(source) as (mime, stream), original_writer(directory, mime) as writer:
        while chunk := stream.read(BLOCK):
            writer.write(chunk)
        return writer.finish()


async def retain_remote(source, directory):
    # Resolve each redirect before connecting. Use the checked IP and verify TLS against its hostname.
    for _ in range(MAX_SOURCE_REDIRECTS + 1):
        parts = urlsplit(source)
        if parts.username is not None or parts.password is not None:
            raise VideoProviderError("远程参考素材地址不能包含账号凭据")
        target = await validate_and_resolve_url(source, allow_local=False)
        async with httpx.AsyncClient(timeout=300, follow_redirects=False, trust_env=False) as http:
            async with http.stream("GET", build_url_with_ip(target),
                                   headers={"Host": parts.netloc},
                                   extensions={"sni_hostname": target.hostname}) as response:
                if response.has_redirect_location:
                    source = urljoin(source, response.headers["location"])
                    continue
                response.raise_for_status()
                mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if mime in {"", "application/octet-stream"}:
                    mime = mimetypes.guess_type(parts.path)[0] or mime
                with original_writer(directory, mime) as writer:
                    async for chunk in response.aiter_bytes(BLOCK):
                        await asyncio.to_thread(writer.write, chunk)
                    return writer.finish()
    raise VideoProviderError("远程参考素材重定向次数过多")


async def file_chunks(path):
    with path.open("rb") as src:
        while chunk := await asyncio.to_thread(src.read, BLOCK):
            yield chunk


def trusted_oss_upload(url, media_ref):
    parts = urlsplit(url)
    ref_path = urlsplit(media_ref).path
    if parts.username or parts.password or parts.fragment or not parts.hostname:
        return False
    if (
        parts.scheme == "https"
        and (
            re.fullmatch(r"[a-z0-9-]+\.oss-[a-z0-9-]+\.aliyuncs\.com", parts.hostname)
            or re.fullmatch(r"[a-z0-9.-]+\.r2\.cloudflarestorage\.com", parts.hostname)
        )
        and parts.port in (443, None)
        and (parts.path == ref_path or parts.path.endswith(ref_path))
    ):
        return True
    if (
        parts.scheme == "http"
        and parts.hostname in {"127.0.0.1", "localhost", "::1"}
        and parts.path.endswith(ref_path)
    ):
        return True
    return False


def cat_api_base_url(base_url: str) -> str:
    """Use the CAT API root for uploads even when a model has a native operation URL."""
    parts = urlsplit(base_url)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or not (
        parts.scheme == "https" or parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise VideoProviderError("本地猫影的平台地址无效")
    return cat_api_root(base_url)


class StudioMediaClient:
    def __init__(self, base_url, api_key, team_id):
        suppress_signed_queries()
        self.base_url = cat_api_base_url(base_url)
        self.endpoint = self.base_url + "/media/uploads"
        self.api_key = api_key
        root = Path(settings.STUDIO_MEDIA_CACHE_PATH).resolve()
        if root.is_relative_to(Path(settings.MEDIA_PATH).resolve()):
            raise VideoProviderError("本地素材缓存需位于公开媒体目录之外")
        # Preserve the cache namespace used by existing installations.
        account = sha256(f"{self.base_url}/studio/media-lease\0{api_key}\0{team_id}".encode()).hexdigest()
        self.directory = root / account

    @staticmethod
    def private_ref(value):
        return isinstance(value, str) and re.fullmatch(
            r"https://cat-media\.invalid/studio-temporary/v1/[1-9][0-9]*/[a-f0-9]{32}\.[a-z0-9]{2,5}", value)

    async def resolve(self, source):
        if self.private_ref(source):
            return source
        originals = self.directory / "originals"
        if isinstance(source, str) and source.startswith(("https://", "http://")):
            try:
                obj = await retain_remote(source, originals)
            except (httpx.HTTPError, ValueError, OSError):
                raise VideoProviderError("远程参考素材读取失败") from None
        else:
            try:
                obj = await asyncio.to_thread(retain_original, source, originals)
            except OSError:
                raise VideoProviderError("本地参考素材读取或暂存失败") from None
        identity = sha256((obj.path.name + "\0" + obj.content_type).encode()).hexdigest()
        cache = self.directory / (identity + ".json")
        lock = _locks.setdefault(str(cache), asyncio.Lock())
        try:
            async with lock, httpx.AsyncClient(timeout=300, follow_redirects=False) as http:
                if cache.exists():
                    try:
                        saved = json.loads(cache.read_text())
                    except (OSError, ValueError):
                        saved = {}
                    if not isinstance(saved, dict):
                        saved = {}
                    url = saved.get("url", "")
                    if saved.get("expires_at", 0) > time.time() + 60 and self.private_ref(url):
                        return url
                result = await http.post(self.endpoint, headers={"Authorization":"Bearer "+self.api_key}, json={
                    "content_type":obj.content_type, "byte_length":obj.byte_length, "content_md5":obj.content_md5})
                if result.status_code != 200:
                    raise VideoProviderError(f"平台未签发本地素材上传凭证（HTTP {result.status_code}）")
                ticket = result.json()
                put = ticket["upload_url"]
                ref = ticket.get("media_ref")
                if not self.private_ref(ref):
                    raise VideoProviderError("平台上传票据缺少有效的 media_ref")
                if not trusted_oss_upload(put, ref):
                    raise VideoProviderError("平台上传票据的 OSS 地址与 media_ref 不匹配")
                response = await http.put(put, headers=ticket["headers"], content=file_chunks(obj.path))
                if response.status_code not in (200, 201, 204):
                    raise VideoProviderError(f"参考素材直传失败（HTTP {response.status_code}）")
                with NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as file:
                    temporary = Path(file.name)
                    try:
                        json.dump({"url":ref, "expires_at":int(ticket["expires_at"])},file)
                        file.close()
                        temporary.replace(cache)
                    finally:
                        temporary.unlink(missing_ok=True)
                return ref
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            raise VideoProviderError("本地参考素材直传失败") from None


def studio_client(team_id, *, base_url=None, api_key=None):
    if settings.DEPLOYMENT_ROLE != "studio":
        return None
    if api_key and api_key.startswith(("nv_", "sk-")) and base_url:
        return StudioMediaClient(base_url, api_key, team_id)
    if not base_url and not api_key and settings.STUDIO_PLATFORM_BASE_URL and settings.STUDIO_PLATFORM_API_KEY:
        return StudioMediaClient(settings.STUDIO_PLATFORM_BASE_URL, settings.STUDIO_PLATFORM_API_KEY, team_id)
    return None

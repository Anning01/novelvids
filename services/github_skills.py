"""Download and normalize Skill folders directly from public GitHub repositories."""

from dataclasses import dataclass
import io
import posixpath
import re
import stat
from urllib.parse import unquote, urljoin, urlsplit
import zipfile

import httpx
import yaml

from utils.skill_package import (
    LINK,
    MAX_ARCHIVE_BYTES,
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_PACKAGE_BYTES,
    PACKAGE_LIMITS,
    SkillPackage,
    package_file,
    relative_target,
    validate_file_path,
)

ALLOWED_GITHUB_HOSTS = frozenset({'github.com', 'codeload.github.com', 'api.github.com'})
_SEGMENT_RE = re.compile(r'^[A-Za-z0-9_.-]{1,100}$')
_SHORTHAND_RE = re.compile(r'^([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})(?:/(.+))?$')


@dataclass(frozen=True)
class GithubSkillLocator:
    owner: str
    repo: str
    ref: str | None = None
    subpath: str = ''
    raw_tail: str = ''


def _clean_subpath(raw: str) -> str:
    cleaned = unquote(raw or '').strip().strip('/')
    if not cleaned:
        return ''
    parts = [part for part in cleaned.split('/') if part]
    if any(part in ('.', '..') or '\\' in part or ':' in part for part in parts):
        raise ValueError('GitHub 技能路径无效，不能包含上级目录跳转')
    if parts[-1].lower() == 'skill.md':
        parts = parts[:-1]
    return '/'.join(parts)


def parse_github_skill_locator(raw_url: str) -> GithubSkillLocator:
    text = (raw_url or '').strip()
    if not text:
        raise ValueError('请输入 GitHub 仓库或 Skill 子目录链接')

    if '://' not in text and not text.startswith('//'):
        shorthand = _SHORTHAND_RE.fullmatch(text.removesuffix('.git'))
        if not shorthand:
            raise ValueError('请输入有效的 GitHub 仓库链接（如 https://github.com/owner/repo）')
        owner, repo, tail = shorthand[1], shorthand[2].removesuffix('.git'), shorthand[3] or ''
        return GithubSkillLocator(owner=owner, repo=repo, subpath=_clean_subpath(tail))

    parsed = urlsplit(text)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or parsed.username or parsed.password or host not in {'github.com', 'codeload.github.com'}:
        raise ValueError('仅支持从 https://github.com 公开仓库导入 Skill')

    segments = [unquote(part) for part in parsed.path.split('/') if part]
    if len(segments) < 2:
        raise ValueError('请输入包含 owner/repo 的 GitHub 链接')
    owner, repo = segments[0], segments[1].removesuffix('.git')
    if not _SEGMENT_RE.fullmatch(owner) or not _SEGMENT_RE.fullmatch(repo) or owner in {'.', '..'} or repo in {'.', '..'}:
        raise ValueError('GitHub 仓库名称格式无效')

    if host == 'codeload.github.com':
        # Format: /{owner}/{repo}/zip/{ref...}
        if len(segments) < 4 or segments[2] not in {'zip', 'legacy.zip'}:
            raise ValueError('不支持该 GitHub 下载链接格式')
        ref = '/'.join(segments[3:])
        return GithubSkillLocator(owner=owner, repo=repo, ref=ref)

    if len(segments) == 2:
        return GithubSkillLocator(owner=owner, repo=repo)

    kind = segments[2]
    rest = segments[3:]
    if kind in {'tree', 'blob'}:
        if not rest:
            return GithubSkillLocator(owner=owner, repo=repo)
        ref = rest[0]
        subpath = _clean_subpath('/'.join(rest[1:]))
        raw_tail = '/'.join(rest)
        return GithubSkillLocator(owner=owner, repo=repo, ref=ref, subpath=subpath, raw_tail=raw_tail)
    if kind == 'archive' and rest:
        archive_ref = '/'.join(rest)
        for suffix in ('.zip', '.tar.gz'):
            if archive_ref.endswith(suffix):
                archive_ref = archive_ref[:-len(suffix)]
        return GithubSkillLocator(owner=owner, repo=repo, ref=archive_ref or 'HEAD')

    # Fallback: treat https://github.com/owner/repo/sub/dir as subpath on default branch.
    return GithubSkillLocator(owner=owner, repo=repo, subpath=_clean_subpath('/'.join(segments[2:])))


async def _fetch_limited_bytes(client: httpx.AsyncClient, url: str, *, max_bytes: int) -> tuple[int, bytes]:
    current = url
    for _ in range(4):
        parsed = urlsplit(current)
        if parsed.scheme != 'https' or (parsed.hostname or '').lower() not in ALLOWED_GITHUB_HOSTS:
            raise ValueError('GitHub 下载重定向地址不在安全白名单内')
        async with client.stream('GET', current, headers={'User-Agent': 'NovelVids-SkillImporter/1.0'}) as response:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get('location')
                if not location:
                    raise ValueError('GitHub 下载重定向无效')
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                return response.status_code, b''
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes(65536):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError('GitHub 仓库压缩包超过 20 MB 上限，请指定更小的 Skill 仓库')
                chunks.append(chunk)
            return 200, b''.join(chunks)
    raise ValueError('GitHub 下载重定向次数过多')


async def _resolve_branch_split(client: httpx.AsyncClient, locator: GithubSkillLocator) -> GithubSkillLocator | None:
    if not locator.raw_tail or '/' not in locator.raw_tail:
        return None
    api_url = f'https://api.github.com/repos/{locator.owner}/{locator.repo}/branches?per_page=100'
    status, payload = await _fetch_limited_bytes(client, api_url, max_bytes=1024 * 1024)
    if status != 200 or not payload:
        return None
    import json
    try:
        branches = json.loads(payload.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(branches, list):
        return None
    tail = locator.raw_tail.strip('/')
    names = sorted(
        (item['name'] for item in branches if isinstance(item, dict) and isinstance(item.get('name'), str)),
        key=len,
        reverse=True,
    )
    for branch in names:
        if tail == branch:
            return GithubSkillLocator(owner=locator.owner, repo=locator.repo, ref=branch, subpath='')
        if tail.startswith(branch + '/'):
            rest = _clean_subpath(tail[len(branch) + 1:])
            return GithubSkillLocator(owner=locator.owner, repo=locator.repo, ref=branch, subpath=rest)
    return None


def _slugify_skill_name(raw_name: object, fallback: str) -> str:
    candidate = str(raw_name or '').strip().lower()
    slug = re.sub(r'[^a-z0-9]+', '-', candidate).strip('-')
    if not slug:
        slug = re.sub(r'[^a-z0-9]+', '-', fallback.lower()).strip('-') or 'github-skill'
    return slug[:64].strip('-') or 'github-skill'


def _extract_fallback_description(body: str, fallback_name: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or stripped.startswith('```') or stripped.startswith('---'):
            continue
        cleaned = re.sub(r'^[>*+-]\s*', '', stripped).strip()
        if cleaned:
            return cleaned[:1024]
    return f'从 GitHub 导入的 {fallback_name} 技能包'[:1024]


def _normalize_skill_markdown(content: str, fallback_name: str) -> tuple[str, str]:
    """Ensure SKILL.md frontmatter conforms to SkillPackage constraints while preserving display name."""
    text = content.lstrip('\ufeff')
    lines = text.splitlines(keepends=True)
    metadata: dict = {}
    body = text
    if lines and lines[0].strip() == '---':
        end = next((idx for idx, line in enumerate(lines[1:], 1) if line.strip() == '---'), None)
        if end is not None and sum(len(line) for line in lines[:end]) <= 16384:
            try:
                parsed = yaml.safe_load(''.join(lines[1:end]))
                if isinstance(parsed, dict):
                    metadata = dict(parsed)
                    body = ''.join(lines[end + 1:])
            except (yaml.YAMLError, RecursionError):
                metadata = {}
    raw_name = str(metadata.get('name') or '').strip()
    display_name = raw_name or fallback_name or 'github-skill'
    metadata['name'] = _slugify_skill_name(raw_name, fallback_name)
    raw_desc = str(metadata.get('description') or '').strip()
    metadata['description'] = (raw_desc[:1024] if raw_desc else _extract_fallback_description(body, display_name))
    header = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False).strip()
    return f'---\n{header}\n---\n{body if body.startswith(chr(10)) else chr(10) + body}', display_name[:100]


def _sanitize_external_markdown_links(files: list[dict]) -> list[dict]:
    """Convert broken out-of-folder relative Markdown links (common in monorepo skills) into plain text."""
    known = {item['path'] for item in files}

    def has_target(target: str) -> bool:
        if target in known:
            return True
        prefix = target.rstrip('/') + '/'
        return any(path.startswith(prefix) for path in known)

    sanitized: list[dict] = []
    for item in files:
        if item.get('encoding', 'utf-8') != 'utf-8' or not item['path'].lower().endswith('.md'):
            sanitized.append(item)
            continue
        source_path = item['path']

        def replace_link(match: re.Match[str]) -> str:
            raw_target = (match[2] or match[3] or '').strip('<>')
            url = urlsplit(raw_target)
            if url.scheme or url.netloc or not url.path:
                return match[0]
            try:
                resolved = relative_target(source_path, raw_target)
            except ValueError:
                resolved = None
            if resolved is not None and has_target(resolved):
                return match[0]
            label = match[1][:-1].lstrip('!').strip('[]') or raw_target
            return f'{label} (`{raw_target}`)'

        sanitized.append({**item, 'content': LINK.sub(replace_link, item['content'])})
    return sanitized


def extract_github_skill_package(archive_bytes: bytes, *, subpath: str = '', fallback_name: str = 'github-skill') -> tuple[SkillPackage, str]:
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ValueError('压缩包最多 20 MB')
    clean_sub = _clean_subpath(subpath)
    prefix_filter = f'{clean_sub}/' if clean_sub else ''
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            entries = archive.infolist()
            raw_files: list[dict] = []
            total = 0
            for entry in entries:
                if '\0' in entry.orig_filename:
                    raise ValueError('文件路径无效，请使用技能目录内的相对路径')
                full_path = entry.filename.rstrip('/')
                validate_file_path(full_path)
                parts = full_path.split('/')
                if '__MACOSX' in parts or parts[-1] == '.DS_Store' or '.git' in parts:
                    continue
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    continue
                if entry.is_dir():
                    continue
                # Strip GitHub's single top-level "{repo}-{ref}/" archive directory when present.
                rel_after_top = '/'.join(parts[1:]) if len(parts) > 1 else full_path
                if prefix_filter:
                    if not rel_after_top.startswith(prefix_filter):
                        continue
                    rel_path = rel_after_top[len(prefix_filter):]
                else:
                    rel_path = rel_after_top
                if not rel_path:
                    continue
                total += entry.file_size
                if entry.file_size > MAX_FILE_BYTES or total > MAX_PACKAGE_BYTES or len(raw_files) >= MAX_FILES:
                    raise ValueError('目标目录文件过多或超过 20 MB 上限，请粘贴具体 Skill 子目录链接')
                if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError('GitHub 压缩包格式不受支持')
                with archive.open(entry) as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                if rel_path.split('/')[-1].lower() == 'skill.md':
                    rel_parts = rel_path.split('/')
                    rel_parts[-1] = 'SKILL.md'
                    rel_path = '/'.join(rel_parts)
                raw_files.append(package_file(rel_path, content, executable=bool(mode & 0o111)))
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError):
        raise ValueError('下载的 GitHub 压缩包无效，请检查链接是否正确') from None

    if not raw_files:
        if clean_sub:
            raise ValueError(f'在仓库中未找到子目录：{clean_sub}')
        raise ValueError('仓库为空或未找到可导入文件')

    roots = [item['path'][:-len('SKILL.md')] for item in raw_files if item['path'].split('/')[-1] == 'SKILL.md']
    if not roots:
        raise ValueError('目标目录中未找到 SKILL.md，请确认该 GitHub 目录是一个 Skill 包')

    depth = min(root.count('/') for root in roots)
    candidates = sorted(root for root in roots if root.count('/') == depth)
    if len(candidates) > 1:
        examples = '、'.join(root.rstrip('/') for root in candidates[:5])
        raise ValueError(f'该仓库包含多个 Skill（{examples}），请粘贴具体子目录链接')

    chosen_root = candidates[0]
    scoped = [
        {**item, 'path': item['path'][len(chosen_root):]}
        for item in raw_files
        if item['path'].startswith(chosen_root) and item['path'][len(chosen_root):]
    ]
    folder_hint = (clean_sub.split('/')[-1] if clean_sub else chosen_root.rstrip('/').split('/')[-1]) or fallback_name
    normalized_files: list[dict] = []
    display_name = folder_hint
    for item in scoped:
        if item['path'] == 'SKILL.md' and item.get('encoding', 'utf-8') == 'utf-8':
            norm_content, display_name = _normalize_skill_markdown(item['content'], folder_hint)
            normalized_files.append({**item, 'content': norm_content})
        else:
            normalized_files.append(item)
    normalized_files = _sanitize_external_markdown_links(normalized_files)
    package = SkillPackage(normalized_files)
    package.linked_paths()
    return package, display_name


async def download_github_skill(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    locator = parse_github_skill_locator(url)
    ref = locator.ref or 'HEAD'
    codeload_url = f'https://codeload.github.com/{locator.owner}/{locator.repo}/zip/{ref}'
    timeout = httpx.Timeout(30.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=transport) as client:
        status, archive = await _fetch_limited_bytes(client, codeload_url, max_bytes=MAX_ARCHIVE_BYTES)
        if status == 404 and locator.raw_tail:
            resolved = await _resolve_branch_split(client, locator)
            if resolved is not None and resolved.ref:
                locator = resolved
                retry_url = f'https://codeload.github.com/{locator.owner}/{locator.repo}/zip/{locator.ref}'
                status, archive = await _fetch_limited_bytes(client, retry_url, max_bytes=MAX_ARCHIVE_BYTES)
    if status == 404:
        raise ValueError('未找到该 GitHub 仓库或分支，请确认仓库为公开状态且链接正确')
    if status != 200 or not archive:
        raise ValueError(f'从 GitHub 下载失败（HTTP {status}），请稍后重试')

    fallback = (locator.subpath.split('/')[-1] if locator.subpath else locator.repo) or 'github-skill'
    package, display_name = extract_github_skill_package(archive, subpath=locator.subpath, fallback_name=fallback)
    return {
        'name': display_name or package.metadata['name'],
        'slug': package.metadata['name'],
        'description': package.metadata['description'][:1000],
        'files': package.files,
        'instructions': package.body,
        'references': [],
        'is_active': True,
        'limits': PACKAGE_LIMITS,
        'source_url': f'https://github.com/{locator.owner}/{locator.repo}' + (
            f'/tree/{locator.ref or "HEAD"}/{locator.subpath}' if locator.subpath else ''
        ),
    }

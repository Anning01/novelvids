"""Public release metadata shared by the API, frontend build and host updater."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RELEASE_FILE = ROOT / "release.json"
LOCAL = json.loads(_RELEASE_FILE.read_text(encoding="utf-8"))
_LOCAL_MTIME = _RELEASE_FILE.stat().st_mtime
TAG = re.compile(r"v(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
REPO = "Anning01/novelvids"


def refresh_local_release() -> dict:
    """Reload release.json in-place when modified on disk."""
    global _LOCAL_MTIME
    try:
        mtime = _RELEASE_FILE.stat().st_mtime
        if mtime != _LOCAL_MTIME:
            fresh = json.loads(_RELEASE_FILE.read_text(encoding="utf-8"))
            LOCAL.clear()
            LOCAL.update(fresh)
            _LOCAL_MTIME = mtime
    except OSError:
        pass
    return LOCAL


def git_runtime_info() -> dict:
    """Return local git branch/commit info when running from a source checkout."""
    git_dir = ROOT / ".git"
    if not git_dir.exists():
        mode = "release" if LOCAL.get("source_archive") else "source"
        return {"mode": mode, "branch": "", "commit": str(LOCAL.get("source_commit") or "")[:8]}
    branch = ""
    commit = ""
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short=8", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return {"mode": "source", "branch": branch, "commit": commit}


def git_contains_commit(commit_sha: str | None) -> bool:
    """Return True when running from a Git checkout whose HEAD already contains commit_sha."""
    sha = str(commit_sha or "").strip()
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
        return False
    if not (ROOT / ".git").exists():
        return False
    try:
        res = subprocess.run(
            ["git", "merge-base", "--is-ancestor", sha, "HEAD"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def resolve_installed_version(latest: dict | None = None) -> str:
    """Resolve effective installed version, promoting source checkouts when HEAD includes latest release commit."""
    installed_ver = str(LOCAL.get("version") or "0.0.0")
    if not latest or not latest.get("version") or not latest.get("source_commit"):
        return installed_ver
    try:
        if version_key(latest["version"]) > version_key(installed_ver) and git_contains_commit(latest.get("source_commit")):
            return str(latest["version"])
    except ValueError:
        pass
    return installed_ver


def version_key(version):
    cleaned = str(version or "").strip()
    if cleaned.startswith(("v", "V")):
        cleaned = cleaned[1:]
    match = TAG.fullmatch("v" + cleaned)
    if match is None:
        raise ValueError("Invalid release version")
    return tuple(map(int, match.groups()))

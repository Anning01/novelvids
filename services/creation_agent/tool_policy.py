"""Declarative tool classification and Yingce-style per-tool consecutive repair tracking."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from utils.messages import localized_message

ToolKind = Literal["control", "read", "write", "media"]

CONVERSATION_TOOL_REPAIR_LIMIT = 3
CONVERSATION_READ_LOOP_LIMIT = 4
CONVERSATION_SAME_ERROR_LIMIT = 5
CONVERSATION_TURN_WRITE_FAILURE_LIMIT = 8
CONVERSATION_SAME_READ_ERROR_LIMIT = 4

TOOL_POLICIES: dict[str, ToolKind] = {
    # Control & capability discovery
    "list_available_skills": "control",
    "read_skill": "control",
    "remember_creation_constraints": "control",
    # Read & observation tools (never consume write repair allowance)
    "read_file": "read",
    "ls": "read",
    "glob": "read",
    "grep": "read",
    "get_creation_context": "read",
    "query_creation_objects": "read",
    "get_creation_prompt_rules": "read",
    "read_creation_objects": "read",
    "read_creation_history": "read",
    "read_episode_script": "read",
    "read_uploaded_attachment": "read",
    "read_storyboard_sheet": "read",
    "read_story_memory": "read",
    "get_production_context": "read",
    # Structured business write tools (per-tool consecutive repair limit = 3, reset on success)
    "create_episode": "write",
    "import_uploaded_document": "write",
    "update_project_profile": "write",
    "revise_episode_script": "write",
    "apply_creation_changes": "write",
    "patch_creation_prompts": "write",
    "create_creation_setting": "write",
    "link_scene_references": "write",
    "revise_creation_object": "write",
    "undo_creation_change": "write",
    "update_image_prompt": "write",
    "update_storyboard_prompt": "write",
    # Asynchronous media & production submission tools
    "submit_production": "media",
    "edit_storyboard_sheet": "media",
    "modify_creation_image": "media",
}

_URL_PATTERN = re.compile(r"https?://\S+")
_INTERNAL_ID_PATTERN = re.compile(
    r"(?i)\b(?:scene_id|asset_id|asset_type|target_id|change_id|chapter_id|variant_refs|variant_bindings|client_ref|episode_number|attachment_id)\b"
)


def tool_kind(name: str | None) -> ToolKind:
    """Return the declarative kind of a tool; unknown/hallucinated names are bounded as writes."""
    return TOOL_POLICIES.get(name or "", "write")


def is_observation_tool(name: str | None) -> bool:
    """Observation/control tools report business state and never consume write repair quota."""
    return tool_kind(name) in {"read", "control"} and name != "remember_creation_constraints"


def is_read_only_allowed(name: str) -> bool:
    """Only non-mutating read & discovery tools are exposed when write_scope == 'read_only'."""
    return is_observation_tool(name)


def sanitize_tool_error_for_user(raw_error: str) -> str:
    """Convert a tool validation message into safe, human-readable user copy without internal tokens."""
    text = (raw_error or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    if text.startswith("[{") and ("'type':" in text or '"type":' in text):
        if "missing" in lowered or "field required" in lowered:
            return localized_message("模型提交的参数缺少必填项")
        if "extra_forbidden" in lowered:
            return localized_message("模型提交了未定义的参数字段")
        return localized_message("模型提交的工具参数格式未通过校验")
    if any(token in lowered for token in ("traceback", "api_key", "authorization", "bearer ", "sk-", "openai")):
        return ""
    cleaned = _URL_PATTERN.sub("", text).strip()
    cleaned = cleaned.split("\n", 1)[0].strip()
    if _INTERNAL_ID_PATTERN.search(cleaned):
        head = re.split(r"[（(；;]", cleaned, maxsplit=1)[0].strip()
        if head and not _INTERNAL_ID_PATTERN.search(head):
            cleaned = head
        else:
            return localized_message("模型提交的对象参数未通过校验")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip("，。；、 ") + "…"
    return cleaned


class ConversationToolRepairTracker:
    """Track consecutive tool failures per tool within one turn; reset a tool's counter on recovery.

    When a tool hits its consecutive limit, we record `exhausted_error` and let the tool node
    finish emitting its `ToolMessage` into the LangGraph checkpoint first; `raise_if_exhausted()`
    then aborts cleanly before the next model request so no dangling `tool_calls` corrupt the
    conversation checkpoint and no extra paid LLM request is sent.
    """

    def __init__(
        self,
        *,
        repair_root: str | None,
        message_id: int,
        write_limit: int = CONVERSATION_TOOL_REPAIR_LIMIT,
        read_limit: int = CONVERSATION_READ_LOOP_LIMIT,
        same_error_limit: int = CONVERSATION_SAME_ERROR_LIMIT,
        turn_write_failure_limit: int = CONVERSATION_TURN_WRITE_FAILURE_LIMIT,
        same_read_error_limit: int = CONVERSATION_SAME_READ_ERROR_LIMIT,
    ):
        self.repair_root = repair_root
        self.message_id = message_id
        self.write_limit = max(1, write_limit)
        self.read_limit = max(2, read_limit)
        self.same_error_limit = max(self.write_limit, same_error_limit)
        self.turn_write_failure_limit = max(self.same_error_limit, turn_write_failure_limit)
        self.same_read_error_limit = max(2, same_read_error_limit)
        self.write_failures: dict[str, int] = {}
        self.read_failures: dict[str, int] = {}
        self.signature_failures: dict[str, int] = {}
        self.read_signature_failures: dict[str, int] = {}
        self.total_write_failures: int = 0
        self.exhausted_error: str | None = None

    def record_success(self, tool_name: str) -> None:
        self.write_failures.pop(tool_name, None)
        self.read_failures.pop(tool_name, None)

    def raise_if_exhausted(self) -> None:
        if self.exhausted_error is not None:
            from services.creation_agent.reliability import RepairExhausted

            err = self.exhausted_error
            raise RepairExhausted(err)

    @staticmethod
    def _error_signature(tool_name: str, raw_error: str) -> str:
        text = (raw_error or "").strip().split("\n", 1)[0]
        normalized = re.sub(r"\d+(?:\.\d+)?", "#", text)
        normalized = re.sub(r"'[^']{1,48}'", "'*'", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        return f"{tool_name}:{normalized[:240]}"

    @staticmethod
    def _issue(tool_name: str, raw_error: str) -> dict:
        lowered = raw_error.lower()
        code = (
            "json_invalid"
            if any(marker in lowered for marker in ("invalid json", "json_invalid"))
            else "tool_validation"
        )
        return {
            "tool": tool_name,
            "code": code,
            "detail_hash": hashlib.sha256(raw_error.encode("utf-8", errors="ignore")).hexdigest(),
        }

    @staticmethod
    def _exhausted_message(raw_error: str) -> str:
        reason = sanitize_tool_error_for_user(raw_error)
        prefix = localized_message("本次自动修复已结束")
        if reason:
            return f"{prefix}：{reason}。{localized_message('已保存的修改仍有效，可调整描述后重试。')}"
        return localized_message("本次自动修复已结束，候选和调用记录已保留，可点击重置并重试。")

    async def record_failure(self, tool_name: str, raw_error: str) -> str:
        from services.creation_agent.reliability import (
            failure_checkpoint,
            mark_repair_exhausted,
            record_repair_attempt,
        )

        issue = self._issue(tool_name, raw_error)
        sig = self._error_signature(tool_name, raw_error)
        if is_observation_tool(tool_name):
            count = self.read_failures.get(tool_name, 0) + 1
            self.read_failures[tool_name] = count
            sig_count = self.read_signature_failures.get(sig, 0) + 1
            self.read_signature_failures[sig] = sig_count
            if count >= self.read_limit or sig_count >= self.same_read_error_limit:
                if self.repair_root:
                    await failure_checkpoint(self.repair_root, self.message_id, [issue], stage="conversation")
                    await mark_repair_exhausted(self.repair_root, [issue])
                self.exhausted_error = self._exhausted_message(raw_error)
            return raw_error

        count = self.write_failures.get(tool_name, 0) + 1
        self.write_failures[tool_name] = count
        sig_count = self.signature_failures.get(sig, 0) + 1
        self.signature_failures[sig] = sig_count
        self.total_write_failures += 1
        if self.repair_root:
            await failure_checkpoint(self.repair_root, self.message_id, [issue], stage="conversation")
            await record_repair_attempt(self.repair_root, [issue], attempt=max(count, sig_count))
        if (
            count >= self.write_limit
            or sig_count >= self.same_error_limit
            or self.total_write_failures >= self.turn_write_failure_limit
        ):
            if self.repair_root:
                await mark_repair_exhausted(self.repair_root, [issue])
            self.exhausted_error = self._exhausted_message(raw_error)
            return raw_error
        remaining = min(
            self.write_limit - count,
            self.same_error_limit - sig_count,
            self.turn_write_failure_limit - self.total_write_failures,
        )
        return f"{raw_error}（请按上述校验提示修正后重试，当前工具还剩 {remaining} 次自动修复机会）"

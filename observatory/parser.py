"""Normalize the structured portion of Codex rollout records."""

import math
import os
import re
from datetime import datetime
from pathlib import Path

from .tools import digest, tool_events


TOKEN_KEYS = (
    "input_tokens", "cached_input_tokens", "cache_write_input_tokens",
    "output_tokens", "reasoning_output_tokens", "total_tokens", "codex_rollout_budget_units",
)
KNOWN_OUTER = {
    "compacted", "world_state", "inter_agent_communication_metadata",
    "conversation_summary", "rollback", "context_compaction",
}
SAFE_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z")


def mapping(value):
    return value if isinstance(value, dict) else {}


def label(value):
    return value if isinstance(value, str) and SAFE_LABEL.fullmatch(value) and not value.startswith("/") else None


def identifier(value):
    return value if isinstance(value, str) and SAFE_ID.fullmatch(value) else None


def number(value):
    if type(value) is int and 0 <= value <= 2**63 - 1:
        return value
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    return None


def timestamp(value):
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo:
                return dt.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def token_values(data):
    return {key: n for key in TOKEN_KEYS if (n := number(mapping(data).get(key))) is not None}


def ordinal(value):
    return value if type(value) is int and value >= 0 else None


def metadata(payload):
    thread = identifier(payload.get("id")) or identifier(payload.get("thread_id"))
    if not thread:
        return None
    spawn = mapping(mapping(mapping(payload.get("source")).get("subagent")).get("thread_spawn"))
    parent = identifier(payload.get("parent_thread_id") or spawn.get("parent_thread_id"))
    fork = identifier(payload.get("forked_from_id"))
    session = identifier(payload.get("session_id"))
    cwd = payload.get("cwd")
    project = None
    if isinstance(cwd, str) and cwd:
        project = (Path(cwd).name or "root") + "-" + digest(os.path.normpath(cwd))[:8]
    source_kind = payload.get("thread_source")
    if source_kind == "guardian_review":
        role = "guardian"
    elif parent or source_kind == "subagent" or "subagent" in mapping(payload.get("source")):
        role = label(payload.get("agent_role") or spawn.get("agent_role"))
    elif source_kind == "user" or session == thread or payload.get("source") in ("cli", "vscode", "desktop", "appServer", "app_server"):
        role = "root"
    else:
        role = None
    return {
        "id": thread, "session": session,
        "parent": parent, "fork": fork, "role": role, "project": project,
        "version": label(payload.get("cli_version")),
    }


def limits(rate_limits):
    if not isinstance(rate_limits, dict):
        return
    bucket = label(rate_limits.get("limit_id"))
    for window in ("primary", "secondary"):
        part = mapping(rate_limits.get(window))
        used = number(part.get("used_percent"))
        if used is not None:
            yield {
                "bucket": bucket, "window": window, "used": used,
                "minutes": number(part.get("window_minutes")), "reset": number(part.get("resets_at")),
            }


class Parser:
    def __init__(self, state, counters):
        self.state = state
        self.counters = counters
        self.uncertain = False

    def parse(self, outer, payload, explicit_ordinal=None):
        """Yield normalized (kind, turn, data) observations, while updating the checkpoint."""
        state = self.state
        self.uncertain = False
        index = ordinal(explicit_ordinal)
        if index is None:
            index = state.get("ordinal", 0)
        state["ordinal"] = index + 1
        event = payload.get("type")
        if outer == "session_meta":
            if not state.get("thread"):
                meta = metadata(payload)
                if meta:
                    state["thread"] = meta["id"]
                    state["continuation"] = bool(index or payload.get("history_base"))
                    state["borrowed"] = bool(meta["parent"] or meta["fork"] or meta["role"] == "guardian")
                    state["cutoff"] = ordinal(payload.get("subagent_history_start_ordinal"))
                    yield "metadata", None, meta
                else:
                    self.counters["malformed"] += 1
            return
        thread = state.get("thread")
        if not thread:
            self.counters["unowned"] += 1
            return
        owner = identifier(payload.get("thread_id"))
        if (owner and owner != thread) or (outer == "token_usage_record" and owner != thread):
            self.counters["inherited"] += 1
            return
        explicit_turn = identifier(payload.get("turn_id"))
        root_turn = identifier(payload.get("root_turn_id"))
        if outer == "token_usage_record" or (outer == "event_msg" and event == "token_usage_record"):
            response = identifier(payload.get("response_id"))
            usage = token_values(payload.get("usage"))
            if response and usage and owner == thread:
                state["exact"] = True
                yield "usage", explicit_turn, {
                    "response": response, "model": label(payload.get("model")),
                    "root": root_turn, "usage": usage, "approx": False,
                }
            else:
                self.counters["malformed"] += 1
            return
        cutoff = state.get("cutoff")
        before_cutoff = not owner and (index < cutoff if cutoff is not None else bool(state.get("borrowed")))
        self.uncertain = before_cutoff or bool(not explicit_turn and not owner and state.get("uncertain_turn"))
        if self.uncertain:
            self.counters["candidates"] += 1
        attribution = mapping(payload.get("turn_attribution"))
        trigger = label(attribution.get("turn_trigger"))
        if outer == "event_msg" and event == "task_started" and explicit_turn:
            state["current"] = explicit_turn
            state["root"] = root_turn
            state["started"] = True
            state["uncertain_turn"] = before_cutoff
            yield "start", explicit_turn, {
                "root": root_turn or identifier(attribution.get("root_turn_id")),
                "parent_turn": identifier(attribution.get("parent_turn_id")),
                "trigger": trigger,
            }
            return
        if outer == "turn_context":
            if explicit_turn:
                if explicit_turn != state.get("current"):
                    state["started"] = False
                    state["root"] = root_turn
                state["current"] = explicit_turn
                state["uncertain_turn"] = before_cutoff
            yield "context", explicit_turn or state.get("current"), self.context(payload)
            return
        turn = explicit_turn or state.get("current")
        if outer == "event_msg":
            if event == "thread_settings_applied":
                yield "context", turn, self.context(mapping(payload.get("thread_settings")))
                return
            if event in ("task_complete", "turn_aborted", "turn_failed"):
                yield "end", turn, {
                    "status": {"task_complete": "completed", "turn_aborted": "aborted", "turn_failed": "failed"}[event],
                }
                if turn == state.get("current"):
                    state.pop("current", None)
                    state.pop("root", None)
                    state.pop("uncertain_turn", None)
                    state["started"] = False
                return
            if event == "token_count":
                yield from self.snapshot(payload, turn)
                return
        if outer in ("event_msg", "response_item"):
            emitted = False
            try:
                for kind, data in tool_events(outer, payload):
                    if kind in ("call", "result", "question", "link"):
                        data["id"] = identifier(data.get("id"))
                    if kind == "link":
                        data["child"] = identifier(data.get("child"))
                        if not data["child"]:
                            continue
                        for key in ("role", "action", "model", "effort"):
                            data[key] = label(data.get(key))
                    emitted = True
                    yield kind, turn, data
            except (TypeError, ValueError, AttributeError, KeyError):
                self.counters["malformed"] += 1
                return
            if not emitted:
                self.counters["ignored"] += 1
            return
        if outer not in KNOWN_OUTER:
            self.counters["unsupported"] += 1

    @staticmethod
    def context(payload):
        return {
            "model": label(payload.get("model")),
            "effort": label(payload.get("reasoning_effort") or payload.get("effort")),
            "tier": label(payload.get("service_tier")),
        }

    def snapshot(self, payload, turn):
        state = self.state
        if not state.get("borrowed") or state.get("cutoff") is not None:
            for part in limits(payload.get("rate_limits")):
                yield "limit", turn, part
        total = token_values(mapping(payload.get("info")).get("total_token_usage"))
        if not total:
            return
        previous = state.get("total")
        state["total"] = total
        if not turn or not state.get("started") or state.get("borrowed") or state.get("exact"):
            return
        if previous is None:
            if state.get("continuation"):
                return
            previous = {key: 0 for key in total}
        if any(total[key] < previous[key] for key in total.keys() & previous.keys()):
            self.counters["resets"] += 1
            return
        delta = {key: total[key] - previous[key] for key in total.keys() & previous.keys()}
        if any(value > 0 for value in delta.values()):
            yield "legacy_usage", turn, {
                "response": None, "model": None, "root": state.get("root"),
                "usage": delta, "approx": True,
            }

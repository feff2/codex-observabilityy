"""Whitelist structured observations. Commands, output and paths stay in memory."""
import hashlib
import json
import os
import re
import shlex


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def file_ids(paths, cwd=""):
    return sorted({"f-"+digest(os.path.normpath(os.path.join(cwd or "", path)))
                   for path in paths if isinstance(path, str) and path})


def command(text, parsed=(), cwd=""):
    if isinstance(text, list):
        text = text[-1] if len(text) > 2 and text[1] in ("-c", "-lc") else shlex.join(text)
    text = text or ""
    reads = [p.get("path") for p in parsed or [] if p.get("type") == "read"]
    category = "other"
    for name, pattern in (
        ("test", r"\b(pytest|unittest|vitest|jest|mocha|go test|cargo test|swift test|mvn test|gradlew test|(?:npm|yarn|pnpm|bun)(?: run)? test)\b"),
        ("lint", r"\b(ruff|mypy|pyright|eslint|lint|typecheck|tsc|clippy|flake8|prettier)\b"),
        ("build", r"\b(build|make|deploy|publish|xcodebuild|cmake|docker compose up)\b"),
        ("edit", r"\b(apply_patch|touch|mkdir|mv|cp|tee|sed -i|write_text|write_bytes)\b|(?<![2&])>{1,2}\s*[^& ]"),
        ("semantic", r"zvec[-_]grep"),
        ("research", r"\b(rg|grep|find|ls|tree|git (?:log|status|diff|show)|fd)\b"),
        ("read", r"\b(cat|head|tail|less|sed|nl|more)\b"),
    ):
        if re.search(pattern, text):
            category = name
            break
    if reads and category == "other":
        category = "read"
    if not reads and category == "read":
        # Conservative fallback for old command events without parsed_cmd.
        try:
            parts = shlex.split(text)
            if parts and parts[0] in ("cat", "head", "tail", "nl"):
                for arg in parts[1:]:
                    if any(ch in arg for ch in "|&;><$`"):
                        break
                    if not arg.startswith("-") and not arg.isnumeric():
                        reads.append(arg)
        except ValueError:
            pass
    return dict(name="shell", category=category, confidence="inferred", files=file_ids(reads, cwd),
                signature=digest(text))


# Code mode may only persist the JS envelope. Read static literals only, never evaluate JS.
NESTED = re.compile(
    r"""\btools\.(exec_command|apply_patch|view_image|web__run|\w*zvec\w*)\s*\(\s*"""
    r"""|\beval\(load\((?:"[^"]*"|'[^']*')\)\)\s*\(\s*"""
)
LITERAL = re.compile(r"""(?P<q>["'`])(?P<value>(?:\\.|(?!(?P=q)).)*)(?P=q)""", re.S)
COMMAND_KEY = re.compile(r"""\{\s*(?:["']?cmd["']?)\s*:\s*""")


def nested_operations(text):
    if not isinstance(text, str):
        return
    offset = 0
    while match := NESTED.search(text, offset):
        name = match[1]
        offset = match.end()
        if name == "exec_command":
            key = COMMAND_KEY.match(text, offset)
            if not key:
                continue
            offset = key.end()
        literal = LITERAL.match(text, offset)
        if literal:
            offset = literal.end()
        if name == "apply_patch":
            yield dict(name=name, category="edit", confidence="attempt")
        elif name == "web__run":
            yield dict(name="web_search", category="other", confidence="inferred")
        elif name and "zvec" in name:
            yield dict(name="zvec-grep", category="semantic", confidence="inferred")
        elif name == "view_image":
            yield dict(name=name, category="read", confidence="inferred")
        elif literal:
            op = command(literal["value"])
            if name or op["category"] != "other":
                yield op


def status(item):
    if item.get("exit_code") is not None:
        return "ok" if item["exit_code"] == 0 else "failed"
    value = item.get("status")
    if item.get("success") is False or value in ("failed", "declined", "denied", "error"):
        return "failed"
    if item.get("success") is True or value in ("completed", "success"):
        return "ok"


def operation(item):
    kind = item.get("type")
    if kind in ("CommandExecution", "exec_command_end"):
        return command(item.get("command"), item.get("parsed_cmd"), item.get("cwd"))
    if kind in ("FileChange", "patch_apply_end"):
        changes = item.get("changes") or {}
        paths = changes.keys() if isinstance(changes, dict) else [c.get("path") for c in changes]
        return dict(name="apply_patch", category="edit", files=file_ids(paths, item.get("cwd")),
                    confidence="confirmed" if status(item) == "ok" else "attempt")
    if kind == "McpToolCall":
        semantic = "zvec" in str(item.get("server")) or "zvec" in str(item.get("tool"))
        return dict(name="zvec-grep" if semantic else "MCP", category="semantic" if semantic else "other")
    if kind == "ImageView":
        return dict(name="view_image", category="read", files=file_ids([item.get("path")]))
    if kind == "WebSearch":
        return dict(name="web_search", category="other")


CATEGORIES = {
    "spawn_agent": "spawn", "send_message": "communication", "send_input": "communication",
    "followup_task": "communication", "interrupt_agent": "communication", "close_agent": "communication",
    "list_agents": "communication", "wait_agent": "wait", "wait": "wait", "sleep": "wait",
    "request_user_input": "communication", "request_user_input_async": "communication",
    "send_message_to_user_async": "communication", "apply_patch": "edit", "read_file": "read",
    "view_image": "read", "list_dir": "research", "grep_files": "research",
}


def tool_events(outer_type, payload):
    t = payload.get("type")
    call = payload.get("call_id") or payload.get("id")
    if outer_type == "response_item":
        if t in ("function_call", "custom_tool_call"):
            name = payload.get("name") or ""
            try:
                args = json.loads(payload.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {}
            except (TypeError, ValueError):
                args = {}
            if name in ("exec_command", "shell_command", "shell"):
                op = command(args.get("cmd") or args.get("command"), cwd=args.get("workdir"))
            elif "zvec" in name:
                op = dict(name="zvec-grep", category="semantic")
            elif name == "exec":
                # Code mode envelopes can contain multiple observed operations.
                op = dict(name="exec", category="wrapper", hints=list(nested_operations(payload.get("input"))))
            else:
                op = dict(name=name if name in CATEGORIES else "tool", category=CATEGORIES.get(name, "other"))
                if op["category"] == "edit":
                    op["confidence"] = "attempt"
                if op["category"] == "read":
                    op["files"] = file_ids([args.get("path") or args.get("file_path")])
            yield "call", dict(id=call, **op)
            if name.startswith("request_user_input"):
                yield "question", {"id": call}
        elif t in ("function_call_output", "custom_tool_call_output"):
            out = payload.get("output")
            code = re.search(r"(?:Process exited with code|Exit code:)\s*(-?\d+)", out[:250]) if isinstance(out, str) else None
            yield "result", {"id": call, "status": ("ok" if code[1] == "0" else "failed") if code else None}
        return
    if outer_type != "event_msg":
        return
    item = payload.get("item") if t == "item_completed" else payload
    if not isinstance(item, dict):
        return
    kind = item.get("type")
    call = item.get("id") or item.get("call_id")
    if kind in ("SubAgentActivity", "collab_agent_spawn_end", "collab_agent_interaction_end"):
        child = item.get("agent_thread_id") or item.get("new_thread_id") or item.get("receiver_thread_id")
        if child:
            yield "link", dict(id=call, child=child, role=item.get("agent_role") or item.get("receiver_agent_role"),
                               action=item.get("kind") or ("started" if "spawn" in kind else "interacted"),
                               model=item.get("model"), effort=item.get("reasoning_effort"))
    elif kind == "UserMessage":
        yield "user", {}
    elif kind == "AgentMessage":
        content = item.get("content") or []
        if isinstance(content, list) and any(isinstance(c, dict) and str(c.get("text", "")).rstrip().endswith("?") for c in content):
            yield "question", {"id": call, "inferred": True}
    elif op := operation(item):
        start, end = payload.get("started_at_ms"), payload.get("completed_at_ms")
        yield "call", dict(id=call, **op, status=status(item),
                           start_ms=start if type(start) is int and 0 < start < 10**14 else None,
                           end_ms=end if type(end) is int and 0 < end < 10**14 else None)

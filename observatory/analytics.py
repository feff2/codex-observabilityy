"""Build task projections from normalized, read-only observations."""
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import PureWindowsPath

import orjson

from .tools import digest

FIELDS = {"input": "input_tokens", "cached": "cached_input_tokens", "output": "output_tokens",
          "reasoning": "reasoning_output_tokens", "total": "total_tokens", "budget": "codex_rollout_budget_units"}


def tokens(rows):
    result = {}
    for key, field in FIELDS.items():
        values = [e["usage"][field] for e in rows if e["usage"].get(field) is not None]
        result[key] = sum(values) if values else None
    result["uncached"] = None
    if result["input"] is not None and result["cached"] is not None:
        result["uncached"] = sum(e["usage"]["input_tokens"] - e["usage"]["cached_input_tokens"]
                                 for e in rows if e["usage"].get("input_tokens") is not None
                                 and e["usage"].get("cached_input_tokens") is not None)
    result["responses"] = sum(not e.get("approx") for e in rows)
    result["estimates"] = sum(bool(e.get("approx")) for e in rows)
    measured = [e["usage"]["total_tokens"] for e in rows if not e.get("approx") and "total_tokens" in e["usage"]]
    result["measured_total"] = sum(measured) if measured else None
    return result


def breakdown(rows, key):
    groups = defaultdict(list)
    for e in rows:
        groups[e.get(key) or "unknown"].append(e)
    return sorted([dict(name=name, **tokens(group)) for name, group in groups.items()],
                  key=lambda b: b["total"] or 0, reverse=True)


def quota_history(limits):
    history, previous = [], {}
    for e in sorted(limits, key=lambda x: x["ts"]):
        key = (e.get("bucket"), e["window"])
        last = previous.get(key)
        delta = None
        if last and last.get("reset") == e.get("reset") and e.get("reset") and last.get("minutes") == e.get("minutes"):
            delta = round(e["used"] - last["used"], 5)
            if delta == 0 and last["ts"] == e["ts"]:
                continue
        history.append(dict(e, delta=delta))
        previous[key] = e
    return history


def normalize_calls(events):
    calls, results = {}, {}
    for n, event in enumerate(events):
        kind, cid = event["kind"], event.get("id")
        if kind == "result":
            results[cid] = event
        elif kind == "call":
            prev = calls.get(cid)
            call = dict(files=[], status=None, confidence=None) | event
            if prev:
                call["ts"] = min(prev["ts"], call["ts"])
                if prev.get("status") and not call.get("status"):
                    call = prev
            if call.get("start_ms"):
                call["ts"] = call["start_ms"] / 1000
            calls[cid or n] = call
    for call in calls.values():
        result = results.get(call.get("id"), {})
        call["status"] = call.get("status") or result.get("status")
        call["finished"] = call["end_ms"] / 1000 if call.get("end_ms") else result.get("ts")
    # Prefer observed completed operations. Infer nested calls only for tool families
    # without structured activity in this turn, keeping the envelope as evidence.
    structured = {c["name"] for c in calls.values()}
    inferred = []
    for call in calls.values():
        for i, hint in enumerate(call.pop("hints", [])):
            if hint["name"] not in structured:
                inferred.append(dict(call, id=f"{call['id']}.{i+1}", status=None) | hint)
    return list(calls.values()) + inferred


class Turn:
    def __init__(self, meta, tid, events, now):
        self.meta = meta
        self.tid = tid
        self.thread = meta["id"]
        self.parent = meta["parent"]
        self.first = next((e for e in events if e["kind"] == "start"), {})
        self.role = "guardian" if self.first.get("trigger") == "guardian_review" else meta["role"] or "unknown"
        self.start = self.first.get("ts", events[0]["ts"])
        end = next((e for e in reversed(events) if e["kind"] == "end"), {})
        self.end = end.get("ts")
        self.status = end.get("status") or ("running" if self.first and now - events[-1]["ts"] < 300 else
                                            "open" if self.first else "unknown")
        self.last = events[-1]["ts"]
        self.context = {}
        self.events = []
        self.rows = []
        self.calls = normalize_calls(events)
        for e in events + self.calls:
            if e["kind"] == "context":
                self.context.update({k: v for k, v in e.items() if v is not None})
                continue
            if e["kind"] in ("result", "call") and "finished" not in e:
                continue
            e.update(thread=self.thread, turn=tid, role=self.role)
            if e["kind"] == "usage":
                e.update(id=e.get("response"), effort=self.context.get("effort"), tier=self.context.get("tier"))
                e["day"] = date.fromtimestamp(e["ts"]).isoformat()
                self.rows.append(e)
            self.events.append(e)
        self.confidence = "approx" if any(e.get("approx") for e in self.rows) else (
            "partial" if not self.first or not self.rows or any(not e.get("model") for e in self.rows) else "direct")

    def agent(self):
        return dict(thread=self.thread, turn=self.tid, parent=self.parent, role=self.role,
                    start=self.start, end=self.end, status=self.status, confidence=self.confidence,
                    models=breakdown(self.rows, "model"), effort=self.context.get("effort"),
                    tier=self.context.get("tier"), context_model=self.context.get("model"), **tokens(self.rows))


def attribute(turns):
    """Prefer explicit parent edges. A root hint alone cannot disambiguate reuse."""
    links = defaultdict(list)
    roots = {}
    for key, turn in turns.items():
        if not turn.parent and turn.role == "root" and turn.tid:
            roots[key] = [turn]
        for e in turn.events:
            if e["kind"] == "link" and e.get("action") in ("started", "interacted"):
                links[e["child"]].append((key, e["ts"]))

    def resolve(turn, visited):
        key = (turn.thread, turn.tid)
        if key in roots:
            return key
        if key in visited or not turn.parent:
            return None
        visited.add(key)
        parent_turn = turn.first.get("parent_turn")
        if parent_turn:
            parent = turns.get((turn.parent, parent_turn))
        else:
            # A matching dispatch in a single parent turn and a consistent root are required.
            candidates = {k for k, ts in links[turn.thread] if k[0] == turn.parent and abs(ts - turn.start) <= 10}
            if len(candidates) != 1:
                return None
            parent = turns[candidates.pop()]
            hint = turn.first.get("root") or next((e.get("root") for e in turn.rows if e.get("root")), None)
            if not hint or hint != (parent.first.get("root") or parent.tid):
                return None
            if turn.confidence == "direct":
                turn.confidence = "linked"
        return resolve(parent, visited) if parent else None

    unassigned = []
    for key, turn in turns.items():
        if key not in roots:
            root = resolve(turn, set())
            if root:
                roots[root].append(turn)
            else:
                unassigned.append(turn)
    return roots, unassigned


def fraction(part, total):
    return part / total if part is not None and total else None


def implementation_tokens(turns, changes):
    results = dict(root_impl=None, delegated_impl=None, impl_tokens=None, delegated_impl_tokens=None,
                   impl_uncached_tokens=None, delegated_impl_uncached_tokens=None, delegated_impl_uncached=None)
    edited = {(c["thread"], c["turn"]) for c in changes}
    eligible = [t for t in turns if (t.thread, t.tid) in edited
                and t.role != "guardian" and (t.parent or t.role == "root")]
    if not eligible or any(not t.rows for t in eligible):
        return results
    usage = [(bool(t.parent), row["usage"]) for t in eligible for row in t.rows]
    if any(row.get("total_tokens") is None for _, row in usage):
        return results
    total = sum(row["total_tokens"] for _, row in usage)
    delegated = sum(row["total_tokens"] for child, row in usage if child)
    results.update(root_impl=fraction(total - delegated, total),
                   delegated_impl=fraction(delegated, total),
                   impl_tokens=total, delegated_impl_tokens=delegated)
    if all(row.get("cached_input_tokens") is not None for _, row in usage):
        total_uncached = sum(row["total_tokens"] - row["cached_input_tokens"] for _, row in usage)
        delegated_uncached = sum(row["total_tokens"] - row["cached_input_tokens"] for child, row in usage if child)
        results.update(impl_uncached_tokens=total_uncached, delegated_impl_uncached_tokens=delegated_uncached,
                       delegated_impl_uncached=fraction(delegated_uncached, total_uncached))
    return results


def metrics(turns, rows, calls, counts):
    root = tokens([e for e in rows if e["role"] == "root"])
    stats = {"root_"+key: fraction(root[key], counts[key]) for key in ("total", "uncached", "output", "reasoning")}
    changes = [c for c in calls if c["category"] == "edit" and c.get("confidence") == "confirmed"]
    root_edits = [c for c in changes if c["role"] == "root"]
    tests = [c for c in calls if c["category"] == "test"]
    failed = [c for c in calls if c.get("status") == "failed"]
    reads = Counter(f for c in calls if c["category"] != "edit" for f in c["files"])
    touched = defaultdict(set)
    for c in calls:
        for path in c["files"]:
            touched[path].add(c["thread"])
    overlap = {f for f, agents in touched.items() if len(agents) > 1}
    spawns = [c for c in calls if c["category"] == "spawn"]
    children = [a for a in turns if a.parent and a.role != "guardian"]
    edges = [(a.start, 1, a.thread) for a in children] + [(a.end, -1, a.thread) for a in children if a.end]
    peak, active = 0, set()
    for _, step, thread in sorted(edges):
        if step == 1:
            active.add(thread)
        else:
            active.discard(thread)
        peak = max(peak, len(active))
    experts = {a.thread for a in children if a.role == "expert"}
    stats.update(implementation_tokens(turns, changes))
    stats.update(cache_hit=fraction(counts["cached"], counts["input"]), peak=peak, spawns=len(spawns),
                 escalations=len(experts), coordination=sum(c["category"] in ("spawn", "wait", "communication") for c in calls),
                 reads=len(reads), edits=len({f for c in changes for f in c["files"]}),
                 repeat_reads=reads.total()-len(reads), overlap=len(overlap),
                 repeat_tests=sum(n-1 for n in Counter(c.get("signature") for c in tests if c.get("signature")).values()),
                 tests=len(tests), root_tests=sum(c["role"] == "root" for c in tests), failed=len(failed),
                 questions=sum(e["kind"] == "question" and e["role"] == "root" for a in turns for e in a.events))
    flags = []

    def flag(label, evidence, confidence="средняя"):
        flags.append(dict(label=label, confidence=confidence,
                          evidence=[e.get("id") or e.get("turn") or "?" for e in evidence[:6]]))

    if len(root_edits) >= 3 and 2 * len(root_edits) >= len(changes):
        flag("Большая часть правок у Root", root_edits)
    research = [c for c in calls if c["role"] == "root" and c["category"] in ("read", "research", "semantic")]
    if len(research) >= 10:
        flag("Много исследовательских вызовов Root", research, "низкая")
    if len(overlap) >= 2:
        flag("Несколько агентов работали с одними файлами", [c for c in calls if overlap.intersection(c["files"])])
    if peak > 2 or len(spawns) > 4:
        flag("Стоит проверить число субагентов", spawns or [dict(turn=t.tid) for t in children])
    idle = [dict(turn=t.tid) for t in children if t.end and not t.calls and len(t.rows) <= 1]
    if idle:
        flag("Мало наблюдаемой активности субагента", idle, "низкая")
    for signature, n in Counter(c.get("signature") or c["name"] for c in failed).items():
        if n >= 3:
            flag("Повторные неудачные операции", [c for c in failed if (c.get("signature") or c["name"]) == signature])
    if experts:
        flag("Проверьте основания эскалации к Expert", [dict(turn=t.tid) for t in children if t.thread in experts], "низкая")
    switches = []
    for turn in turns:
        previous = None
        for event in turn.rows:
            model = event.get("model")
            if previous and model and "astra" in model.lower() and any(
                    family in previous["model"].lower() for family in ("sol", "luna", "terra")):
                switches.extend([previous, event])
            previous = event if model else None
    if switches:
        flag("Переход на Astra внутри запроса требует контекста", switches, "низкая")
    stats["model_switches"] = len(switches) // 2
    stats["escalation_rate"] = fraction(len(experts), len({a.thread for a in children}))
    return stats, flags


def project_key(project):
    return "project-" + digest(project)[:8] if project and project != "unknown" else "unknown"


def project_basename(project):
    # The parser appends one hash. A similar suffix in the directory name is retained.
    name = re.sub(r"-[0-9a-f]{8}\Z", "", project)
    if "\\" in name or "/" in name:
        name = PureWindowsPath(name).name
    return name or "Проект"


def project_names(roots, mask):
    starts = {}
    for primary, *_ in roots.values():
        project = primary.meta["project"]
        if project and project != "unknown":
            starts[project] = min(primary.start, starts.get(project, primary.start))
    ordered = sorted(starts, key=lambda project: (starts[project], project_key(project), project))
    names = {None: "Без проекта", "unknown": "Без проекта", "": "Без проекта"}
    if mask:
        return names | {project: f"Проект №{i}" for i, project in enumerate(ordered, 1)}
    basenames = {project: project_basename(project) for project in ordered}
    counts = Counter(basenames.values())
    reserved = set(basenames.values()) | set(names.values())
    indices = Counter()
    for project, name in basenames.items():
        if counts[name] > 1 or name in names.values():
            candidate = name
            while candidate in reserved:
                indices[name] += 1
                candidate = f"{name} · №{indices[name]}"
            name = candidate
            reserved.add(name)
        names[project] = name
    return names


def summarize(key, turns, annotation):
    turns = sorted(turns, key=lambda a: a.start)
    primary = [a for a in turns if not a.parent]
    main = primary[0]
    meta = main.meta
    rows = [e for a in turns for e in a.rows]
    calls = [e for a in turns for e in a.calls if e["category"] != "wrapper"]
    counts = tokens(rows)
    stats, flags = metrics(turns, rows, calls, counts)
    start = min(a.start for a in turns)
    end = max(a.end for a in turns) if all(a.end for a in turns) else None
    status = next((s for s in ("running", "open", "unknown", "failed", "aborted") if any(a.status == s for a in turns)),
                  main.status)
    confidence = next((s for s in ("approx", "partial", "linked") if any(a.confidence == s for a in turns)), "direct")
    project = project_key(meta["project"])
    summary = dict(id=key, project=project, thread=main.thread, session=meta["session"],
                   sessions=sorted({a.meta["session"] for a in primary if a.meta["session"]}),
                   turns=[a.tid for a in primary], start=start, end=end, status=status,
                   duration=max(0, end-start) if end else None, confidence=confidence,
                   models=breakdown(rows, "model"), roles=breakdown(rows, "role"),
                   flags=flags, metrics=stats, **counts)
    for field in ("cohort", "config", "category"):
        summary[field] = annotation.get(field, "")
    summary["stages"] = annotation.get("stages", {})
    return summary


def activity(turns):
    categories = {call["category"] for turn in turns for call in turn.calls}
    if {"edit", "test"} <= categories:
        return "Правки и тесты"
    for category, title in (
        ("edit", "Правки"), ("test", "Тесты"), ("lint", "Проверка кода"),
        ("build", "Сборка"), ("semantic", "Исследование"), ("research", "Исследование"),
        ("read", "Исследование"), ("spawn", "Делегирование"),
    ):
        if category in categories:
            return title
    if any(event["kind"] == "question" for turn in turns for event in turn.events):
        return "Уточнения"
    return "Диалог"


def append_title(label, suffix):
    available = 72 - len(suffix)
    if len(label) > available:
        label = label[:available - 1].rstrip() + "…"
    return label + suffix


def request_count(count):
    if count % 10 == 1 and count % 100 != 11:
        word = "запрос"
    elif 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        word = "запроса"
    else:
        word = "запросов"
    return f"{count} {word}"


def manual_title(title, turn_ids):
    if not isinstance(title, str) or any(title == "Запрос · " + tid[-8:] for tid in turn_ids):
        return ""
    return title


def automatic_turn_titles(roots, names):
    by_thread = defaultdict(list)
    for (thread, _), members in roots.items():
        by_thread[thread].append(members)
    titles = {}
    for thread, batches in by_thread.items():
        name = names.get(thread)
        for ordinal, members in enumerate(sorted(batches, key=lambda a: (a[0].start, a[0].tid)), 1):
            root = members[0]
            action = activity(members)
            if name:
                title = append_title(name, f" · {action} · №{ordinal}")
            else:
                when = datetime.fromtimestamp(root.start).strftime("%d.%m.%Y %H:%M")
                title = f"{action} · {when} · №{ordinal}"
            titles[thread, root.tid] = title
    return titles


def details(summary, turns):
    events = sorted((e for a in turns for e in a.events), key=lambda e: e["ts"])
    return dict(summary, agents=[a.agent() for a in sorted(turns, key=lambda a: a.start)],
                events=events, calls=[e for e in events if e["kind"] == "call" and e["category"] != "wrapper"])


class Report:
    def __init__(self, db, previous=None, changed=None):
        meta = {r["id"]: dict(r) for r in db.execute("SELECT * FROM threads")}
        grouped = defaultdict(list)
        now = time.time()
        sql = "SELECT thread,turn,ts,kind,data FROM events"
        params = ()
        turns = {}
        self.limits_by_thread = defaultdict(list)
        if previous is not None and changed is not None:
            # Descendant history may include a copy of a newly imported parent event.
            dirty = set(changed)
            dirty.update(t["id"] for t in meta.values() if t["parent"] in changed or t["fork"] in changed)
            dirty.update(t.thread for t in previous.turns.values() if t.status == "running" and now-t.last >= 300)
            turns = {k: t for k, t in previous.turns.items() if k[0] not in dirty}
            self.limits_by_thread.update({k: v for k, v in previous.limits_by_thread.items() if k not in dirty})
            params = tuple(dirty)
            sql += " WHERE thread IN (" + ",".join("?" for _ in params) + ")"
        for r in db.execute(sql + " ORDER BY ts", params):
            e = orjson.loads(r["data"])
            e["ts"] = r["ts"]
            if r["kind"] == "limit":
                self.limits_by_thread[r["thread"]].append(e)
            elif r["thread"] in meta:
                e["kind"] = r["kind"]
                grouped[r["thread"], r["turn"]].append(e)
        turns.update({k: Turn(meta[k[0]], k[1], ev, now) for k, ev in grouped.items()
                      if any(e["kind"] in ("start", "end", "usage", "call", "link", "user") for e in ev)})
        self.turns = turns
        self.expires = min((t.last + 300 for t in turns.values() if t.status == "running"), default=float("inf"))
        limits = [e for batch in self.limits_by_thread.values() for e in batch]
        self.limits = quota_history(limits)
        # Keep every change plus the most recent observation per window in the polling payload.
        latest = {(e["bucket"], e["window"]): e for e in self.limits}
        compact = [e for e in self.limits if e["delta"] != 0 or latest[e["bucket"], e["window"]] is e]
        self.roots, self.unassigned = attribute(turns)
        rows = [e for t in turns.values() for e in t.rows]
        per_day = defaultdict(list)
        for e in rows:
            per_day[e["day"]].append(e)
        self.overview = dict(models=breakdown(rows, "model"), roles=breakdown(rows, "role"),
                             daily=[dict(day=d, **tokens(v)) for d, v in sorted(per_day.items())],
                             unassigned=dict(turns=len(self.unassigned),
                                             **tokens([e for t in self.unassigned for e in t.rows])),
                             limits=compact, **tokens(rows))

    def organize(self, db, mask, previous=None, names=None):
        names = names or {}
        assignments, labels = {}, {}
        for r in db.execute("SELECT id, data FROM annotations"):
            data = orjson.loads(r["data"])
            labels[r["id"]] = data
            assignments.update({tid: r["id"] for tid in data["turns"]})
        groups = defaultdict(list)
        for (thread, tid), members in self.roots.items():
            groups[assignments.get(tid, digest(thread + "/" + tid))].extend(members)
        titles = automatic_turn_titles(self.roots, names)
        labels_by_project = project_names(self.roots, mask)
        tasks = []
        for key, members in groups.items():
            saved = labels.get(key, {})
            summary = (previous.tasks[key] if previous and previous.groups.get(key) == members
                       else summarize(key, members, saved))
            primary = {a.tid: a.thread for a in members if not a.parent}
            turn_titles = {tid: titles[thread, tid] for tid, thread in primary.items()}
            custom_title = manual_title(saved.get("title", ""), primary)
            automatic = next(iter(turn_titles.values()))
            if len(primary) > 1:
                threads = set(primary.values())
                name = names.get(next(iter(threads))) if len(threads) == 1 else None
                automatic = append_title(name or activity(members), " · " + request_count(len(primary)))
            tasks.append(dict(summary, title=custom_title or automatic,
                              project_name=labels_by_project[members[0].meta["project"]],
                              turn_titles=turn_titles, custom_title=custom_title))
        self.tasks = {s["id"]: s for s in sorted(tasks, key=lambda x: -x["start"])}
        self.groups = groups

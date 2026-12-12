import pytest

from observatory.analytics import Turn, attribute, details, quota_history, summarize
from observatory.tools import tool_events


def make(thread, tid, ts, parent=None, parent_turn=None, role="root", hint=None, extra=()):
    meta = dict(id=thread, session="s", role=role, parent=parent, project="demo")
    events = [dict(kind="start", ts=ts, root=hint or tid, parent_turn=parent_turn),
              dict(kind="context", ts=ts, model="configured", effort="high", tier="default"),
              dict(kind="usage", ts=ts+1, response="r"+tid, model="measured",
                   usage=dict(input_tokens=8, cached_input_tokens=2, output_tokens=2,
                              reasoning_output_tokens=1, total_tokens=10, codex_rollout_budget_units=.1)),
              *extra, dict(kind="end", ts=ts+8, status="completed")]
    return Turn(meta, tid, events, ts+100)


def test_parent_edges_supersede_stale_root_and_uncertain_reuse_stays_unassigned():
    group = [make("p", "a", 0), make("p", "b", 50),
             make("w", "one", 1, "p", "a", "worker", "a"),
             make("w", "two", 51, "p", "b", "worker", "a"),
             make("w", "three", 52, "p", None, "worker", "a"),
             make("x", "four", 53, "p", "b", "expert", "b")]
    roots, unknown = attribute({(a.thread, a.tid): a for a in group})
    assert [a.tid for a in roots["p", "b"]] == ["b", "two", "four"]
    assert [a.tid for a in unknown] == ["three"]
    s = summarize("example", roots["p", "b"], {})
    assert (s["total"], s["uncached"], s["output"], s["reasoning"]) == (30, 18, 6, 3)
    assert s["metrics"]["root_total"] == 1/3 and s["metrics"]["peak"] == 2
    assert s["duration"] == 11 and s["metrics"]["cache_hit"] == .25
    assert s["models"][0]["name"] == "measured" and "demo" not in s["project"]


def test_distinct_patch_attempts_confirmations_and_repeated_checks():
    def events(outer, p):
        return [dict(kind=kind, ts=10, **data) for kind, data in tool_events(outer, p)]
    items = events("response_item", dict(type="custom_tool_call", call_id="edit", name="apply_patch", input="secret"))
    items += events("event_msg", dict(type="item_completed", item=dict(type="FileChange",
                    id="edit", changes={"/private/secret": {}}, status="completed")))
    items += events("response_item", dict(type="custom_tool_call", call_id="edit2", name="apply_patch"))
    for i in range(3):
        items += events("event_msg", dict(type="item_completed", item=dict(type="CommandExecution",
                        id=f"test{i}", command=["zsh", "-lc", "uv run pytest secret"], exit_code=1)))
    turns = [make("p", "a", 7), make("w", "b", 8, "p", "a", "worker", extra=items)]
    task = details(summarize("task", turns, {}), turns)
    assert len(task["calls"]) == 5 and "secret" not in str(task)
    assert task["metrics"]["delegated_impl"] == 1 and task["metrics"]["edits"] == 1
    assert task["metrics"]["repeat_tests"] == 2 and task["metrics"]["failed"] == 3
    assert task["flags"][0]["evidence"] == ["test0", "test1", "test2"]


def test_quota_reset_is_not_a_negative_charge():
    snapshots = [dict(bucket="codex", window="primary", minutes=300, ts=t, used=u, reset=r)
                 for t, u, r in [(1, 21, 100), (2, 26, 100), (101, 2, 400)]]
    assert [e["delta"] for e in quota_history(snapshots)] == [None, 5, None]


def test_reuse_via_dispatch_requires_unique_matching_parent_and_time():
    def link(ts):
        return dict(kind="link", ts=ts, child="w", action="interacted")
    parent = make("p", "a", 0, extra=[link(4)])
    child = make("w", "one", 4, "p", None, "worker", "a")
    stale = make("w", "two", 44, "p", None, "worker", "a")
    group = [parent, child, stale]
    roots, unknown = attribute({(a.thread, a.tid): a for a in group})
    assert child.confidence == "linked" and child in roots["p", "a"]
    assert unknown == [stale]
    other = make("p", "b", 2, extra=[link(3)])
    roots, unknown = attribute({(a.thread, a.tid): a for a in [*group, other]})
    assert child in unknown


def test_overlapping_tasks_do_not_take_each_others_child_or_quota():
    a = make("A", "t1", 0)
    b = make("B", "t2", 0)
    w = make("W", "w1", 1, "A", "t1", "worker", "t1")
    roots, unknown = attribute({(t.thread, t.tid): t for t in (a, b, w)})
    assert not unknown
    first = summarize("a", roots["A", "t1"], {})
    second = summarize("b", roots["B", "t2"], {})
    assert (first["total"], second["total"]) == (20, 10)
    assert "quota" not in first and "quota" not in second
    assert second["metrics"]["root_impl"] is None


def test_code_mode_inferences_are_private_and_do_not_duplicate_completed_events():
    from observatory.analytics import normalize_calls
    script = """await tools.exec_command({cmd:"uv run pytest private"}); await eval(load(""))(`cat private`);"""
    rows = [dict(kind=k, ts=1, **d) for k,d in tool_events("response_item",
            dict(type="custom_tool_call", name="exec", input=script, call_id="abc"))]
    calls = normalize_calls(rows)
    assert [c["category"] for c in calls] == ["wrapper", "test", "read"]
    assert "private" not in str(calls) and calls[1]["confidence"] == "inferred"
    rows.append(dict(kind="call", ts=2, id="nested", name="shell", category="test", status="ok"))
    assert [c["category"] for c in normalize_calls(rows)] == ["wrapper", "test"]


def patch(name, confidence="confirmed"):
    return dict(kind="call", ts=2, id=name, name="apply_patch", category="edit", confidence=confidence)


def test_implementation_measures_editing_turns_once_by_thread_and_turn():
    root = make("root", "r", 0, extra=[patch("root1"), patch("root2"), patch("root3")])
    child = make("worker", "r", 1, "root", "r", "worker", extra=[patch("worker"),
                 dict(kind="usage", ts=3, usage=dict(total_tokens=80, cached_input_tokens=38))])
    read_only = make("worker", "research", 2, "root", "r", "worker")
    read_only.rows[0]["usage"]["total_tokens"] = 1_000
    attempted = make("other", "attempt", 3, "root", "r", "worker", extra=[patch("try", "attempt")])
    attempted.rows.clear()
    guardian = make("guardian", "review", 4, "root", "r", "guardian", extra=[patch("review")])
    guardian.rows.clear()
    unrelated = make("other", "unassigned", 5, "root", "absent", "worker", extra=[patch("unrelated")])
    turns = [root, child, read_only, attempted, guardian, unrelated]
    tasks, unknown = attribute({(t.thread, t.tid): t for t in turns})
    assert unknown == [unrelated]
    result = summarize("example", tasks["root", "r"], {})
    metrics = result["metrics"]
    assert (metrics["impl_tokens"], metrics["delegated_impl_tokens"]) == (100, 90)
    assert (metrics["root_impl"], metrics["delegated_impl"]) == (.1, .9)
    assert (metrics["impl_uncached_tokens"], metrics["delegated_impl_uncached_tokens"]) == (58, 50)
    assert metrics["delegated_impl_uncached"] == 50/58
    assert "Большая часть правок у Root" in {flag["label"] for flag in result["flags"]}


@pytest.mark.parametrize("problem", ["no_edit", "no_usage", "missing_total", "missing_cache", "zero", "all_cached"])
def test_implementation_handles_partial_and_zero_data(problem):
    calls = [] if problem == "no_edit" else [patch("root")]
    root = make("root", "r", 0, extra=calls)
    usage = root.rows[0]["usage"]
    if problem == "no_usage":
        root.rows.clear()
    elif problem == "missing_total":
        root.rows.append(dict(root.rows[0], usage={"cached_input_tokens": 0}))
    elif problem == "missing_cache":
        usage.pop("cached_input_tokens")
    elif problem == "zero":
        usage.update(total_tokens=0, cached_input_tokens=0)
    elif problem == "all_cached":
        usage["cached_input_tokens"] = 10
    metrics = summarize("example", [root], {})["metrics"]
    main = tuple(metrics[key] for key in ("impl_tokens", "delegated_impl_tokens", "root_impl", "delegated_impl"))
    uncached = tuple(metrics[key] for key in ("impl_uncached_tokens", "delegated_impl_uncached_tokens",
                                             "delegated_impl_uncached"))
    if problem in ("no_edit", "no_usage", "missing_total"):
        assert main == (None, None, None, None)
        assert uncached == (None, None, None)
    elif problem == "missing_cache":
        assert main == (10, 0, 1, 0)
        assert uncached == (None, None, None)
    else:
        assert main == ((0, 0, None, None) if problem == "zero" else (10, 0, 1, 0))
        assert uncached == (0, 0, None)

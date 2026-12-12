import sqlite3
from datetime import datetime, timezone

import orjson
import zstandard

from observatory.analytics import quota_history
from observatory.ingest import scan, setup


BASE = 1_800_000_000


def record(second, kind, ordinal=None, **payload):
    line = dict(timestamp=datetime.fromtimestamp(BASE + second, timezone.utc).isoformat(),
                type=kind, payload=payload)
    if ordinal is not None:
        line["ordinal"] = ordinal
    return orjson.dumps(line) + b"\n"


def meta(thread, **extra):
    return record(0, "session_meta", id=thread, session_id="session", cwd="/private/hidden/fixture",
                  source="cli", **extra)


def start(second, turn, *, root=None, parent=None, ordinal=None):
    return record(second, "event_msg", ordinal, type="task_started", turn_id=turn,
                  root_turn_id=root or turn,
                  turn_attribution={"parent_turn_id": parent, "turn_trigger": "composer"})


def end(second, turn, *, ordinal=None):
    return record(second, "event_msg", ordinal, type="task_complete", turn_id=turn)


def usage(second, thread, turn, response, count, model=None):
    values = {"input_tokens": count, "cached_input_tokens": 0, "output_tokens": 2,
              "reasoning_output_tokens": 1, "total_tokens": count + 2}
    return record(second, "token_usage_record", thread_id=thread, turn_id=turn,
                  response_id=response, usage=values, model=model,
                  thread_token_usage={"total_tokens": 999_999})


def snapshot(second, total=None, used=None, reset=None, bucket="codex"):
    info = {"total_token_usage": {"total_tokens": total}} if total is not None else None
    rates = ({"limit_id": bucket, "primary": {"used_percent": used, "window_minutes": 300,
                                           "resets_at": reset}}
             if used is not None else None)
    return record(second, "event_msg", type="token_count", info=info, rate_limits=rates)


def append(path, body):
    with path.open("ab") as file:
        file.write(body)


def write(home, name, body, *, archived=False, compressed=False):
    directory = home / ("archived_sessions" if archived else "sessions")
    directory.mkdir(exist_ok=True, parents=True)
    suffix = ".jsonl.zst" if compressed else ".jsonl"
    path = directory / ("rollout-" + name + suffix)
    path.write_bytes(zstandard.ZstdCompressor().compress(body) if compressed else body)
    return path


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    setup(db)
    return db


def observed(db, kind="usage"):
    return [(row["thread"], row["turn"], orjson.loads(row["data"])) for row in
            db.execute("SELECT * FROM events WHERE kind=? ORDER BY ts, thread", (kind,))]


def test_checkpoint_restart_archive_and_replacement(tmp_path):
    home = tmp_path / "source"
    db_path = tmp_path / "monitor.sqlite"
    body = meta("root") + start(1, "first") + usage(2, "root", "first", "r1", 10)
    path = write(home, "root", body + b'{"partial":')
    db = connect(db_path)
    stats = scan(db, home)
    assert (stats["lines"], stats["partial"], stats["malformed"]) == (3, 1, 0)
    assert len(observed(db)) == 1
    db.close()

    tail = b'true}\n' + end(3, "first") + start(4, "second") + usage(5, "root", "second", "r2", 7)
    append(path, tail)
    assert path.read_bytes() == body + b'{"partial":' + tail
    db = connect(db_path)
    stats = scan(db, home)
    assert (stats["lines"], stats["partial"], stats["malformed"]) == (7, 0, 1)
    assert [turn for _, turn, _ in observed(db)] == ["first", "second"]
    before = db.total_changes
    assert scan(db, home)["changed"] == 0
    assert db.total_changes == before

    archive = home / "archived_sessions" / path.name
    archive.parent.mkdir()
    path.rename(archive)
    assert scan(db, home)["changed"] == 1
    assert db.execute("SELECT count(*) FROM checkpoints").fetchone()[0] == 1
    write(home, "copy", archive.read_bytes(), archived=True, compressed=True)
    assert scan(db, home)["duplicates"] > 0
    assert len(observed(db)) == 2

    live = write(home, "replace", meta("new") + start(10, "new-turn") + usage(11, "new", "new-turn", "r3", 2))
    scan(db, home)
    assert len(observed(db)) == 3
    live.write_bytes(meta("new") + start(10, "new-turn"))
    scan(db, home)
    assert len(observed(db)) == 2

    replacement = live.with_suffix(".tmp")
    replacement.write_bytes(meta("replacement") + start(12, "rep") + usage(13, "replacement", "rep", "r4", 1))
    replacement.replace(live)
    scan(db, home)
    assert [data["response"] for _, _, data in observed(db)] == ["r1", "r2", "r4"]


def test_owned_usage_activates_child_turn_below_history_cutoff(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    parent_start = start(1, "root-1")
    root_usage = usage(2, "root", "root-1", "r1", 10, "first-model")
    write(tmp_path, "parent", meta("root") + parent_start + root_usage +
          start(8, "root-2") + usage(9, "root", "root-2", "r2", 11, "second-model"))
    worker_meta = meta("worker", parent_thread_id="root", forked_from_id="root",
                       agent_role="worker", subagent_history_start_ordinal=10)
    call = record(5, "response_item", 4, type="function_call", call_id="c1",
                  name="exec_command", arguments='{"cmd":"cat /private/example-password"}')
    worker = write(tmp_path, "worker", worker_meta + parent_start + root_usage +
                   start(4, "child-1", root="root-1", parent="root-1", ordinal=3) + call +
                   end(6, "child-1", ordinal=5))
    write(tmp_path, "parallel", meta("reviewer", parent_thread_id="root", agent_role="reviewer") +
          start(5, "another", root="root-1", parent="root-1") + usage(6, "reviewer", "another", "r3", 2))
    assert scan(db, tmp_path)["inherited"] == 1
    assert all(thread != "worker" for thread, _, _ in observed(db, "start"))

    # Two distinct child turns share one thread, each linked to its own root turn.
    first_worker_usage = usage(5.5, "worker", "child-1", "r4", 3)
    append(worker, first_worker_usage + first_worker_usage +
           start(10, "child-2", root="root-2", parent="root-2", ordinal=11) +
           usage(11, "worker", "child-2", "r5", 4, "worker-model"))
    stats = scan(db, tmp_path)
    assert stats["duplicates"] >= 1
    assert [(turn, data["parent_turn"]) for thread, turn, data in observed(db, "start") if thread == "worker"] == [
        ("child-1", "root-1"), ("child-2", "root-2"),
    ]
    assert [(thread, turn) for thread, turn, _ in observed(db, "call")] == [("worker", "child-1")]
    assert [(thread, turn) for thread, turn, _ in observed(db, "end")] == [("worker", "child-1")]
    rows = observed(db)
    assert [data["model"] for _, _, data in rows] == ["first-model", None, None, "second-model", "worker-model"]
    assert sum(data["usage"]["total_tokens"] for _, _, data in rows) == 40
    dump = "\n".join(db.iterdump())
    assert "example-password" not in dump
    assert "/private/hidden" not in dump


def test_legacy_monotone_delta_and_exact_replaces_estimates(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    path = write(tmp_path, "old", meta("old") + start(1, "legacy") + snapshot(2, total=10) +
                 snapshot(3, total=10) + snapshot(4, total=25) + snapshot(5, total=3) +
                 snapshot(6, total=8))
    assert scan(db, tmp_path)["resets"] == 1
    rows = observed(db)
    assert [data["usage"]["total_tokens"] for _, _, data in rows] == [10, 15, 5]
    assert all(data["approx"] and data["model"] is None for _, _, data in rows)

    append(path, usage(7, "old", "legacy", "modern", 6))
    scan(db, tmp_path)
    assert [data["response"] for _, _, data in observed(db)] == ["modern"]


def test_quota_reset_history_and_parallel_duplicate(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    snapshots = snapshot(1, used=22, reset=BASE + 3_600) + snapshot(2, used=24, reset=BASE + 3_600)
    write(tmp_path, "one", meta("one") + snapshots + snapshot(3, used=1, reset=BASE + 7_200))
    write(tmp_path, "parallel", meta("parallel") + snapshots + snapshot(4, used=8, reset=BASE + 7_200, bucket=None))
    scan(db, tmp_path)
    quotas = [dict(orjson.loads(row["data"]), ts=row["ts"]) for row in
              db.execute("SELECT * FROM events WHERE kind='limit'")]
    history = quota_history(quotas)
    assert [entry["delta"] for entry in history] == [None, 2, None, None]
    assert history[-1]["bucket"] is None
    assert history[-1]["minutes"] == 300


def test_retention_reimports_after_expansion(tmp_path, monkeypatch):
    db = connect(tmp_path / "monitor.sqlite")
    monkeypatch.setattr("observatory.ingest.time.time", lambda: BASE + 86400 * 10)
    write(tmp_path, "old", meta("old") + start(0, "a") + usage(1, "old", "a", "old-r", 1))
    write(tmp_path, "new", meta("new") + start(86400 * 9, "b") +
          usage(86400 * 9 + 1, "new", "b", "new-r", 1))
    scan(db, tmp_path, retain_days=2)
    assert [thread for thread, _, _ in observed(db)] == ["new"]
    scan(db, tmp_path)
    assert [thread for thread, _, _ in observed(db)] == ["old", "new"]


def test_corrupt_compressed_replacement_keeps_last_checkpoint(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    path = write(tmp_path, "compressed", meta("root") + start(1, "first") +
                 usage(2, "root", "first", "r1", 10), compressed=True)
    scan(db, tmp_path)
    path.write_bytes(b"invalid compressed data")
    assert scan(db, tmp_path)["errors"] == 1
    assert len(observed(db)) == 1


def test_only_regular_rollouts_beneath_source_directories_are_read(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    hidden = write(tmp_path / "other", "hidden", meta("hidden") + start(1, "hidden") +
                   usage(2, "hidden", "hidden", "h1", 10))
    home = tmp_path / "home"
    home.mkdir()
    (home / "archived_sessions").symlink_to(hidden.parent, target_is_directory=True)
    (home / "sessions").mkdir()
    (home / "sessions" / "rollout-symlink.jsonl").symlink_to(hidden)
    (home / "sessions" / "credentials.jsonl").write_bytes(hidden.read_bytes())
    assert scan(db, home)["files"] == 0
    assert observed(db) == []


def test_segment_first_cumulative_snapshot_is_a_baseline(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    write(tmp_path, "one", meta("root") + start(1, "a") + snapshot(2, 100))
    continuation = record(3, "session_meta", 30, id="root", source="cli",
                          history_base={"thread_id": "root", "end_ordinal_exclusive": 30})
    write(tmp_path, "two", continuation + start(4, "b") + snapshot(5, 120) + snapshot(6, 125))
    scan(db, tmp_path)
    assert [r["usage"]["total_tokens"] for _, _, r in observed(db)] == [100, 5]


def test_zstd_truncated_frame_after_complete_line_rolls_back(tmp_path):
    db = connect(tmp_path / "monitor.sqlite")
    encode = zstandard.ZstdCompressor(write_checksum=True).compress
    path = write(tmp_path, "multi", meta("a") + start(1,"a") + usage(2,"a","a","old",10), compressed=True)
    scan(db, tmp_path)
    data = encode(meta("a") + start(1,"a")) + encode(usage(2,"a","a","new",20))
    path.write_bytes(data[:-2])
    assert scan(db, tmp_path)["errors"] == 1
    assert observed(db)[0][2]["response"] == "old"
    path.write_bytes(data)
    assert scan(db, tmp_path)["errors"] == 0
    assert observed(db)[0][2]["response"] == "new"

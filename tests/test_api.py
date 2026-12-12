import json
from pathlib import Path

from fastapi.testclient import TestClient

from observatory.app import create_app
from observatory.tools import digest


def rollout(home: Path, thread: str, turns: list[str], cwd="/demo", commands=None, day=1):
    logs = home / "sessions"
    logs.mkdir(parents=True, exist_ok=True)
    records = [("session_meta", dict(id=thread, session_id=thread, cwd=cwd, source="cli"))]
    for tid in turns:
        records += [
            ("event_msg", dict(type="task_started", turn_id=tid, root_turn_id=tid)),
            ("turn_context", dict(turn_id=tid, model="context", effort="high")),
            ("token_usage_record", dict(thread_id=thread, turn_id=tid, session_id=thread, root_turn_id=tid,
              response_id="response-"+tid, model="measured", usage=dict(input_tokens=8,cached_input_tokens=2,
              output_tokens=2, reasoning_output_tokens=1,total_tokens=10))),
        ]
        for i, command in enumerate((commands or {}).get(tid, ())):
            records.append(("response_item", dict(type="function_call", name="exec_command",
                            call_id=f"call-{tid}-{i}", arguments=json.dumps({"cmd": command}))))
        records.append(("event_msg", dict(type="task_complete", turn_id=tid)))
    with (logs / f"rollout-{thread}.jsonl").open("w") as f:
        for i, (kind, payload) in enumerate(records):
            f.write(json.dumps(dict(timestamp=f"2026-12-{day:02}T10:00:{i:02}Z", type=kind, payload=payload))+"\n")


def test_local_dashboard_and_persistent_grouping(tmp_path):
    home = tmp_path / "source"
    rollout(home, "thread1", ["t1", "t2"])
    rollout(home, "thread2", ["t3"], "/elsewhere")
    files = {f: f.read_bytes() for f in home.rglob("*") if f.is_file()}
    directory = tmp_path / "data"
    client = TestClient(create_app(directory, background=False), base_url="http://127.0.0.1")
    with client:
        assert client.get("/api/dashboard", headers={"Host": "example.org"}).status_code == 400
        assert client.get("/api/dashboard", headers={"Origin": "https://example.org"}).status_code == 403
        assert client.put("/api/settings", json=dict(home=str(home),interval=-2)).status_code == 422
        assert client.put("/api/settings", json=dict(home=str(home))).is_success
        client.app.state.monitor.refresh()
        dashboard = client.get("/api/dashboard").json()
        assert len(dashboard["tasks"]) == 3 and dashboard["total"] == 30
        assert "elsewhere" not in str(dashboard)
        assert client.put("/api/tasks", json=dict(turns=["t1","t3"])).status_code == 422
        result = client.put("/api/tasks", json=dict(turns=["t1","t2"], title="Feature", config="A",
                                                  cohort="S", category="Bug", stages={"t2":"Верификация"}))
        assert result.is_success
        key = result.json()["id"]
    with TestClient(create_app(directory, background=False), base_url="http://localhost") as client:
        client.app.state.monitor.refresh()
        task = client.get("/api/tasks/"+key).json()
        assert task["total"] == 20 and task["title"] == "Feature" and task["stages"]["t2"] == "Верификация"
        assert client.delete("/api/tasks/"+key).is_success
        assert len(client.get("/api/dashboard").json()["tasks"]) == 3
        assert all(f.read_bytes() == data for f,data in files.items())


def test_incremental_report_and_annotation_survive_refresh(tmp_path):
    home = tmp_path / "source"
    rollout(home, "thread1", ["t1"])
    directory = tmp_path / "data"
    with TestClient(create_app(directory, background=False), base_url="http://localhost") as client:
        client.put("/api/settings", json=dict(home=str(home)))
        monitor = client.app.state.monitor
        monitor.refresh()
        key = client.put("/api/tasks", json={"turns": ["t1"], "title": "Keep"}).json()["id"]
        rollout(home, "thread2", ["t2"])
        monitor.refresh()
        assert monitor.report.tasks[key]["title"] == "Keep"
        assert monitor.report.overview["total"] == 20
        rollout(home, "thread2", ["t2", "t3"])
        monitor.refresh()
        assert monitor.report.overview["total"] == 30
        assert sum(t["total"] for t in monitor.report.tasks.values()) == 30
        rollout(home, "thread2", ["t4"])
        monitor.refresh()
        assert monitor.report.overview["total"] == 20
        with monitor.connect() as db:
            from observatory.analytics import Report
            fresh = Report(db)
            fresh.organize(db, True)
            assert fresh.overview == monitor.report.overview and fresh.tasks == monitor.report.tasks


def test_project_labels_follow_mask_and_new_duplicates_without_changing_keys(tmp_path):
    home = tmp_path / "source"
    first = "/private/first/MixedCase-deadbeef"
    rollout(home, "thread1", ["t1"], first)
    rollout(home, "thread2", ["t2"], None, day=2)
    with TestClient(create_app(tmp_path / "data", background=False), base_url="http://localhost") as client:
        assert client.put("/api/settings", json={"home": str(home)}).is_success
        monitor = client.app.state.monitor

        def all_tasks():
            return {task["turns"][0]: task for task in client.get("/api/dashboard").json()["tasks"]}

        monitor.refresh()
        tasks = all_tasks()
        internal = "MixedCase-deadbeef-" + digest(first)[:8]
        key = "project-" + digest(internal)[:8]
        task_id = tasks["t1"]["id"]
        assert tasks["t1"]["project"] == key and tasks["t1"]["project_name"] == "Проект №1"
        assert tasks["t2"]["project"] == "unknown" and tasks["t2"]["project_name"] == "Без проекта"
        assert "MixedCase" not in str(tasks)

        original_turns = monitor.report.turns
        assert client.put("/api/settings", json={"home": str(home), "mask_projects": False}).is_success
        assert monitor.report.turns is original_turns
        tasks = all_tasks()
        assert tasks["t1"]["project"] == key and tasks["t1"]["project_name"] == "MixedCase-deadbeef"
        assert tasks["t1"]["id"] == task_id

        rollout(home, "thread3", ["t3"], r"C:\hidden\folder\MixedCase-deadbeef", day=3)
        monitor.refresh()
        assert monitor.stats["changed"] == 1
        tasks = all_tasks()
        assert tasks["t1"]["project_name"] == "MixedCase-deadbeef · №1"
        assert tasks["t3"]["project_name"] == "MixedCase-deadbeef · №2"
        assert tasks["t1"]["project"] == key and tasks["t3"]["project"] != key
        assert "hidden" not in str(tasks) and "/private/first" not in str(tasks)
        detail = client.get("/api/tasks/" + task_id).json()
        assert detail["project_name"] == tasks["t1"]["project_name"]

        assert client.put("/api/settings", json={"home": str(home), "mask_projects": True}).is_success
        masked = all_tasks()
        assert masked["t1"]["project_name"] == "Проект №1" and masked["t3"]["project_name"] == "Проект №2"
        assert masked["t1"]["id"] == task_id and masked["t3"]["project"] == tasks["t3"]["project"]


def test_unassigned_events_and_refresh_loop(tmp_path):
    import time

    home = tmp_path / "source"
    rollout(home, "a", ["first"])
    log = home / "sessions/rollout-a.jsonl"
    log.write_text(log.read_text().replace('"source": "cli"', '"parent_thread_id": "missing"'))
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / "settings.json").write_text(json.dumps({"home": str(home), "interval": 2}))
    with TestClient(create_app(directory), base_url="http://localhost") as client:
        def wait_until(predicate):
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                if predicate(client.get("/api/dashboard").json()):
                    return
                time.sleep(.05)
            raise AssertionError("collector did not refresh")
        wait_until(lambda d: d["unassigned"]["responses"] == 1)
        events = client.get("/api/unassigned/events?thread=a&turn=first").json()
        assert [e["kind"] for e in events] == ["start", "usage", "end"]
        rollout(home, "b", ["second"])
        wait_until(lambda d: len(d["tasks"]) == 1)
        assert client.get("/api/unassigned/events?thread=b&turn=second").status_code == 404
        assert client.get("/api/dashboard").json()["total"] == 20


def test_index_titles_refresh_without_reimport_and_keep_task_ids(tmp_path):
    home = tmp_path / "source"
    rollout(home, "thread1", ["t1", "t2"], commands={"t1": ["touch demo.py", "pytest"],
                                                   "t2": ["rg symbol"]})
    rollout(home, "thread2", ["t3"])
    index = home / "session_index.jsonl"
    index.write_text(
        'invalid\nnull\n{"id":"thread2"}\n'
        + json.dumps({"id": "thread1", "thread_name": 'Свой отчёт "/Users/example/Private Space"\0 token=unlisted-value'})
    )
    with TestClient(create_app(tmp_path / "data", background=False), base_url="http://localhost") as client:
        assert client.put("/api/settings", json={"home": str(home)}).is_success
        monitor = client.app.state.monitor
        monitor.refresh()
        tasks = {task["turns"][0]: task for task in client.get("/api/dashboard").json()["tasks"]}
        assert tasks["t1"]["title"] == "Свой отчёт [скрыто] [скрыто] · Правки и тесты · №1"
        assert tasks["t2"]["title"].endswith(" · Исследование · №2")
        assert tasks["t3"]["title"].startswith("Диалог · 01.12.2026 ")
        assert tasks["t1"]["turn_titles"] == {"t1": tasks["t1"]["title"]}
        assert tasks["t1"]["custom_title"] == ""

        old_turns = monitor.report.turns
        index.write_text(json.dumps({"id": "thread1", "thread_name": "Уточнённая тема " * 20}) + "\n")
        monitor.refresh()
        assert monitor.report.turns is old_turns and monitor.stats["changed"] == 0
        renamed = client.get("/api/tasks/" + tasks["t1"]["id"]).json()
        assert renamed["title"].startswith("Уточнённая тема")
        assert len(renamed["title"]) <= 72 and renamed["title"].endswith("… · Правки и тесты · №1")
        with monitor.connect() as db:
            assert not any("Уточнённая тема" in line for line in db.iterdump())

        outside = tmp_path / "different.jsonl"
        outside.write_text(json.dumps({"id": "thread1", "thread_name": "Отдельный файл"}))
        index.unlink()
        index.symlink_to(outside)
        monitor.refresh()
        title = client.get("/api/tasks/" + tasks["t1"]["id"]).json()["title"]
        assert title.startswith("Правки и тесты · 01.12.2026 ")


def test_group_auto_titles_ignore_legacy_annotation_and_preserve_manual_title(tmp_path):
    home = tmp_path / "source"
    rollout(home, "thread1", ["t1", "t2"])
    index = home / "session_index.jsonl"
    index.write_text(json.dumps({"id": "thread1", "thread_name": "Доработка отчёта"}))
    with TestClient(create_app(tmp_path / "data", background=False), base_url="http://localhost") as client:
        assert client.put("/api/settings", json={"home": str(home)}).is_success
        monitor = client.app.state.monitor
        monitor.refresh()
        key = client.put("/api/tasks", json={"turns": ["t1", "t2"]}).json()["id"]
        with monitor.connect() as db, db:
            row = json.loads(db.execute("SELECT data FROM annotations WHERE id=?", (key,)).fetchone()[0])
            row["title"] = "Запрос · t1"
            db.execute("UPDATE annotations SET data=? WHERE id=?", (json.dumps(row), key))

        index.write_text(json.dumps({"id": "thread1", "thread_name": "Отчёт Codex"}))
        monitor.refresh()
        group = client.get("/api/tasks/" + key).json()
        assert group["title"] == "Отчёт Codex · 2 запроса"
        assert group["custom_title"] == ""
        assert group["turn_titles"] == {"t1": "Отчёт Codex · Диалог · №1", "t2": "Отчёт Codex · Диалог · №2"}

        assert client.put("/api/tasks", json={"turns": ["t1", "t2"], "title": "Мой заголовок"}).json()["id"] == key
        index.write_text(json.dumps({"id": "thread1", "thread_name": "Новая тема"}))
        monitor.refresh()
        group = client.get("/api/tasks/" + key).json()
        assert group["title"] == group["custom_title"] == "Мой заголовок"
        assert group["turn_titles"]["t1"] == "Новая тема · Диалог · №1"

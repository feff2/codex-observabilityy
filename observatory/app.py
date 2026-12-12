"""Loopback-only dashboard and background importer."""
import os
import re
import sqlite3
import stat
import threading
import time
import tomllib
import unicodedata
from copy import copy
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from uuid import uuid4

import orjson
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import ingest
from .analytics import Report, details, manual_title
from .tools import digest

DIST = Path(__file__).resolve().parents[1] / "frontend/dist"
DATA = Path(os.environ.get("OBSERVATORY_DATA_DIR", Path.home() / "Library/Application Support/Codex Observability"))
PRIVATE_TITLE_TEXT = re.compile(
    r"""(?ix)
    \b(?:authorization|api[_\x20-]?key|access[_\x20-]?token|password|token|secret|пароль|токен)
        \s*[:=]\s*(?:bearer\s+)?(?:"[^"]*"|'[^']*'|[^\s,;]+)
    | \bbearer\s+[A-Za-z0-9._~+/-]{8,}
    | \b(?:sk-[A-Za-z0-9_-]{10,}|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{10,}|AKIA[A-Z0-9]{16})
    | \beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+
    | (?P<quote>["'])(?:(?:~|\.{1,2})?/|[A-Za-z]:[\\/]|\\\\)[^"']+(?P=quote)
    | \b(?:https?|file|ssh)://[^\s"'<>]+
    | (?<![\w./])(?:(?:~|\.{1,2})?/|[A-Za-z]:[\\/]|\\\\)[^\s"'<>]+
    """
)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    home: str = "~/.codex"
    interval: int = Field(15, ge=2, le=3600)
    retain_days: int = Field(0, ge=0, le=36500)
    mask_projects: bool = True


class Annotation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    turns: list[str] = Field(min_length=1, max_length=1000)
    title: str = Field("", max_length=160)
    config: str = Field("", max_length=100)
    category: str = Field("", max_length=100)
    cohort: str = Field("", max_length=100)
    stages: dict[str, str] = Field(default_factory=dict)


def configured(home):
    result = {}
    for role in ("root", "worker", "explorer", "reviewer", "visual", "expert"):
        path = home / ("config.toml" if role == "root" else f"agents/{role}.toml")
        if path.is_symlink() or path.parent.is_symlink():
            continue
        try:
            with path.open("rb") as f:
                config = tomllib.load(f)
            result[role] = dict(model=config.get("model"), effort=config.get("model_reasoning_effort"),
                                tier=config.get("service_tier"))
        except (OSError, ValueError):
            continue
    return result


def clean_thread_name(name):
    if not isinstance(name, str) or not name:
        return ""
    name = "".join(" " if unicodedata.category(char).startswith("C") else char for char in name)
    name = " ".join(PRIVATE_TITLE_TEXT.sub("[скрыто]", name).split())
    return "" if name == "[скрыто]" else name[:72]


def read_thread_index(home, stamp, cached):
    path = home / "session_index.jsonl"

    def signature(info):
        return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size

    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return None, {}
        if signature(info) == stamp:
            return stamp, cached
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        names = {}
        with os.fdopen(os.open(path, flags), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None, {}
            for line in file:
                try:
                    row = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
                    name = clean_thread_name(row.get("thread_name"))
                    if name:
                        names[row["id"]] = name
        return signature(info), names
    except OSError:
        return None, {}


class Monitor:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "settings.json"
        self.settings = Settings.model_validate_json(self.path.read_bytes()) if self.path.is_file() else Settings()
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.stop = False
        self.scanning = False
        self.updated = self.report = self.error = None
        self.stats = {}
        self.config = {}
        self.index_stamp = None
        self.thread_names = {}

    @contextmanager
    def connect(self):
        path = self.directory / (digest(str(self.home)) + ".sqlite3")
        db = sqlite3.connect(path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("CREATE TABLE IF NOT EXISTS annotations(id TEXT PRIMARY KEY, data BLOB NOT NULL)")
            ingest.setup(db)
            yield db
        finally:
            db.close()

    @property
    def home(self):
        return Path(self.settings.home).expanduser().resolve()

    def refresh(self):
        with self.lock:
            self.scanning = True
            try:
                if not any((self.home / name).is_dir() for name in ("sessions", "archived_sessions")):
                    raise FileNotFoundError()
                stamp, names = read_thread_index(self.home, self.index_stamp, self.thread_names)
                with self.connect() as db:
                    if self.report:
                        db.execute("CREATE TEMP TABLE dirty(thread TEXT PRIMARY KEY)")
                        for action, row in (("INSERT", "new"), ("DELETE", "old"), ("UPDATE", "new")):
                            db.execute(f"""CREATE TEMP TRIGGER track_{action} AFTER {action} ON observations
                                           BEGIN INSERT OR IGNORE INTO dirty VALUES({row}.thread); END""")
                    before = db.total_changes
                    stats = ingest.scan(db, self.home, retain_days=self.settings.retain_days)
                    if not self.report or before != db.total_changes or self.report.expires <= time.time() or self.error:
                        dirty = {r[0] for r in db.execute("SELECT thread FROM dirty")} if self.report and not self.error else None
                        report = Report(db, self.report, dirty)
                        report.organize(db, self.settings.mask_projects, self.report, names)
                        self.report = report
                    elif names != self.thread_names:
                        report = copy(self.report)
                        report.organize(db, self.settings.mask_projects, self.report, names)
                        self.report = report
                    self.index_stamp, self.thread_names = stamp, names
                    self.config = configured(self.home)
                    self.stats = stats
                    self.updated = time.time()
                    self.error = None
            except Exception as exc:
                self.error = "Сбой импорта · " + type(exc).__name__
                if isinstance(exc, FileNotFoundError):
                    self.error = "Не найдены каталоги сессий Codex"
                raise
            finally:
                self.scanning = False

    def run(self):
        while not self.stop:
            self.wake.clear()
            try:
                self.refresh()
            except Exception:
                print(self.error, flush=True)
            self.wake.wait(self.settings.interval)

    def update(self, settings):
        try:
            home = Path(settings.home).expanduser()
            valid = home.is_absolute() and any((home / d).is_dir() for d in ("sessions", "archived_sessions"))
        except (OSError, RuntimeError, ValueError):
            valid = False
        if not valid or self.directory.resolve().is_relative_to(home.resolve()):
            raise HTTPException(422, "Проверьте путь к каталогу Codex с журналами")
        with self.lock:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(settings.model_dump_json())
            temp.replace(self.path)
            if home.resolve() != self.home or settings.retain_days != self.settings.retain_days:
                self.report = self.updated = None
                self.stats, self.config = {}, {}
                self.index_stamp, self.thread_names = None, {}
            elif self.report and settings.mask_projects != self.settings.mask_projects:
                with self.connect() as db:
                    report = copy(self.report)
                    report.organize(db, settings.mask_projects, names=self.thread_names)
                    self.report = report
            self.settings = settings
            self.wake.set()

    def annotate(self, annotation=None, remove=None):
        with self.lock:
            report = self.report
            if not report:
                raise HTTPException(409, "Дождитесь загрузки данных")
            if annotation:
                ids = set(annotation.turns)
                if len(ids) != len(annotation.turns) or not set(annotation.stages) <= ids or any(
                        len(s) > 60 for s in annotation.stages.values()):
                    raise HTTPException(422, "Проверьте список запросов и этапов")
                matches = [v[0] for (_, tid), v in report.roots.items() if tid in ids]
                if len(matches) != len(ids) or len({a.meta["project"] for a in matches}) != 1:
                    raise HTTPException(422, "Выберите запросы одного проекта с уникальными идентификаторами")
            elif remove not in report.tasks:
                raise HTTPException(404, "Задача не найдена")
            with self.connect() as db:
                with db:
                    if annotation:
                        key = uuid4().hex
                        for r in db.execute("SELECT id,data FROM annotations").fetchall():
                            old = set(orjson.loads(r["data"])["turns"])
                            if old & ids:
                                if not old <= ids:
                                    raise HTTPException(409, "Сначала разгруппируйте существующую задачу")
                                db.execute("DELETE FROM annotations WHERE id=?", (r["id"],))
                                key = r["id"]
                        data = annotation.model_dump()
                        data["title"] = manual_title(annotation.title, ids)
                        db.execute("INSERT INTO annotations VALUES (?,?)", (key, orjson.dumps(data)))
                    else:
                        db.execute("DELETE FROM annotations WHERE id=?", (remove,))
                        key = remove
                report = copy(report)
                report.organize(db, self.settings.mask_projects, names=self.thread_names)
                self.report = report
            return {"id": key}


def json_response(data):
    return Response(orjson.dumps(data), media_type="application/json")


def create_app(directory=DATA, background=True):
    @asynccontextmanager
    async def lifespan(app):
        monitor = Monitor(directory)
        app.state.monitor = monitor
        if background:
            thread = threading.Thread(target=monitor.run, daemon=True)
            thread.start()
        yield
        if background:
            monitor.stop = True
            monitor.wake.set()
            thread.join(timeout=3)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=3)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != "http://" + request.headers.get("host", ""):
            return Response(status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/dashboard")
    def dashboard():
        m = app.state.monitor
        report = m.report
        data = report.overview if report else dict(models=[], roles=[], daily=[], limits=[],
            unassigned=dict(turns=0, responses=0, total=None))
        return json_response(dict(data, updated=m.updated, scanning=m.scanning, error=m.error,
                                  stats=m.stats, configured=m.config, settings=m.settings.model_dump(),
                                  tasks=list(report.tasks.values()) if report else []))

    @app.get("/api/tasks/{key}")
    def detail(key: str):
        report = app.state.monitor.report
        if not report or key not in report.tasks:
            raise HTTPException(404, "Задача не найдена")
        return json_response(details(report.tasks[key], report.groups[key]))

    @app.get("/api/limits")
    def limits():
        report = app.state.monitor.report
        return json_response(report.limits if report else [])

    @app.get("/api/unassigned")
    def unassigned():
        report = app.state.monitor.report
        return json_response([a.agent() for a in report.unassigned] if report else [])

    @app.get("/api/unassigned/events")
    def unassigned_events(thread: str, turn: str):
        report = app.state.monitor.report
        if report:
            for entry in report.unassigned:
                if entry.thread == thread and (entry.tid or "") == turn:
                    return json_response(sorted(entry.events, key=lambda e: e["ts"]))
        raise HTTPException(404, "Ход не найден или уже связан с задачей")

    @app.put("/api/tasks")
    def annotate(annotation: Annotation):
        return app.state.monitor.annotate(annotation)

    @app.delete("/api/tasks/{key}")
    def remove(key: str):
        return app.state.monitor.annotate(remove=key)

    @app.put("/api/settings")
    def settings(value: Settings):
        app.state.monitor.update(value)
        return value

    if DIST.is_dir():
        app.mount("/", StaticFiles(directory=DIST, html=True))
    return app


if __name__ == "__main__":
    import uvicorn
    os.umask(0o077)
    from .stop import instance
    with instance():
        uvicorn.run(create_app(), host="127.0.0.1", port=8765, access_log=False)

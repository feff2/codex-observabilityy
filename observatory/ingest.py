"""Read-only, incremental importer for JSONL and Zstandard Codex rollouts."""

import hashlib
import os
import sqlite3
import stat
import time
from collections import Counter
from pathlib import Path

import orjson
import zstandard

from .parser import Parser, timestamp


PROBE_SIZE = 4096


def setup(db: sqlite3.Connection):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS threads(
            id TEXT PRIMARY KEY, session TEXT, parent TEXT, fork TEXT,
            role TEXT, project TEXT, version TEXT
        );
        CREATE TABLE IF NOT EXISTS checkpoints(
            file TEXT PRIMARY KEY, device INTEGER NOT NULL, inode INTEGER NOT NULL,
            size INTEGER NOT NULL, changed INTEGER NOT NULL, position INTEGER NOT NULL,
            first BLOB, last BLOB, state BLOB NOT NULL, counters BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ingestion_settings(
            id INTEGER PRIMARY KEY CHECK(id=1), retention INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS observations(
            id BLOB PRIMARY KEY, fingerprint BLOB NOT NULL, thread TEXT NOT NULL,
            turn TEXT, ts REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
            uncertain INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS sources(
            file TEXT NOT NULL, event BLOB NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
            PRIMARY KEY(file, event)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS sources_event ON sources(event);
        CREATE INDEX IF NOT EXISTS observations_thread_turn_kind ON observations(thread, kind, turn);
        CREATE INDEX IF NOT EXISTS observations_fingerprint ON observations(fingerprint, thread);
        CREATE INDEX IF NOT EXISTS observations_time ON observations(ts);
    """)
    if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
        return
    if "uncertain" not in {r[1] for r in db.execute("PRAGMA table_info(observations)")}:
        db.execute("ALTER TABLE observations ADD COLUMN uncertain INTEGER NOT NULL DEFAULT 0")
    db.executescript("""
        BEGIN;
        UPDATE checkpoints SET changed=-1, first=NULL, last=NULL;
        DROP VIEW IF EXISTS events;
        CREATE VIEW events AS
        SELECT o.thread, o.turn, o.ts, CASE WHEN o.kind='legacy_usage' THEN 'usage' ELSE o.kind END AS kind, o.data
        FROM observations o
        LEFT JOIN threads t ON t.id=o.thread
        WHERE (o.kind <> 'legacy_usage' OR NOT EXISTS (
            SELECT 1 FROM observations exact WHERE exact.thread=o.thread AND exact.kind='usage'
        ))
        AND (o.uncertain=0 OR EXISTS (
            SELECT 1 FROM observations owned
            WHERE owned.thread=o.thread AND owned.turn=o.turn AND owned.kind='usage'
        ))
        AND (
            o.kind IN ('usage', 'limit') OR (t.parent IS NULL AND t.fork IS NULL)
            OR NOT EXISTS (
                SELECT 1 FROM observations original
                WHERE original.thread IN (t.parent, t.fork) AND original.fingerprint=o.fingerprint
            )
        );
        PRAGMA user_version=2;
        COMMIT;
    """)


def fingerprint(value):
    return hashlib.blake2b(value, digest_size=16).digest()


def probes(file, pos):
    file.seek(0)
    first = fingerprint(file.read(min(pos, PROBE_SIZE)))
    start = max(0, pos - PROBE_SIZE)
    file.seek(start)
    last = fingerprint(file.read(pos - start))
    file.seek(pos)
    return first, last


def discover(home):
    for directory in ("sessions", "archived_sessions"):
        folder = home / directory
        if folder.is_symlink() or not folder.is_dir():
            continue
        for parent, directories, filenames in os.walk(folder, followlinks=False):
            directories[:] = sorted(d for d in directories if not (Path(parent) / d).is_symlink())
            for name in sorted(filenames):
                if not name.startswith("rollout-") or not name.endswith((".jsonl", ".jsonl.zst")):
                    continue
                path = Path(parent) / name
                if not path.is_symlink():
                    yield path


def record_thread(db, meta):
    fields = ("id", "session", "parent", "fork", "role", "project", "version")
    db.execute("""
        INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          session=coalesce(excluded.session, threads.session),
          parent=coalesce(excluded.parent, threads.parent),
          fork=coalesce(excluded.fork, threads.fork),
          role=coalesce(excluded.role, threads.role),
          project=coalesce(excluded.project, threads.project),
          version=coalesce(excluded.version, threads.version)
    """, tuple(meta[field] for field in fields))


def record_event(db, key, thread, turn, ts, kind, data, counters, uncertain):
    body = orjson.dumps((turn, ts, kind, data), option=orjson.OPT_SORT_KEYS)
    common = fingerprint(body)
    if kind == "usage":
        event_id = fingerprint(orjson.dumps((thread, kind, data["response"])))
    elif kind == "limit":
        event_id = fingerprint(orjson.dumps((ts, kind, data), option=orjson.OPT_SORT_KEYS))
    else:
        event_id = fingerprint(thread.encode() + common)
    event = orjson.dumps(data).decode()
    if not db.execute("INSERT OR IGNORE INTO observations VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                      (event_id, common, thread, turn, ts, kind, event, int(uncertain))).rowcount:
        counters["duplicates"] += 1
        if not uncertain:
            db.execute("UPDATE observations SET uncertain=0 WHERE id=? AND uncertain=1", (event_id,))
        if kind == "usage":
            # A later archive can contain metadata omitted in an earlier copy.
            current = db.execute("SELECT data FROM observations WHERE id=?", (event_id,)).fetchone()[0]
            current = orjson.loads(current)
            if current.get("model") is None and data.get("model") and current["usage"] == data["usage"]:
                current["model"] = data["model"]
                db.execute("UPDATE observations SET data=? WHERE id=?", (orjson.dumps(current).decode(), event_id))
            elif current["usage"] != data["usage"]:
                counters["conflicts"] += 1
    db.execute("INSERT OR IGNORE INTO sources VALUES(?, ?)", (key, event_id))


def compressed_lines(file):
    """Validate frame boundaries before a replacement can commit, including concatenated frames."""
    decoder = zstandard.ZstdDecompressor().decompressobj()
    tail = bytearray()
    while block := file.read(32768):
        while block:
            if decoder.eof:
                decoder = zstandard.ZstdDecompressor().decompressobj()
            data = decoder.decompress(block)
            block = decoder.unused_data
            lines = data.split(b"\n")
            if len(lines) > 1:
                yield bytes(tail) + lines[0] + b"\n"
                tail.clear()
                for line in lines[1:-1]:
                    yield line + b"\n"
            tail.extend(lines[-1])
    if not decoder.eof or tail:
        raise zstandard.ZstdError("incomplete compressed rollout")


def read_rollout(db, key, file, compressed, position, state, counters, oldest, size):
    parser = Parser(state, counters)
    reader = compressed_lines(file) if compressed else file
    counters["partial"] = 0
    # Process records only after their newline arrives. The saved position
    # can therefore be reused even if the writer appends a fragment later.
    for line in reader:
        if not compressed and position + len(line) > size:
            break
        if not line.endswith(b"\n"):
            counters["partial"] = 1
            break
        position += len(line)
        counters["lines"] += 1
        try:
            entry = orjson.loads(line)
            outer = entry["type"]
            payload = entry["payload"]
            ts = timestamp(entry.get("timestamp"))
            if not isinstance(payload, dict) or not isinstance(outer, str) or ts is None:
                raise ValueError()
        except (orjson.JSONDecodeError, KeyError, TypeError, AttributeError, ValueError):
            counters["malformed"] += 1
            continue
        for kind, turn, data in parser.parse(outer, payload, entry.get("ordinal")):
            if kind == "metadata":
                record_thread(db, data)
            elif ts >= oldest:
                record_event(db, key, state["thread"], turn, ts, kind, data, counters, parser.uncertain)
    return position


def signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def saved_signature(checkpoint):
    return tuple(checkpoint[k] for k in ("device", "inode", "size", "changed"))


def scan_file(db, key, path, checkpoint, moved, oldest):
    tentative = path.lstat()
    if not stat.S_ISREG(tentative.st_mode):
        return False, {}
    tentative_sig = signature(tentative)
    if checkpoint and tentative_sig == saved_signature(checkpoint):
        if moved:
            with db:
                db.execute("INSERT OR IGNORE INTO sources SELECT ?, event FROM sources WHERE file=?",
                           (key, checkpoint["file"]))
                db.execute("DELETE FROM sources WHERE file=?", (checkpoint["file"],))
                db.execute("UPDATE checkpoints SET file=? WHERE file=?", (key, checkpoint["file"]))
        return moved, orjson.loads(checkpoint["counters"])
    if moved:
        # A writer changed the file between the discovery and stat calls.
        # The old checkpoint remains available until an exact move is confirmed.
        checkpoint = None
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            return False, {}
        sig = signature(info)
        if checkpoint and sig == saved_signature(checkpoint):
            return False, orjson.loads(checkpoint["counters"])
        compressed = path.suffix == ".zst"
        position = 0
        state = {}
        counters = Counter()
        if (checkpoint and not compressed and sig[:2] == (checkpoint["device"], checkpoint["inode"])
                and info.st_size > checkpoint["size"]):
            old_pos = checkpoint["position"]
            if probes(file, old_pos) == (checkpoint["first"], checkpoint["last"]):
                position = old_pos
                state = orjson.loads(checkpoint["state"])
                counters.update(orjson.loads(checkpoint["counters"]))
        with db:
            if checkpoint and position == 0:
                # Only inspect observations referenced by this file. Copies still
                # present in another rollout keep their historical observations.
                db.execute("""
                    DELETE FROM observations WHERE id IN (SELECT event FROM sources WHERE file=?)
                    AND NOT EXISTS (SELECT 1 FROM sources s WHERE s.event=observations.id AND s.file<>?)
                """, (key, key))
                db.execute("DELETE FROM sources WHERE file=?", (key,))
            file.seek(position)
            position = read_rollout(db, key, file, compressed, position, state, counters, oldest, info.st_size)
            first, last = (None, None) if compressed else probes(file, position)
            db.execute("INSERT OR REPLACE INTO checkpoints VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (key, *sig, position, first, last, orjson.dumps(state), orjson.dumps(dict(counters))))
        return True, counters


def scan(db: sqlite3.Connection, home: Path, *, retain_days=0):
    """Import changed files and return aggregate diagnostics containing no source paths."""
    stats = Counter(files=0, changed=0, lines=0, malformed=0, unsupported=0, partial=0, ignored=0, candidates=0,
                    errors=0, duplicates=0, inherited=0, unowned=0, conflicts=0, resets=0)
    oldest = time.time() - retain_days * 86400 if retain_days else float("-inf")
    with db:
        previous = db.execute("SELECT retention FROM ingestion_settings WHERE id=1").fetchone()
        if previous is None or previous[0] != retain_days:
            db.execute("INSERT OR REPLACE INTO ingestion_settings VALUES(1, ?)", (retain_days,))
            if previous and previous[0] and (not retain_days or retain_days > previous[0]):
                db.execute("UPDATE checkpoints SET changed=-1, first=NULL, last=NULL")
        if retain_days:
            db.execute("DELETE FROM sources WHERE event IN (SELECT id FROM observations WHERE ts<?)", (oldest,))
            db.execute("DELETE FROM observations WHERE ts<?", (oldest,))
    paths = {fingerprint(os.fsencode(path.relative_to(home))).hex(): path for path in discover(Path(home))}
    stats["files"] = len(paths)
    saved = {row["file"]: row for row in db.execute("SELECT * FROM checkpoints")}
    missing = {saved_signature(row): row for key, row in saved.items() if key not in paths}
    for key, path in paths.items():
        try:
            checkpoint = saved.get(key)
            moved = False
            if checkpoint is None and missing:
                checkpoint = missing.pop(signature(path.lstat()), None)
                moved = checkpoint is not None
            changed, counters = scan_file(db, key, path, checkpoint, moved, oldest)
        except (OSError, zstandard.ZstdError):
            stats["errors"] += 1
        else:
            stats["changed"] += int(changed)
            stats.update(counters)
    return dict(stats)

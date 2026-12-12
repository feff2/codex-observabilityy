"""Stop only an instance started from this project, identified by its locked PID file."""
import fcntl
import os
import signal
from contextlib import contextmanager
from pathlib import Path

PID = Path(__file__).resolve().parents[1] / ".monitor.pid"


@contextmanager
def instance():
    with PID.open("a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Монитор уже запущен")
        f.truncate(0)
        f.write(str(os.getpid()))
        f.flush()
        try:
            yield
        finally:
            f.truncate(0)


if __name__ == "__main__":
    if PID.is_file():
        with PID.open() as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pid = int(f.read())
                if pid > 1:
                    os.kill(pid, signal.SIGINT)

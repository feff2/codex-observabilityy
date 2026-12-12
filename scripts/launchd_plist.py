"""Generate an optional LaunchAgent plist on stdout. Never install or load it."""
import plistlib
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
plistlib.dump({
    "Label": "local.codex-observability",
    "WorkingDirectory": str(root),
    "ProgramArguments": [str(root / ".venv/bin/python"), "-m", "observatory.app"],
    "RunAtLoad": True,
    "EnvironmentVariables": {"HOME": str(Path.home())},
    "ProcessType": "Background",
}, sys.stdout.buffer)

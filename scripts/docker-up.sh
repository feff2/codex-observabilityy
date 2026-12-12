#!/bin/sh
set -eu

export MONITOR_UID="$(id -u)"
export CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
if [ ! -d "$CODEX_HOME/sessions" ] || [ -L "$CODEX_HOME/sessions" ]; then
    echo "Expected a sessions directory under CODEX_HOME (not a symlink)." >&2
    exit 1
fi

# Compose rejects missing bind sources. Add optional inputs only when present.
optional_mounts() {
    if [ -d "$CODEX_HOME/archived_sessions" ] && [ ! -L "$CODEX_HOME/archived_sessions" ]; then
        set -- "$@" archived_sessions
    fi
    if [ -f "$CODEX_HOME/session_index.jsonl" ] && [ ! -L "$CODEX_HOME/session_index.jsonl" ]; then
        set -- "$@" session_index.jsonl
    fi
    if [ "$#" -eq 0 ]; then
        echo 'services: {}'
        return
    fi
    printf 'services:\n  monitor:\n    volumes:\n'
    for entry do
        cat <<EOF
      - type: bind
        source: \${CODEX_HOME}/$entry
        target: /home/monitor/.codex/$entry
        read_only: true
        bind:
          create_host_path: false
EOF
    done
}

optional_mounts | docker compose -f compose.yaml -f - up --build --detach --wait

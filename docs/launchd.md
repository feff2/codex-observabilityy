# Автозапуск на macOS без Docker

По умолчанию выключен. `scripts/launchd_plist.py` только печатает plist. Если вы решили включить запуск при входе, сначала выполните `make setup`, остановите ручной экземпляр и выполните отдельно

```sh
mkdir -p "$HOME/Library/LaunchAgents"
plist="$HOME/Library/LaunchAgents/local.codex-observability.plist"
.venv/bin/python scripts/launchd_plist.py > "$plist"
launchctl bootstrap "gui/$(id -u)" "$plist"
```

Чтобы отключить, выполните

```sh
plist="$HOME/Library/LaunchAgents/local.codex-observability.plist"
launchctl bootout "gui/$(id -u)" "$plist"
mv "$plist" "$plist.disabled"
```

Файл содержит абсолютный путь к проекту. После перемещения каталога его потребуется сгенерировать заново. Политика приватности macOS может ограничивать фоновый доступ к папке Desktop.

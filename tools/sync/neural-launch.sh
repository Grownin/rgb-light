#!/usr/bin/bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root="${RGB_LIGHT_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/rgb-light-0.2.24}/neural"
mkdir -p "$root"
exec 2>>"$root/launch.log"
printf '%s — запуск RGB Light AI\n' "$(date -Is)" >&2
if [[ "${1:-}" != terminal ]]; then
    if /usr/bin/python3 -B neural_window.py; then exit 0; fi
fi
if [[ -t 0 && -t 1 ]]; then
    exec ./neural.sh menu
fi
if ! /usr/bin/kitty --title "RGB Light AI" "$PWD/neural.sh" menu; then
    /usr/bin/notify-send "RGB Light AI" "Не удалось открыть окно. Журнал $root/launch.log" || true
    exit 1
fi

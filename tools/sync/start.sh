#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
here="$PWD"
repo="$(cd ../.. && pwd)"
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
  --preview) exec /usr/bin/python3 "$here/sync.py" "$@" ;;
  --test) exec /usr/bin/python3 -m unittest -v test_sync test_music test_pilot test_light_check test_neural ;;
  --help|-h) echo "start.sh [--preview | --test | --no-browser]"; exit 0 ;;
  --no-browser|'') ;;
  *) echo "Неизвестный параметр. Используйте --help" >&2; exit 2 ;;
esac
binary="$repo/target/release/glowmote-proxy"
if [[ ! -x "$binary" ]]; then
  if [[ ! -f "$repo/crates/glowmote-proxy/Cargo.toml" || ! -f "$repo/Cargo.lock" ]]; then
    echo "Нет glowmote-proxy или Cargo.lock в $repo. Сборка остановлена." >&2
    exit 1
  fi
  if ! command -v cargo >/dev/null && [[ -x "$HOME/.cargo/bin/cargo" ]]; then
    export PATH="$HOME/.cargo/bin:$PATH"
  fi
  if ! command -v cargo >/dev/null; then
    echo "Нужен Cargo. В CachyOS его содержит пакет rust. Системные пакеты скрипт не меняет." >&2
    echo "После установки повторите запуск. Для предпросмотра достаточно start.sh --preview." >&2
    exit 1
  fi
  echo "Собираю только glowmote-proxy. Первая сборка требует интернета."
  (cd "$repo" && cargo build --release --locked -p glowmote-proxy --target-dir "$PWD/target")
fi
exec /usr/bin/python3 "$here/sync.py" --binary "$binary" "$@"

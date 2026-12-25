#!/usr/bin/env bash
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
  --help|-h) echo 'Usage: ./start-sync.sh --preview | --check | --device EXACT_NAME [--no-browser]'; exit 0 ;;
  --check) exec python3 -B "$repo/tools/sync/check_release.py" ;;
  --preview) exec python3 -B "$repo/tools/sync/sync.py" "$@" ;;
esac
binary="$repo/target/release/glowmote-proxy"
if [[ ! -x "$binary" ]]; then
  echo 'Build first: cargo build --release --locked -p glowmote-proxy (no automatic packages or downloads).' >&2
  exit 2
fi
exec python3 -B "$repo/tools/sync/sync.py" --binary "$binary" "$@"

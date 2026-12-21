#!/usr/bin/env bash
set -eu
exec "$(dirname -- "${BASH_SOURCE[0]}")/tools/sync/start.sh" "$@"

#!/bin/bash
set -eu
script=$(readlink -f "$0")
if [[ ! -t 0 ]]; then exec /usr/bin/kitty --title 'RGB Light · Альбом' "$script"; fi
cd "$(dirname "$script")"
: "${RGB_LIGHT_LIBRARY_ROOT:?Set RGB_LIGHT_LIBRARY_ROOT to your music folder}"
echo 'Укажи папку группы или альбома внутри заданной библиотеки.'
read -r -p 'Папка > ' path
[[ -n "$path" ]] || exit 0
if [[ "$path" != /* ]]; then path="$RGB_LIGHT_LIBRARY_ROOT/$path"; fi
trap 'read -r -p "Enter — закрыть " _ || true' EXIT
python3 -B selected_album.py "$path" --check
read -r -p 'Начать анализ этой папки? Enter — да, q — отмена > ' answer
[[ -z "$answer" ]] || exit 0
./neural.sh folder "$path"

#!/bin/bash
set -eu
script=$(readlink -f "$0")
if [[ ! -t 0 ]]; then exec /usr/bin/kitty --title 'RGB Light · Альбом' "$script"; fi
cd "$(dirname "$script")"
echo 'Укажи папку группы или альбома внутри /mnt/WinD/Mus. Можно ввести только название группы.'
read -r -p 'Папка > ' path
[[ -n "$path" ]] || exit 0
if [[ "$path" != /* ]]; then path="/mnt/WinD/Mus/$path"; fi
trap 'read -r -p "Enter — закрыть " _ || true' EXIT
python3 -B selected_album.py "$path" --check
read -r -p 'Начать анализ этой папки? Enter — да, q — отмена > ' answer
[[ -z "$answer" ]] || exit 0
./neural.sh folder "$path"

#!/usr/bin/env bash
# Explicit selection only. No global package installation or driver changes.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root="${RGB_LIGHT_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/rgb-light-0.2.24}/neural"
mkdir -p "$root"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONUNBUFFERED=1
export HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 PIP_DISABLE_PIP_VERSION_CHECK=1
export TORCH_HOME="$root/torch" HF_HOME="$root/huggingface" UV_CACHE_DIR="$root/uv-cache"
export UV_PYTHON_INSTALL_DIR="$root/python" XDG_CACHE_HOME="$root/cache"
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=2
envdir="$root/venv"
py="$envdir/bin/python"
setup_analysis() {
    local backend="$1" uv="$root/bootstrap/bin/uv"
    if [[ -f "$envdir/installed" ]]; then
        echo "Окружение уже установлено. Сборка $(cat "$envdir/installed")"
        "$py" -c 'import torch; print(torch.__version__, "CUDA",torch.cuda.is_available())'
        return
    fi
    if [[ ! -x "$uv" ]]; then
        /usr/bin/python3 -m venv "$root/bootstrap"
        "$root/bootstrap/bin/python" -m pip install --only-binary=:all: uv
    fi
    if [[ ! -x "$py" ]]; then
        "$uv" venv --python 3.11 --managed-python "$envdir"
    fi
    "$uv" pip install --python "$py" --index-url "https://download.pytorch.org/whl/$backend" 'torch==2.8.0'
    "$uv" pip install --python "$py" 'setuptools<81' 'numpy<2.3' \
      'all-in-one-infer @ git+https://github.com/openmirlab/all-in-one-infer.git' \
      'adtof-pytorch @ git+https://github.com/xavriley/ADTOF-pytorch.git'
    "$uv" pip check --python "$py"
    "$uv" pip freeze --python "$py" > "$root/installed.txt"
    "$py" -c 'import allin1_infer, pretty_midi, torch, adtof_pytorch; print(torch.__version__, "CUDA",torch.cuda.is_available())'
    "$envdir/bin/adtof" --help >/dev/null
    "$py" - <<'PY' > "$root/packages.tsv"
from importlib.metadata import distributions
for d in sorted(distributions(),key=lambda d:d.name.lower()):
    size=sum(f.size or 0 for f in d.files or [])
    lic=d.metadata.get("License-Expression") or d.metadata.get("License") or "unknown"
    print(d.name,d.version,round(size/1048576,2),lic.splitlines()[0][:140],sep="\t")
PY
    echo "$backend" > "$envdir/installed"
    du -sh "$envdir"
}
menu() {
    echo 'RGB Light · Нейросетевой пилот'
    /usr/bin/python3 -c 'from pilot_forms import NAMES; print(" · ".join(f"{i} {n}" for i,n in enumerate(NAMES,1)))'
    echo 'Только выбранные FLAC. Исходники сохраняются без изменений.'
    read -r -p 'Номера через пробел, Enter для выхода > ' -a selected
    (( ${#selected[@]} )) || return 0
    for number in "${selected[@]}"; do
        [[ "$number" =~ ^[1-9][0-9]*$ ]] || { echo "Введи номера из списка"; return 1; }
    done
    /usr/bin/python3 neural_analyze.py --check "${selected[@]}"
    if [[ ! -f "$envdir/installed" ]]; then
        echo 'Первая установка загрузит Python, PyTorch, модели и зависимости. Резерв до 15 ГиБ.'
        echo 'Лицензии, источники и оценки размеров в AI — Инструкция.txt. Без sudo.'
        local backend=cpu
        if nvidia-smi --query-gpu=name,memory.total --format=csv; then
            backend=cu128
        else
            echo 'NVIDIA недоступна. Для CPU потребуется больше времени.'
        fi
        read -r -p "Enter — установить $backend и начать, cpu — только CPU, q — отмена > " answer
        case "$answer" in q|Q) return 0;; cpu) backend=cpu;; '') ;; *) return 1;; esac
        setup_analysis "$backend"
    fi
    "$py" neural_analyze.py "${selected[@]}"
    echo 'Готово. Запусти обычный ярлык трека и нажми C в терминале.'
}
case "${1:-menu}" in
  menu)
    trap 'echo "Журнал $root/last-run.log"; read -r -p "Enter — закрыть " _ || true' EXIT
    menu 2>&1 | tee "$root/last-run.log" ;;
  check) shift; /usr/bin/python3 neural_analyze.py --check "$@" ;;
  install) case "${2:-cu128}" in cpu|cu128) setup_analysis "${2:-cu128}";; *) exit 2;; esac ;;
  gpu-four) shift; "$py" gpu_four.py "$@" ;;
  four) shift; "$py" batch_four.py "$@" ;;
  folder) shift; nice -n 12 "$py" selected_album.py "$@" ;;
  analyze) shift; "$py" neural_analyze.py "$@" ;;
  *) echo 'neural.sh [menu|check 1 5|install cpu|install cu128|analyze 1 5]'; exit 2;;
esac

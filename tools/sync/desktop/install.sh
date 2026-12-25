#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
bin="$HOME/.local/bin"
id=local.rgb.LightRelease0224
mkdir -p "$data/applications" "$data/icons/hicolor/scalable/apps" "$bin"
install -m644 ../../../crates/glowmote-app/ui/rgb-light.svg "$data/icons/hicolor/scalable/apps/$id.svg"
ln -sfn "$PWD/launch.py" "$bin/rgb-light-0.2.24"
cat > "$data/applications/$id.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=RGB Light 0.2.24
GenericName=LED controller
GenericName[ru]=Управление гирляндой
Comment=Свет, эффекты и синхронизация с кино и музыкой
Exec="$bin/rgb-light-0.2.24"
Icon=$id
Terminal=false
StartupNotify=false
StartupWMClass=$id
Categories=Utility;
Keywords=RGB;Light;LED;Glowmote;Bluetooth;гирлянда;подсветка;
EOF
chmod 644 "$data/applications/$id.desktop"

# RGB Light — Linux synchronization

Use the repository root launcher: `./start-sync.sh --check`, `./start-sync.sh --preview` or, after building the proxy, `./start-sync.sh --device EXACT_NAME`. The preview is local-only and sends no hardware commands. The default listened source is `music_cli` over the MPRIS session bus. It does not select a song, change playback, or automatically connect to arbitrary BLE devices.

## Runtime and data

- Python 3, PipeWire/PulseAudio `parec`, Gio/PyGObject. Rust/Cargo, BlueZ and D-Bus for the BLE proxy. Hyprland + `grim` for optional screen sync; GTK4/WebKitGTK or Flatpak for optional desktop wrapper.
- `RGB_LIGHT_DATA_DIR` selects the absolute local profile (default `$XDG_DATA_HOME/rgb-light-0.2.24` or `~/.local/share/rgb-light-0.2.24`). No recording, map, model, personal preset, room measurement, optical evidence, or diagnostic file is shipped. `RGB_LIGHT_LIBRARY_ROOT` optionally identifies a user-authorized local music folder. No implicit migration from a previous profile.
- Import/generate maps outside the repository. `pilot/catalog.json` maps exact name/recording IDs to local paths and tags; `pilot/<uid>.rgbz`, `neural/maps/<uid>.json.z` and optional `neural/stems/<uid>/light.z` belong to that profile. C+6s optional analysis data stays there, not in source control. A missing/ambiguous map means no new musical light commands.
- Runtime source metadata inspection is read-only. Check the track and source status inside «Ещё → Диагностика». A correct title alone is not proof of audio alignment. Mapped playback remains subject to the C calculation and existing gates.

## Interface and safety

The main views are Music and Settings. More (Ещё) contains room setup, timeline, diagnostics, calibration/tests, A/B, cinema, manual modes. Nothing in this section starts a hardware test just by opening it. The music renderer is currently fixed at 200 LEDs for a confirmed iDeal-style controller. The preview can be used without hardware. Do not apply unverified experimental transfer patterns or unfamiliar brightness to an unknown controller. Short transport ACKs measure controller protocol responses only, not visibility. Optional experimental switches are off until selected in a new release profile; disable them for conservative comparison.

## Developer checks

Run `cargo test --locked -p glowmote-core -p glowmote-control -p glowmote-ble -p glowmote-proxy` and `cd tools/sync && node --test test*.cjs`. The portable Python suite should use an isolated empty `RGB_LIGHT_DATA_DIR`; science tests can require explicit optional dependencies. Tests use synthetic inputs and mocked radios, not a real light. See [NEURAL.md](NEURAL.md) for optional offline analysis preparation and [../../docs/devices.md](../../docs/devices.md) for protocol limitations.

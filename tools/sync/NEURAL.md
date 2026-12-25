# Optional local music analysis

No source audio, analysis maps, model weights or private recordings are distributed. Use audio you have permission to access, never download protected music through this project. The base app needs no neural runtime for preview. Prepared C maps use the neural-1 local format; the additional six-stem cues are optional and never replace the C core.

Set an explicit local profile and library:

```sh
export RGB_LIGHT_DATA_DIR="$HOME/.local/share/rgb-light-0.2.24"
export RGB_LIGHT_LIBRARY_ROOT="$HOME/Music"
python3 -B tools/sync/selected_album.py "$RGB_LIGHT_LIBRARY_ROOT/your-album" --check
```

The existing `tools/sync/neural.sh install cpu` or `install cu128` is an **explicit** optional setup step that downloads the analysis runtime and model dependencies (Python/PyTorch, All-In-One, ADTOF). It does not run at app startup. Review upstream licenses and install requirements; CUDA availability and model compatibility depend on your system. `tools/sync/neural.sh folder /absolute/authorized/album` then processes the explicitly selected local FLAC folder. This is a legacy batch helper; fresh-install full-library 6-stem generation has not been validated for this release. Do not assume an older local profile or a named folder is present. `primary_analysis_cli.py` consumes an existing C map and locally prepared source/stems; use its `--help` for arguments and keep output in the configured profile. The original audio and C source maps are retained, not overwritten.

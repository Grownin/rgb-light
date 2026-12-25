"""Read-only release preflight. No connection, playback, map copy or window."""
from profile_paths import DATA_HOME
from neural_catalog import choices
from pathlib import Path
import shutil
import sys

def main():
    print('RGB Light 0.2.24; profile:',DATA_HOME)
    names,_=choices()
    print('Local ready C maps:',max(0,len(names)-1))
    print('PipeWire tools:', 'available' if shutil.which('parec') else 'not found')
    binary=Path(__file__).resolve().parents[2]/'target/release/glowmote-proxy'
    print('Proxy executable:', 'present' if binary.is_file() else 'build with cargo build --release --locked -p glowmote-proxy')
    print('No controller, audio or playback was started.')
    return 0
if __name__=='__main__':sys.exit(main())

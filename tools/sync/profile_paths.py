"""Release profile paths. All recordings, maps and local preferences stay outside the checkout."""
import os
from pathlib import Path

def _absolute_var(name):
    value=os.environ.get(name)
    if not value:return None
    p=Path(value).expanduser()
    if not p.is_absolute():raise ValueError(f"{name} must be absolute")
    return p

DATA_HOME=_absolute_var('RGB_LIGHT_DATA_DIR') or (_absolute_var('XDG_DATA_HOME') or Path.home()/'.local/share')/'rgb-light-0.2.24'
STATE_HOME=(_absolute_var('XDG_STATE_HOME') or Path.home()/'.local/state')/'rgb-light-0.2.24'
LIBRARY_ROOT=_absolute_var('RGB_LIGHT_LIBRARY_ROOT')

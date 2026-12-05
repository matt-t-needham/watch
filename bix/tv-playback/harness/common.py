"""Shared constants and logging for the TV playback harness."""

import datetime as dt
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # bix/tv-playback
RESULTS_DIR = HERE / 'results'
CONFIG_FILE = HERE / 'config.json'

WATCH_URL = 'https://watch.bix.computer'
STATE_DIR = Path.home() / '.config' / 'bix' / 'watch-harness'
STATE_FILE = STATE_DIR / 'state.json'
# While this file exists the harness waits before each run (Matt wants the TV).
PAUSE_FILE = STATE_DIR / 'PAUSE'
# Settings the harness changed and must put back (written before the first change).
SETTINGS_BACKUP = STATE_DIR / 'settings-backup.json'

SHIELD = '192.168.0.36:5555'
PACKAGE = 'computer.bix.materialious'
CDP_PORT = 9222

# True when the web app holds a Materialious sign-in. Reads presence only, never values.
SIGNED_IN_JS = """() => {
  const ok = (k) => { const v = localStorage.getItem(k); return !!v && v !== 'undefined' && v !== 'null'; };
  return ok('rawMasterKey') && ok('materialiousAuthToken');
}"""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def log(level: str, message: str) -> None:
    """One event per line: <timestamp> <LEVEL> tv-playback <message> (stderr)."""
    print(f'{utc_now().isoformat(timespec="seconds")} {level} tv-playback {message}', file=sys.stderr, flush=True)

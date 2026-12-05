"""adb helpers for the Shield: keys, screenshots, app pid, logcat, CPU sampling."""

import subprocess
import time
from pathlib import Path

from .common import PACKAGE, SHIELD, log


class AdbError(RuntimeError):
    pass


def adb(*args: str, timeout: float = 30, check: bool = True) -> str:
    cmd = ['adb', '-s', SHIELD, *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AdbError(f'adb {" ".join(args[:3])} timed out after {timeout}s') from exc
    if check and proc.returncode != 0:
        raise AdbError(f'adb {" ".join(args[:3])} failed ({proc.returncode}): {proc.stderr.strip()[:300]}')
    return proc.stdout


def ensure_connected() -> None:
    out = subprocess.run(['adb', 'devices'], capture_output=True, text=True, timeout=15).stdout
    if f'{SHIELD}\tdevice' in out:
        return
    log('WARNING', f'{SHIELD} not connected; running adb connect')
    subprocess.run(['adb', 'connect', SHIELD], capture_output=True, text=True, timeout=30)
    out = subprocess.run(['adb', 'devices'], capture_output=True, text=True, timeout=15).stdout
    if f'{SHIELD}\tdevice' not in out:
        raise AdbError(f'{SHIELD} is not connected and authorised (adb devices: {out.strip()!r})')


def key(name: str, pause: float = 0.4) -> None:
    adb('shell', 'input', 'keyevent', f'KEYCODE_{name}')
    time.sleep(pause)


def screenshot(path: Path) -> None:
    proc = subprocess.run(['adb', '-s', SHIELD, 'exec-out', 'screencap', '-p'], capture_output=True, timeout=30)
    if proc.returncode != 0 or not proc.stdout.startswith(b'\x89PNG'):
        raise AdbError(f'screencap failed ({proc.returncode})')
    path.write_bytes(proc.stdout)


def focused_package() -> str:
    for line in adb('shell', 'dumpsys', 'window').splitlines():
        if 'mCurrentFocus=' in line:
            return line.split('u0 ')[-1].split('/')[0] if 'u0 ' in line else line.strip()
    return ''


def app_pid() -> int | None:
    out = adb('shell', 'pidof', PACKAGE, check=False).strip()
    return int(out.split()[0]) if out else None


def launch_app(wait_s: float = 20) -> int:
    """Brings the app to the front (starting it if needed); returns its pid."""
    if clear_screensaver():
        log('INFO', 'the Shield was not awake (screensaver); woke it with D-pad Down')
    adb('shell', 'monkey', '-p', PACKAGE, '-c', 'android.intent.category.LEANBACK_LAUNCHER', '1')
    deadline = time.time() + wait_s
    while time.time() < deadline:
        pid = app_pid()
        if pid and focused_package() == PACKAGE:
            return pid
        time.sleep(1)
    raise AdbError(f'{PACKAGE} did not come to the front within {wait_s}s (focus: {focused_package()})')


def wakefulness() -> str:
    """Awake, Dreaming (the Daydream screensaver), Asleep or Dozing, from dumpsys power."""
    for line in adb('shell', 'dumpsys', 'power').splitlines():
        line = line.strip()
        if line.startswith('mWakefulness='):
            return line.split('=', 1)[1]
    raise AdbError('no mWakefulness in dumpsys power')


def clear_screensaver(wait_s: float = 10) -> bool:
    """If the Shield is not Awake, D-pad Down (Matt's way to end the screensaver) and wait for Awake.

    Returns True if it had to wake the screen. Never sends the key while Awake: in the app that
    would move focus or seek the player.
    """
    if wakefulness() == 'Awake':
        return False
    key('DPAD_DOWN', 0)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if wakefulness() == 'Awake':
            return True
        time.sleep(0.5)
    raise AdbError(f'the Shield did not wake within {wait_s}s of D-pad Down (it is {wakefulness()})')


def installed_version() -> str:
    for line in adb('shell', 'dumpsys', 'package', PACKAGE).splitlines():
        if 'versionName=' in line:
            return line.split('versionName=')[1].strip()
    return 'unknown'


def go_home() -> None:
    """Stops whatever plays: Back out of the player, then the launcher's home screen."""
    if focused_package() == PACKAGE:
        key('MEDIA_PAUSE', 0.5)
        key('BACK', 1.0)
    key('HOME', 0.5)

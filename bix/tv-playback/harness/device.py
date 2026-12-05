"""Device-side recorders: logcat and CPU/memory/thermal sampling over adb.

toybox `top` on the Shield (Android 9) reports 0.0 %CPU for every process when
run in batch mode, so CPU is computed here from /proc/stat and /proc/<pid>/stat deltas.
"""

import subprocess
import threading
import time
from pathlib import Path

from .adb import adb
from .common import PACKAGE, SHIELD, log, utc_now

# Processes whose CPU we track: the app (WebView browser side + Node), the WebView
# renderer and GPU processes, Android's codec and display services.
TRACKED = {
    'app': PACKAGE,
    'renderer': 'com.google.android.webview:sandboxed_process',
    'media.codec': 'media.codec',
    'mediaserver': 'mediaserver',
    'surfaceflinger': 'surfaceflinger',
}

SAMPLE_SCRIPT = r"""
head -1 /proc/stat
grep -E 'MemAvailable|SwapFree' /proc/meminfo
for z in /sys/class/thermal/thermal_zone*/temp; do cat $z 2>/dev/null; done | tr '\n' ' '; echo
for p in PIDS; do [ -r /proc/$p/stat ] && cat /proc/$p/stat; done
"""


class LogcatRecorder:
    """Records `adb logcat -v threadtime` to a file (whole device; filtered when the run ends)."""

    def __init__(self, path: Path):
        self.path = path
        self.proc: subprocess.Popen[bytes] | None = None
        self._fh = None

    def start(self) -> None:
        adb('logcat', '-c')
        self._fh = open(self.path, 'wb')
        self.proc = subprocess.Popen(['adb', '-s', SHIELD, 'logcat', '-v', 'threadtime'], stdout=self._fh,
                                     stderr=subprocess.DEVNULL)

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._fh:
            self._fh.close()


def find_pids() -> dict[str, list[int]]:
    """Maps each tracked name to its pids (the renderer may be one of several sandboxed processes)."""
    out = adb('shell', 'ps', '-A', '-o', 'PID,ARGS')
    pids: dict[str, list[int]] = {name: [] for name in TRACKED}
    for line in out.splitlines()[1:]:
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid, args = int(parts[0]), parts[1].strip()
        for name, match in TRACKED.items():
            if args == match or (name == 'renderer' and args.startswith(match)):
                pids[name].append(pid)
    return pids


def filter_logcat(raw: Path, out: Path, app_pids: set[int]) -> int:
    """Keeps lines from the app's processes plus MediaCodec/codec/chromium/media tags. Returns lines kept."""
    tags = ('MediaCodec', 'ACodec', 'OMX', 'NvOsDebug', 'NVMEDIA', 'chromium', 'cr_', 'MediaPlayer', 'AudioTrack',
            'Codec2', 'NodejsPlugin', 'PLAYBACK', 'Capacitor', 'lowmemorykiller', 'ActivityManager: Kill',
            'ActivityManager: Process', 'tegra', 'nvavp', 'thermal')
    kept = 0
    with open(raw, 'rb') as src, open(out, 'w', encoding='utf-8', errors='replace') as dst:
        for raw_line in src:
            line = raw_line.decode('utf-8', 'replace')
            parts = line.split(None, 3)
            pid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else -1
            if pid in app_pids or any(tag in line for tag in tags):
                dst.write(line)
                kept += 1
    return kept


class CpuSampler(threading.Thread):
    """Every `interval` s: device CPU %, per-process CPU % (of one core), MemAvailable, max thermal zone."""

    def __init__(self, path: Path, interval: float = 2.0):
        super().__init__(daemon=True)
        self.path = path
        self.interval = interval
        self.stop_event = threading.Event()
        self.samples: list[dict] = []
        self.errors = 0

    def run(self) -> None:
        pids = find_pids()
        all_pids = sorted({p for group in pids.values() for p in group})
        script = SAMPLE_SCRIPT.replace('PIDS', ' '.join(str(p) for p in all_pids))
        ticks_per_s = 100  # USER_HZ on Android
        prev_total = prev_idle = None
        prev_proc: dict[int, int] = {}
        prev_t = None
        with open(self.path, 'w') as fh:
            fh.write('# utc  device_busy%  ' + '  '.join(f'{n}%' for n in TRACKED) + '  mem_avail_MB  swap_free_MB  max_temp_C\n')
            while not self.stop_event.is_set():
                t = time.time()
                try:
                    out = adb('shell', script, timeout=10)
                except Exception as exc:  # sampling is best-effort; count and log, never stop the run
                    self.errors += 1
                    log('WARNING', f'cpu sample failed: {exc}')
                    self.stop_event.wait(self.interval)
                    continue
                lines = out.strip().splitlines()
                cpu = [int(x) for x in lines[0].split()[1:]]
                total, idle = sum(cpu), cpu[3] + cpu[4]
                mem = {l.split(':')[0]: int(l.split()[1]) // 1024 for l in lines[1:3] if ':' in l}
                temps = [int(x) for x in lines[3].split() if x.lstrip('-').isdigit()]
                max_temp = max(temps) / 1000 if temps and max(temps) > 1000 else (max(temps) if temps else None)
                proc_ticks: dict[int, int] = {}
                for l in lines[4:]:
                    # comm may hold spaces; fields after the closing paren are fixed.
                    pid = int(l.split(None, 1)[0])
                    rest = l.rsplit(')', 1)[1].split()
                    proc_ticks[pid] = int(rest[11]) + int(rest[12])  # utime + stime
                if prev_total is not None and prev_t is not None:
                    dt = t - prev_t
                    busy = 100 * (1 - (idle - prev_idle) / max(1, total - prev_total))
                    per = {}
                    for name, group in pids.items():
                        ticks = sum(proc_ticks.get(p, 0) - prev_proc.get(p, proc_ticks.get(p, 0)) for p in group)
                        per[name] = round(100 * ticks / ticks_per_s / dt, 1)
                    sample = {'t': t, 'device_busy': round(busy, 1), **per,
                              'mem_avail_mb': mem.get('MemAvailable'), 'swap_free_mb': mem.get('SwapFree'),
                              'max_temp_c': max_temp}
                    self.samples.append(sample)
                    fh.write(f'{utc_now().isoformat(timespec="seconds")}  {sample["device_busy"]:5.1f}  '
                             + '  '.join(f'{per[n]:5.1f}' for n in TRACKED)
                             + f'  {sample["mem_avail_mb"]}  {sample["swap_free_mb"]}  {max_temp}\n')
                    fh.flush()
                prev_total, prev_idle, prev_proc, prev_t = total, idle, proc_ticks, t
                self.stop_event.wait(max(0.0, self.interval - (time.time() - t)))

    def stop(self) -> None:
        self.stop_event.set()
        self.join(timeout=15)

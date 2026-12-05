"""TV playback harness: press Watch on TV in a headless browser, record the Shield's playback, score it.

Setup (once):
  BIX_WEBVIEW_DEBUG=1 bix/build-apk.sh                 # test build: WebView debugging + player hook
  adb -s 192.168.0.36:5555 install -r bix/out/materialious-webviewdebug.apk
  BIX_QC_CODE=<code> ~/.venvs/playwright/bin/python -I bix/tv-playback/signin.py   # see its docstring

Run:
  PY=~/.venvs/playwright/bin/python
  $PY -I bix/tv-playback/run.py run --video talk-1080p30 --mode hls-auto --seconds 300 --label baseline
  $PY -I bix/tv-playback/run.py matrix --label baseline [--seconds 120] [--videos a,b] [--modes x,y]
  $PY -I bix/tv-playback/run.py restore-settings      # put back settings a crashed run left changed
  $PY -I bix/tv-playback/run.py run ... --no-cdp      # any build: logcat, CPU and screenshots only
  $PY -I bix/tv-playback/run.py cache-check --label baseline [--video talk-1080p30] [--mode hls-auto]
  $PY -I bix/tv-playback/run.py show-settings         # the TV's playback and SponsorBlock settings
  $PY -I bix/tv-playback/build_pools.py               # (re)fill pools.json with fresh, checked videos

--video takes a category from pools.json (each run plays a video of that category the TV
has never played; results/used-ids.jsonl records every ID pressed) or a YouTube ID, which
must be unplayed unless --repeat is given. Each run writes
results/<label>/<UTC>-<video>-<mode>/ with timeline.jsonl, console.log, logcat.txt,
cpu.txt, stall screenshots (at most 20) and summary.json (PASS/FAIL against PLAN.md).

Before each run, while ~/.config/bix/watch-harness/PAUSE exists the harness waits (checked
every 60 s), so Matt can claim the TV. Every run ends (also on errors) by pausing playback
and sending the app to the Shield's home screen.

Modes change synced account settings (defaultQuality); the harness saves the
originals to ~/.config/bix/watch-harness/settings-backup.json before the first
change and puts them back when the command ends.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import adb, device, phone, pools, sponsorblock, tv  # noqa: E402
from harness.common import CONFIG_FILE, PAUSE_FILE, RESULTS_DIR, SETTINGS_BACKUP, STATE_DIR, log, utc_now  # noqa: E402
from harness.score import score  # noqa: E402

MAX_SCREENSHOTS = 20
FIRST_FRAME_TIMEOUT_S = 60

# Redaction for anything written from the app's console or logcat: tokens and long opaque strings.
REDACT_RES = [
    (re.compile(r'([?&](?:pot|token|key|sig|signature|lsig|n|room|cpn|ei|ip|id)=)[^&\s"\']+', re.I), r'\1[redacted]'),
    (re.compile(r'(Bearer |X-Bix-(?:Room|Auth)["\']?\s*[:=]\s*["\']?)[^\s"\',]+', re.I), r'\1[redacted]'),
    (re.compile(r'\b[0-9a-f]{32}\b'), '[redacted-hex32]'),
    (re.compile(r'[A-Za-z0-9_\-+/=]{60,}'), '[redacted-long]'),
]


def redact(text: str) -> str:
    for pattern, repl in REDACT_RES:
        text = pattern.sub(repl, text)
    return text


def load_config() -> dict:
    return json.loads(CONFIG_FILE.read_text())


def resolve_video(key: str, repeat: bool) -> tuple[str, str, float]:
    """(category, YouTube id, start seconds) for a category (its next fresh video) or an explicit ID.

    An explicit ID the TV has already played is refused unless repeat is set, so caches along the
    way cannot make a run look better than first-time viewing.
    """
    if pools.ID_RE.fullmatch(key):
        found = pools.entry_for(key)
        if key in pools.used_ids() and not repeat:
            raise SystemExit(f'{key} has been played on the TV before (results/used-ids.jsonl); pass --repeat to play it again')
        return (found[0], key, float(found[1]['start_s'])) if found else ('adhoc', key, 1.0)
    try:
        entry = pools.pick(key)
    except pools.PoolError as exc:
        raise SystemExit(str(exc)) from exc
    return key, entry['id'], float(entry['start_s'])


def resolve_mode(cfg: dict, key: str) -> dict:
    modes = {**cfg['modes'], **cfg.get('extra_modes', {})}
    if key not in modes:
        raise SystemExit(f'unknown mode {key!r}; config.json has: {", ".join(modes)}')
    return modes[key]


# --- settings backup ---------------------------------------------------------

async def apply_mode(page: Page, mode: dict) -> None:
    backup = json.loads(SETTINGS_BACKUP.read_text()) if SETTINGS_BACKUP.exists() else {}
    for name in mode.get('settings', {}):
        if name not in backup:
            backup[name] = await tv.get_setting(page, name)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_BACKUP.write_text(json.dumps(backup, indent=1))
    SETTINGS_BACKUP.chmod(0o600)
    for name, value in mode.get('settings', {}).items():
        await tv.set_setting(page, name, value)
    await tv.set_playback_path(page, mode.get('path', 'hls'))


async def restore_settings(page: Page) -> None:
    await tv.set_playback_path(page, 'hls')
    if not SETTINGS_BACKUP.exists():
        return
    backup = json.loads(SETTINGS_BACKUP.read_text())
    for name, value in backup.items():
        await tv.set_setting(page, name, value)
        log('INFO', f'restored setting {name}')
    # Give the synced-settings write to the server a moment before the page goes away.
    await page.wait_for_timeout(2000)
    SETTINGS_BACKUP.unlink()


# --- one run -----------------------------------------------------------------

async def wait_while_paused() -> None:
    """Matt can claim the TV: while ~/.config/bix/watch-harness/PAUSE exists, wait (checked every 60 s)."""
    if PAUSE_FILE.exists():
        log('INFO', f'{PAUSE_FILE} exists: waiting until it is removed')
    while PAUSE_FILE.exists():
        await asyncio.sleep(60)


def is_first_frame(s: dict, start_s: float) -> bool:
    return bool(s.get('total')) and s.get('ct') is not None and not s.get('paused') and s['ct'] > start_s - 1 + 0.1 \
        and (s.get('ready') or 0) >= 2


async def run_one(pw, browser, cfg: dict, video_key: str, mode_key: str, seconds: float, label: str,
                  no_cdp: bool = False, repeat: bool = False) -> dict:
    await wait_while_paused()
    name, video_id, start_s = resolve_video(video_key, repeat)
    fresh = video_id not in pools.used_ids()
    mode = resolve_mode(cfg, mode_key) if not no_cdp else {'what': 'no CDP: whatever the app is set to'}
    stamp = utc_now().strftime('%Y%m%dT%H%M%SZ')
    out = RESULTS_DIR / label / f'{stamp}-{name}-{mode_key}'
    out.mkdir(parents=True, exist_ok=True)
    log('INFO', f'run {name} ({video_id}, {"fresh" if fresh else "REPEAT"}) mode {mode_key} for {seconds}s '
                f'-> {out.relative_to(RESULTS_DIR.parent)}')
    sb_segments = sb_wrong = None
    try:
        sb_segments = sponsorblock.fetch_segments(video_id, sponsorblock.SKIPPED)
        sb_wrong = sponsorblock.fetch_segments(video_id, sponsorblock.NOT_SKIPPED)
    except (OSError, ValueError) as exc:  # URLError is an OSError; the criterion is then reported as unknown
        log('WARNING', f'SponsorBlock API for {video_id} failed: {exc}')

    adb.ensure_connected()
    pid = adb.launch_app()
    build = adb.installed_version()
    cdp_browser = page = None
    console: list[str] = []
    if not no_cdp:
        cdp_browser, page = await tv.attach(pw)
        await tv.wait_debug_hook(page)
        await tv.leave_player(page)
        await apply_mode(page, mode)
        page.on('console', lambda m: console.append(f'{utc_now().isoformat(timespec="milliseconds")} {m.type} {m.text}'))
        page.on('pageerror', lambda e: console.append(f'{utc_now().isoformat(timespec="milliseconds")} pageerror {e}'))
        await page.evaluate(tv.INSTALL_EVENTS_JS)

    raw_logcat = out / 'logcat-raw.txt'
    logcat = device.LogcatRecorder(raw_logcat)
    logcat.start()
    cpu = device.CpuSampler(out / 'cpu.txt')
    cpu.start()

    samples: list[dict] = []
    events: list[dict] = []
    shots = 0
    first_frame_t = None
    error: str | None = None
    press_t = time.time()

    def shoot(reason: str) -> None:
        nonlocal shots
        if shots >= MAX_SCREENSHOTS:
            return
        try:
            adb.screenshot(out / f'shot-{shots:02d}-{reason}.png')
            shots += 1
        except adb.AdbError as exc:
            log('WARNING', f'screenshot failed: {exc}')

    try:
        tv_press_ms = await page.evaluate('() => Date.now()') if page else None
        if await asyncio.to_thread(adb.clear_screensaver):
            log('INFO', 'the screensaver came on before the press; woke the Shield with D-pad Down')
        press_t = await phone.press_watch_on_tv(
            browser, video_id, start_s, lambda: pools.mark_used(video_id, name, label, str(out.relative_to(RESULTS_DIR))))
        if no_cdp:
            # Without CDP: screenshots every 15 s and the app's own PLAYBACK log.
            while time.time() - press_t < seconds:
                await asyncio.sleep(15)
                shoot(f'{int(time.time() - press_t):03d}s')
        else:
            assert page is not None and tv_press_ms is not None
            # Wait for the new player, then for its first frame (poll fast for timing).
            deadline = press_t + FIRST_FRAME_TIMEOUT_S
            while time.time() < deadline:
                s = await page.evaluate(tv.SAMPLE_JS)
                s['host_t'] = time.time()
                events.extend(s.pop('events', []))
                await page.evaluate(tv.INSTALL_EVENTS_JS)
                if (s.get('player_created') or 0) > tv_press_ms and s.get('player_video') == video_id:
                    samples.append(s)
                    if is_first_frame(s, start_s):
                        first_frame_t = s['host_t']
                        break
                await asyncio.sleep(0.25)
            if first_frame_t is None:
                shoot('no-first-frame')
                error = f'no first frame within {FIRST_FRAME_TIMEOUT_S}s of the press'
            else:
                end = first_frame_t + seconds
                last_bad = {'freeze': False, 'popup': False}
                next_t = time.time() + 1
                while time.time() < end:
                    await asyncio.sleep(max(0, next_t - time.time()))
                    next_t += 1
                    s = await page.evaluate(tv.SAMPLE_JS)
                    s['host_t'] = time.time()
                    events.extend(s.pop('events', []))
                    if s.get('player_video') not in (None, video_id):
                        error = f'the TV switched to another video ({s.get("path")}) mid-run'
                        samples.append(s)
                        break
                    # The screensaver during playback means the app is not keeping the screen awake.
                    awake = await asyncio.to_thread(adb.wakefulness)
                    s['wakefulness'] = awake
                    if awake != 'Awake':
                        events.append({'type': 'screensaver', 't': s.get('tv_ms'), 'state': awake, 'ct': s.get('ct')})
                        log('WARNING', f'screensaver ({awake}) during playback at {s.get("ct")}s; clearing it with D-pad Down')
                        shoot(f'screensaver-{int(s.get("ct") or 0)}s')
                        await asyncio.to_thread(adb.clear_screensaver)
                    prev = samples[-1] if samples else None
                    samples.append(s)
                    frozen = bool(prev and prev.get('ct') is not None and s.get('ct') is not None
                                  and abs(s['ct'] - prev['ct']) < 0.05 and not s.get('ended'))
                    if frozen and not last_bad['freeze']:
                        shoot(f'freeze-{int(s["ct"])}s')
                    if s.get('popups') and not last_bad['popup']:
                        shoot('popup')
                    last_bad = {'freeze': frozen, 'popup': bool(s.get('popups'))}
                    if s.get('ended'):
                        log('INFO', 'video ended before the planned time')
                        break
    except (phone.PhoneError, tv.TvError, adb.AdbError, PlaywrightError) as exc:
        error = str(exc)
        log('ERROR', f'run failed: {exc}')
        shoot('error')
    finally:
        cpu.stop()
        logcat.stop()
        if page is not None:
            try:
                await tv.leave_player(page)
            except Exception as exc:  # leaving is tidy-up; the run's data is already in hand
                log('WARNING', f'could not leave the player: {exc}')
        if cdp_browser is not None:
            await cdp_browser.close()
        try:
            adb.go_home()  # nothing keeps playing on the TV between runs
        except adb.AdbError as exc:
            log('WARNING', f'could not send the TV home: {exc}')

    # Files.
    with open(out / 'timeline.jsonl', 'w') as fh:
        for s in samples:
            fh.write(json.dumps(s) + '\n')
        for e in events:
            fh.write(json.dumps({'event': e}) + '\n')
    (out / 'console.log').write_text(redact('\n'.join(console)) + ('\n' if console else ''))
    pids = {p for group in device.find_pids().values() for p in group} | ({pid} if pid else set())
    kept = device.filter_logcat(raw_logcat, out / 'logcat.txt', pids)
    (out / 'logcat.txt').write_text(redact((out / 'logcat.txt').read_text(errors='replace')))
    raw_logcat.unlink()

    playback_log = [l for l in (out / 'logcat.txt').read_text().splitlines() if 'PLAYBACK' in l]
    summary = {
        'video': name, 'video_id': video_id, 'fresh': fresh, 'mode': mode_key, 'mode_what': mode.get('what'),
        'label': label, 'build': build, 'started_utc': stamp, 'start_s': start_s, 'cdp': not no_cdp,
        'sponsorblock_segments': {'skipped_categories': sb_segments, 'not_skipped_categories': sb_wrong},
        'error': error,
        'playback_log': {
            'lines': len(playback_log),
            'stall_lines': sum('stall' in l for l in playback_log),
            'recovery_attempts': sum('recovery attempt' in l for l in playback_log),
            'jerky_lines': sum('jerky' in l for l in playback_log),
            'playback_failed': sum('playback failed' in l for l in playback_log),
            'paused_without_viewer': sum('paused without a viewer' in l for l in playback_log),
            'proxy_http_errors': sum('proxy http' in l for l in playback_log),
        },
        'logcat_lines_kept': kept,
    }
    if cpu.samples:
        busy = [c['device_busy'] for c in cpu.samples]
        summary['cpu'] = {
            'device_busy_avg': round(sum(busy) / len(busy), 1), 'device_busy_max': max(busy),
            **{f'{k}_avg': round(sum(c[k] for c in cpu.samples) / len(cpu.samples), 1)
               for k in device.TRACKED},
            'mem_avail_min_mb': min(c['mem_avail_mb'] or 0 for c in cpu.samples),
            'max_temp_c': max((c['max_temp_c'] or 0) for c in cpu.samples),
        }
    if no_cdp:
        bad = summary['playback_log']
        summary['result'] = 'FAIL' if (bad['stall_lines'] or bad['recovery_attempts'] or bad['playback_failed']
                                       or bad['jerky_lines'] or error) else 'PASS (logcat only)'
        summary['reasons'] = [f'{k}={v}' for k, v in bad.items() if v and k != 'lines'] + ([error] if error else [])
    else:
        scored = score(samples, events, console, press_t, first_frame_t, seconds, sb_segments, sb_wrong)
        if error:
            scored['result'] = 'FAIL'
            scored['reasons'].insert(0, error)
        summary.update(scored)
    (out / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n')
    log('INFO', f'{name} {mode_key}: {summary["result"]} ' + '; '.join(summary.get('reasons', []))[:400])
    return summary


# --- commands ----------------------------------------------------------------

def table_row(s: dict) -> str:
    codec = ','.join(s.get('video_codecs') or []) + ' ' + ','.join(str(h) for h in s.get('heights') or [])
    return '\t'.join(str(x) for x in [
        s['video'], s['video_id'], 'fresh' if s.get('fresh') else 'repeat', s['mode'], s['result'], s.get('stalls'),
        len(s.get('freezes') or []), s.get('rebuffer_s'), s.get('max_jump_s'), s.get('dropped_pct'), s.get('startup_s'),
        codec.strip(), ','.join(s.get('manifest') or []), s.get('popup_seen'), s['playback_log']['recovery_attempts'],
        (s.get('sponsorblock') or {}).get('verdict'), (s.get('cpu') or {}).get('device_busy_avg'),
        '; '.join(s.get('reasons') or [])[:200]])


TABLE_HEAD = ('video\tvideo_id\tfresh\tmode\tresult\tstalls\tfreezes\trebuffer_s\tmax_jump_s\tdropped_pct\tstartup_s'
              '\tcodec_height\tmanifest\tpopup\trecoveries\tsponsorblock\tcpu_avg\treasons')


async def cmd_run(args) -> int:
    cfg = load_config()
    async with async_playwright() as pw:
        browser = await phone.open_browser(pw)
        try:
            s = await run_one(pw, browser, cfg, args.video, args.mode, args.seconds, args.label, args.no_cdp, args.repeat)
        finally:
            await restore_after(pw, args.no_cdp)
            await browser.close()
    print(TABLE_HEAD)
    print(table_row(s))
    return 0


async def restore_after(pw, no_cdp: bool) -> None:
    if no_cdp or not SETTINGS_BACKUP.exists():
        return
    adb.launch_app()
    cdp_browser, page = await tv.attach(pw)
    try:
        await tv.wait_debug_hook(page)
        await restore_settings(page)
    finally:
        await cdp_browser.close()
        adb.go_home()


async def cmd_matrix(args) -> int:
    cfg = load_config()
    m = cfg['matrix']
    videos = args.videos.split(',') if args.videos else m['videos']
    modes = args.modes.split(',') if args.modes else m['modes']
    seconds = args.seconds or m['seconds']
    left = pools.remaining()
    short = [v for v in videos if v in left and left[v]['fresh'] < len(modes)]
    if short:
        raise SystemExit(f'not enough fresh videos for {len(modes)} modes in: {", ".join(short)}; extend pools.json')
    summaries = []
    started = time.time()
    async with async_playwright() as pw:
        browser = await phone.open_browser(pw)
        try:
            for mode_key in modes:
                for video_key in videos:
                    s = await run_one(pw, browser, cfg, video_key, mode_key, seconds, args.label)
                    summaries.append(s)
        finally:
            await restore_after(pw, False)
            await browser.close()
    table = [TABLE_HEAD] + [table_row(s) for s in summaries]
    out = RESULTS_DIR / args.label / f'matrix-{utc_now().strftime("%Y%m%dT%H%M%SZ")}.tsv'
    out.write_text('\n'.join(table) + '\n')
    print('\n'.join(table))
    log('INFO', f'matrix: {len(summaries)} runs in {round((time.time() - started) / 60)} min, '
                f'{sum(s["result"] == "PASS" for s in summaries)} PASS; table in {out}')
    return 0 if len(summaries) == len(videos) * len(modes) else 1


async def cmd_cache_check(args) -> int:
    """One fresh video, then the same video from the same point straight after: does a repeat play better?"""
    cfg = load_config()
    _, video_id, _ = resolve_video(args.video, repeat=False)
    runs = []
    async with async_playwright() as pw:
        browser = await phone.open_browser(pw)
        try:
            for repeat in (False, True):
                runs.append(await run_one(pw, browser, cfg, video_id, args.mode, args.seconds, args.label, repeat=repeat))
        finally:
            await restore_after(pw, False)
            await browser.close()
    keys = ['fresh', 'result', 'startup_s', 'stalls', 'rebuffer_s', 'max_jump_s', 'dropped_pct', 'media_played_s']
    report = {'video_id': video_id, 'mode': args.mode, 'seconds': args.seconds,
              'runs': [{k: s.get(k) for k in keys} | {'recoveries': s['playback_log']['recovery_attempts']} for s in runs]}
    out = RESULTS_DIR / args.label / f'cache-check-{utc_now().strftime("%Y%m%dT%H%M%SZ")}.json'
    out.write_text(json.dumps(report, indent=1) + '\n')
    print(json.dumps(report, indent=1))
    log('INFO', f'cache-check written to {out}')
    return 0 if len(runs) == 2 else 1


# Playback-relevant settings the report shows (none of them secret).
SHOWN_SETTINGS = ['defaultQuality', 'proxyVideos', 'backendInUse', 'youTubeJsAlways', 'youTubeJsFallback', 'autoPlay',
                  'autoplayNextByDefault', 'savePlaybackPosition', 'sponsorBlock', 'sponsorBlockCategoriesv2',
                  'sponsorBlockDisplayToast', 'bixMatchFrameRate']


async def cmd_show_settings(args) -> int:
    async with async_playwright() as pw:
        adb.launch_app()
        cdp_browser, page = await tv.attach(pw)
        try:
            await tv.wait_debug_hook(page)
            values = {name: await tv.get_setting(page, name) for name in SHOWN_SETTINGS}
            values['bixDebugPlaybackPath'] = await page.evaluate("() => localStorage.getItem('bixDebugPlaybackPath')")
        finally:
            await cdp_browser.close()
            adb.go_home()
    print(json.dumps(values, indent=1))
    return 0


async def cmd_restore(args) -> int:
    async with async_playwright() as pw:
        adb.launch_app()
        await restore_after(pw, False)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run')
    r.add_argument('--video', required=True)
    r.add_argument('--mode', default='hls-auto')
    r.add_argument('--seconds', type=float, default=300)
    r.add_argument('--label', required=True)
    r.add_argument('--no-cdp', action='store_true')
    mx = sub.add_parser('matrix')
    mx.add_argument('--label', required=True)
    mx.add_argument('--seconds', type=float)
    mx.add_argument('--videos')
    mx.add_argument('--modes')
    r.add_argument('--repeat', action='store_true', help='allow a video ID the TV has already played')
    cc = sub.add_parser('cache-check')
    cc.add_argument('--label', required=True)
    cc.add_argument('--video', default='talk-1080p30', help='a category; one fresh video from it is played twice')
    cc.add_argument('--mode', default='hls-auto')
    cc.add_argument('--seconds', type=float, default=120)
    sub.add_parser('restore-settings')
    sub.add_parser('show-settings')
    args = ap.parse_args()
    if args.cmd == 'run' and args.no_cdp:
        args.mode = 'as-set'
    return asyncio.run({'run': cmd_run, 'matrix': cmd_matrix, 'cache-check': cmd_cache_check, 'restore-settings': cmd_restore,
                        'show-settings': cmd_show_settings}[args.cmd](args))


if __name__ == '__main__':
    sys.exit(main())

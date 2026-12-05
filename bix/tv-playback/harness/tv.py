"""TV side over CDP: attach to the app's WebView and read the player.

Needs a test build (BIX_WEBVIEW_DEBUG=1 bix/build-apk.sh): it opens the WebView
DevTools socket and exposes window.__bixPlayback (src/lib/player/bixPlaybackDebug.ts).
Nothing read here includes tokens, cookies or the Watch-on-TV room.
"""

import json
import time
import urllib.request

from playwright.async_api import Browser, Page, Playwright

from .adb import adb, app_pid
from .common import CDP_PORT, log


class TvError(RuntimeError):
    pass


def forward_devtools(pid: int) -> None:
    name = f'webview_devtools_remote_{pid}'
    # The socket appears once the WebView has started, a few seconds after a cold launch.
    for _ in range(30):
        if name in adb('shell', 'cat', '/proc/net/unix'):
            break
        time.sleep(1)
    else:
        raise TvError(f'no DevTools socket {name} after 30 s: is a BIX_WEBVIEW_DEBUG=1 build installed?')
    adb('forward', f'tcp:{CDP_PORT}', f'localabstract:{name}')
    # Wait until the forwarded endpoint answers.
    for _ in range(20):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{CDP_PORT}/json/version', timeout=3) as resp:
                json.load(resp)
                return
        except OSError:
            time.sleep(0.5)
    raise TvError('the forwarded DevTools endpoint does not answer')


async def attach(pw: Playwright) -> tuple[Browser, Page]:
    pid = app_pid()
    if not pid:
        raise TvError('the app is not running')
    forward_devtools(pid)
    # The WebView's page only shows up while the app is in front; give it a moment after a launch.
    for _ in range(3):
        browser = await pw.chromium.connect_over_cdp(f'http://127.0.0.1:{CDP_PORT}')
        pages = [p for c in browser.contexts for p in c.pages]
        app_pages = [p for p in pages if p.url.startswith('https://www.youtube.com/') or p.url.startswith('https://localhost')]
        if app_pages:
            return browser, app_pages[0]
        await browser.close()
        time.sleep(3)
    raise TvError(f'no app page among {len(pages)} WebView pages (is the app in front?)')


# Installed once per page: records player/element events with the TV's Date.now().
INSTALL_EVENTS_JS = """() => {
  const w = window;
  w.__bixHarness = w.__bixHarness || { events: [], hooked: new WeakSet() };
  const h = w.__bixHarness;
  const push = (type, extra) => { h.events.push({ type, t: Date.now(), ...(extra || {}) }); if (h.events.length > 5000) h.events.shift(); };
  const hook = () => {
    const d = w.__bixPlayback;
    if (d && d.player && !h.hooked.has(d.player)) {
      h.hooked.add(d.player);
      const p = d.player;
      p.addEventListener('buffering', (e) => push('buffering', { on: !!e.buffering }));
      p.addEventListener('error', (e) => push('shaka-error', { code: e.detail && e.detail.code, severity: e.detail && e.detail.severity }));
      p.addEventListener('adaptation', () => push('adaptation'));
      p.addEventListener('variantchanged', () => push('variantchanged'));
      p.addEventListener('stalldetected', () => push('stalldetected'));
      p.addEventListener('gapjumped', () => push('gapjumped'));
    }
    const v = d && d.video;
    if (v && !h.hooked.has(v)) {
      h.hooked.add(v);
      for (const name of ['waiting', 'playing', 'pause', 'play', 'seeking', 'seeked', 'stalled', 'ended', 'error'])
        v.addEventListener(name, () => push('video-' + name, { ct: v.currentTime }));
    }
  };
  hook();
  if (!h.timer) h.timer = setInterval(hook, 200);
  return true;
}"""

SAMPLE_JS = """() => {
  const d = window.__bixPlayback;
  const out = { tv_ms: Date.now(), path: location.pathname.split('/').slice(0, 2).join('/') };
  const v = (d && d.video) || document.querySelector('video');
  if (d) { out.player_video = d.videoId || null; out.player_created = d.createdAt || null; }
  if (v) {
    out.ct = v.currentTime; out.paused = v.paused; out.ended = v.ended; out.seeking = v.seeking;
    out.ready = v.readyState; out.rate = v.playbackRate; out.vw = v.videoWidth; out.vh = v.videoHeight;
    out.duration = isFinite(v.duration) ? v.duration : null;
    let ahead = 0;
    for (let i = 0; i < v.buffered.length; i++)
      if (v.buffered.start(i) <= v.currentTime + 0.1 && v.buffered.end(i) > v.currentTime) ahead = v.buffered.end(i) - v.currentTime;
    out.buffered_ahead = Math.round(ahead * 100) / 100;
    if (v.getVideoPlaybackQuality) { const q = v.getVideoPlaybackQuality(); out.dropped = q.droppedVideoFrames; out.total = q.totalVideoFrames; }
  }
  const p = d && d.player;
  if (p) {
    try {
      const s = p.getStats();
      out.shaka = { stallsDetected: s.stallsDetected, bufferingTime: s.bufferingTime, estimatedBandwidth: Math.round(s.estimatedBandwidth),
        streamBandwidth: s.streamBandwidth, width: s.width, height: s.height, decodedFrames: s.decodedFrames, droppedFrames: s.droppedFrames,
        loadLatency: s.loadLatency, gapsJumped: s.gapsJumped, playTime: s.playTime };
      const t = p.getVariantTracks().find((x) => x.active);
      if (t) out.variant = { videoCodec: t.videoCodec, audioCodec: t.audioCodec, width: t.width, height: t.height, frameRate: t.frameRate, bandwidth: t.bandwidth, mimeType: t.videoMimeType || t.mimeType };
      out.abr = p.getConfiguration().abr.enabled;
      out.buffering = p.isBuffering();
      const uri = p.getAssetUri() || '';
      // The kind only: the URI itself carries the video and session details.
      out.manifest = uri.startsWith('data:') ? 'dash-data (SABR)' : /m3u8|hls/i.test(uri) ? 'hls' : (uri ? 'other' : 'none');
    } catch (e) { out.shaka_error = String(e).slice(0, 200); }
  }
  // Error UI: the branch's "Playback stopped" panel, any visible Retry button, upstream's retry placeholder.
  const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const popups = [];
  for (const el of document.querySelectorAll('button, article, dialog, .toast, .snackbar, [role=alert], [role=dialog]')) {
    const text = (el.innerText || '').trim();
    if (text && /retry|playback stopped|failed|error/i.test(text) && visible(el) && text.length < 400) popups.push(text.replace(/\\s+/g, ' ').slice(0, 160));
  }
  out.popups = [...new Set(popups)].slice(0, 5);
  const a = document.activeElement;
  out.focus = a ? (a.tagName + (a.id ? '#' + a.id : '') + (a.innerText ? ':' + a.innerText.trim().slice(0, 30) : '')) : null;
  const h = window.__bixHarness;
  out.events = h ? h.events.splice(0) : [];
  return out;
}"""

SET_SETTING_JS = """([name, value]) => {
  const d = window.__bixPlayback;
  if (!d || !d.setSetting) throw new Error('window.__bixPlayback is missing: not a BIX_WEBVIEW_DEBUG=1 build');
  return d.setSetting(name, value);
}"""

GET_SETTING_JS = """(name) => {
  const d = window.__bixPlayback;
  if (!d || !d.getSetting) throw new Error('window.__bixPlayback is missing: not a BIX_WEBVIEW_DEBUG=1 build');
  return d.getSetting(name);
}"""


async def wait_debug_hook(page: Page, timeout_s: float = 30) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if await page.evaluate('() => !!(window.__bixPlayback && window.__bixPlayback.setSetting)'):
            return
        await page.wait_for_timeout(500)
    raise TvError('window.__bixPlayback never appeared: is the installed APK a BIX_WEBVIEW_DEBUG=1 build?')


async def get_setting(page: Page, name: str):
    return await page.evaluate(GET_SETTING_JS, name)


async def set_setting(page: Page, name: str, value) -> None:
    got = await page.evaluate(SET_SETTING_JS, [name, value])
    if got != value:
        raise TvError(f'setting {name} reads back {got!r}, wanted {value!r}')


async def set_playback_path(page: Page, path: str) -> None:
    """'hls' (the branch's default on Android TV) or 'sabr' (debug override, see bixDebugForceSabr)."""
    if path == 'sabr':
        await page.evaluate("() => localStorage.setItem('bixDebugPlaybackPath', 'sabr')")
    elif path == 'hls':
        await page.evaluate("() => localStorage.removeItem('bixDebugPlaybackPath')")
    else:
        raise TvError(f'unknown playback path {path!r}')


async def leave_player(page: Page) -> None:
    """Pauses any video and goes back to the app's home so nothing plays between runs."""
    await page.evaluate("() => document.querySelectorAll('video').forEach((v) => v.pause())")
    if '/tv/' in page.url:
        await page.evaluate("() => history.back()")
        await page.wait_for_timeout(1500)
    if '/tv/' in page.url:
        log('WARNING', 'still on the TV player after Back; navigating home')
        await page.evaluate("() => { location.href = '/'; }")
        await page.wait_for_timeout(4000)

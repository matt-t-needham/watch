# TV playback: testing plan

## Deliverable

Videos in Materialious on the Android SHIELD run smoothly when started from the
"Watch on TV" button in a browser.

That is delivered when all of these hold:

1. **A merged PR** on `matt-t-needham/watch` `main` with the fix, and that build
   installed on the Shield (`computer.bix.materialious`).
2. **A repeatable harness** in `bix/tv-playback/`: one command drives a headless
   browser to press Watch on TV, records the TV's playback, and prints a
   pass/fail score. The baseline and final runs are checked in as results.
3. **A results report** (artifact link) comparing baseline with final runs.
4. **A record of our custom patches** (`bix/tv-playback/PATCHES.md`), so any we
   drop can be put back.

## Pass criteria (per run, measured on the Shield)

A run is one video started via Watch on TV and played for 5 minutes, with no
input after the start. It passes when:

| Metric | Source | Pass |
|---|---|---|
| Stalls after first frame | Shaka `stallsDetected` + `buffering` events | 0 |
| Time spent rebuffering | Shaka `bufferingTime` minus startup | < 1 s |
| Jumps | `currentTime` against wall clock, sampled every 1 s | no step > 0.5 s, no backwards step, except SponsorBlock skips |
| SponsorBlock | segments from the SponsorBlock API for the video, against `currentTime` and the app's SponsorBlock log | every sponsor, self-promo, interaction, intro and outro segment the run reaches (those five set to automatic skip on the account; preview, filler and music_offtopic off) is skipped automatically, landing within 1 s of its end; nothing outside a segment is skipped |
| Dropped frames | `getVideoPlaybackQuality()` | < 0.5 % of decoded frames |
| Startup (button press to first frame) | harness timestamps | < 8 s |
| Error popup | DOM check + console | never shown |
| Video codec | Shaka active variant | hardware-decodable on the Shield (H.264, VP9, HEVC; no AV1) |

The whole matrix passes when every run passes twice in a row.

## Test matrix

- **Videos:** five categories: a 1080p30 talk, a 1080p60 game capture, a 4K
  source, a 24 fps film and a long (>1 h) video for a seek-free soak. Each
  category is a pool of at least 8 IDs in the harness config. Every run uses a
  video the TV hasn't played yet (tracked in a used-ID log), because something in
  the pipeline may cache a video and flatter a repeat. "Passes twice in a row"
  means two different fresh videos.
- **Cache check:** one video played twice back to back, to measure whether a
  repeat plays better.
- **Playback modes:** each mode the app offers (proxied/unproxied video, auto
  vs fixed quality, and any others found while building the harness).
- **Builds:** current fork (baseline), stock upstream APK of the same version
  (`us.materialio.app`, installs alongside), then each candidate fix.

## Instrumentation

- **Phone side:** Playwright Chromium (`~/.venvs/playwright`), signed in to
  watch.bix.computer through quick connect, presses Watch on TV.
- **TV side:** test builds turn on WebView debugging. The harness forwards the
  DevTools socket over ADB (`adb forward tcp:9222 localabstract:webview_devtools_remote_<pid>`),
  attaches over CDP, and polls Shaka stats, `<video>` quality and console logs
  every second.
- **Device:** `adb logcat` (WebView, MediaCodec, the app's Node server),
  `dumpsys gfxinfo`, CPU/thermal from `top`/`dumpsys cpuinfo`, and a screenshot
  at each stall.
- **Network:** watch-proxy access log, and request timing from the app's Node
  server (SABR `videoplayback` POST sizes and latency).

Every run writes a JSONL timeline plus a summary into
`bix/tv-playback/results/<build>/<timestamp>/`.

## Steps

1. Build the harness and check it against a run that plays well (a short H.264
   clip at fixed 720p) and one that stalls.
2. Baseline: the current fork across the matrix.
3. Isolate: stock upstream across the same matrix. If upstream is smooth, our
   patches are at fault, so bisect them. If not, the fault is in the
   WebView/Shaka/SABR stack.
4. Fix, starting from the cheapest hypothesis, re-running the matrix after each:
   - AV1 chosen: the Shield has no AV1 decoder, so it decodes in software. Prefer
     VP9/H.264 and cap at 1080p (the WebView renders at 1920x1080).
   - SABR through the in-app Node server too slow: buffer goals, request
     concurrency, or the direct path.
   - Shaka buffering/ABR configuration on a low-power device.
   - The Retry popup: it must take D-pad focus, and pause playback while shown.
   - Last resort (ask Matt first): native ExoPlayer playback for TV.
5. Make the passing build the default, remove the test-only debug flags from
   release builds, and open the PR.

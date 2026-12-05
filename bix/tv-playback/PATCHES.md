# Patches: everything our fork changes against upstream Materialious

Purpose: a complete record, detailed enough to reimplement any patch if we reset the fork to stock upstream.

- **Upstream baseline:** tag `1.18.10` of https://github.com/wardpearce/Materialious (the `upstream` remote; push URL disabled). `materialious/package.json` still says `1.18.10`.
- **How this was built:** `git diff 1.18.10 origin/main` (HEAD 9a4e5e4a), plus `git grep "bix:"`. The diff touches 36 files; every one is listed below.
- **History caveat:** `main` begins with one squashed commit, `5c551287` "Initial commit - forked from mainline", which already contains upstream 1.18.10 plus most patches. Per-patch commit attribution is only possible for later commits. For the earlier patches, the stale local branch `bix` (also `bix-on-1.18.7`, an older rebase) holds the original per-patch commits on 1.18.10. They are quoted below as "ref `xxxxxxxx` (branch `bix`)". Those hashes are not reachable from `main`. Watch on TV, the `bixTvRoom` store, back handlers and the web-sign-in work have no per-patch commit in `bix`; Watch on TV exists only inside `5c551287`.
- Search aid: `grep -rn "bix:" materialious/ bix/ --exclude-dir=node_modules` (32 hits in 24 files, all accounted for below). Patches in `.java`/`.ts` plugin files and new files carry a `bix:` header comment.
- **Playback path legend:** PLAYBACK = touches the player, Shaka, TV player settings, DisplayMode/frame rate, the Android activity/WebView, the Node server in the APK, the web proxy that video requests flow through, or Watch on TV (it starts playback). These are the suspects for a playback bug. NO = cannot affect playback.

Commits after the initial one:

| Commit | Subject |
|---|---|
| `661035f0` | Bump undici 8.10.2 to 8.12.3 (Dependabot, merged as #1) |
| `f1cc518b` | Watch on TV room in a header, APK version from package.json, notes |
| `192ad930` | Web sign-in without the session cookie |
| `4e38f651` | Docs updates (README.md, CLAUDE.md) |
| `826a4891` | Pin web base image, remove Dependabot config |
| `e93d639c` | Match frame rate off by default (merged #11 as `16dec4bd`) |
| `9510659d` | TV player: remote control of speed and quality over an am broadcast (merged #12 as `ecd390b2`) |
| `34a47b39`, `1e3f485d`, `9a4e5e4a` | CLAUDE.md only |

---

## 1. Package ID `computer.bix.materialious`
- **Playback path: NO** (installs beside upstream; does matter for adb commands and the broadcast `-p` target).
- **What/why:** so our APK never collides with upstream's `us.materialio.app`.
- **Files:** `materialious/android/app/build.gradle` (`defaultConfig.applicationId`). Only the applicationId changes; Java package and directory stay `us.materialio.app` (so `BixRemote.java`, `DisplayMode.java` live in `us/materialio/app/`).
- **Commit:** `5c551287`; ref `81384df1` (branch `bix`).
- **Reimplement:** change `applicationId "us.materialio.app"` to `"computer.bix.materialious"`. Do not rename the Java package or `namespace`. Upstream's `versionCode`/`versionName` lines sit next to it and conflict on upstream bumps (our builds overwrite them via sed, see section 17).

## 2. Feed: durations, no Shorts
- **Playback path: NO.**
- **What/why:** the local-engine subscriptions feed used RSS only, so videos had no duration and Shorts, live streams and premieres cluttered it. RSS finds new videos and exact times; one Videos-tab fetch per changed channel gives durations, and the tab itself excludes Shorts and live streams.
- **Files:** `materialious/src/lib/api/youtubejs/subscriptions.ts`.
  - `parseChannelRSS` now returns `number` (videos added) instead of `boolean`, and throws on failure (RSS non-OK, Videos tab failure). It was `Promise<boolean>` returning false on failure.
  - New `parseRSSEntries(xmlDoc)` splits the XML parsing out; detects Shorts via `<link href>` containing `/shorts/` (marked `bix:`).
  - New `getVideosTabLengths(channelId)`: `getChannelContentYTjs(channelId, {type: 'videos'})` mapped to `Map<videoId, lengthSeconds>`; throws if the result has no `videos` list.
  - Candidates = RSS entries not Short with a videoId. `known` = rows already in `localDb.subscriptionFeed` with `lengthSeconds > 0`. For new ones, fetch lengths once; keep only entries in the Videos tab with length > 0 (`subscriptionFeed.put`); streams and unaired premieres (length 0 or absent) are dropped and retried next refresh while RSS still lists them.
  - `getFeedYTjs` filters out stored rows with `lengthSeconds <= 0` (leftovers from the plain-RSS engine).
  - `postSubscribeYTjs` now logs a failed background `parseChannelRSS` instead of ignoring it.
  - Imports: `Video` type, `getChannelContentYTjs`.
- **Commit:** `5c551287`; ref `8137f28e` (branch `bix`).
- **Reimplement:** in `parseChannelRSS`, fetch RSS, parse entries with their links, drop Shorts, check which videoIds are already stored with a length, only then call the channel Videos tab, `put` entries that appear there with length > 0. Throw on any failure so the caller can report the channel. Filter zero-length rows when reading the feed.

## 3. Refresh button on subscriptions
- **Playback path: NO.**
- **What/why:** forced refresh that ignores the cooldown, waits for all channels, names failed channels, and reloads the list when something was added. The page also runs a background refresh on open and shows failures.
- **Files:**
  - `subscriptions.ts`: new exports `FeedRefreshResult` (`{checked, added, failed[{channelId, channelName, reason}]}`) and `refreshFeedYTjs(force = false)`. `refreshPromise` is now `Promise<FeedRefreshResult>`. `getStaleSubscriptions(force)` sets cooldown to 0 when forced and compares `>=` (was `>`). `refreshStaleChannels(force)` collects per-channel outcomes from `Promise.allSettled` and logs each failure. `ensureRefreshRunning` replaced by `refreshFeedYTjs`: a forced call during an unforced running refresh waits for it and then runs again (`refreshForced` flag). `getFeedYTjs` calls `refreshFeedYTjs()` with a logged catch.
  - `materialious/src/routes/(app)/subscriptions/+page.svelte`: Refresh button plus status span (only when `isYTBackend()`), `onMount` background refresh that calls `invalidateAll()` when videos were added, error text class on failure, small style block.
  - `materialious/src/lib/i18n/locales/en.json`: keys `subscriptions.refresh`, `refreshing`, `refreshAdded` ({{count}}), `refreshNothing`, `refreshFailed` ({{channels}}).
- **Commit:** `5c551287`; ref `2e89d63c` (branch `bix`).
- **Reimplement:** add a `force` parameter threaded from a button through the single-flight refresh promise to the stale-channel filter; return a result object instead of void; page button awaits it and shows added/nothing/failed names.

## 4. TV player settings panel (quality, speed, Match frame rate, stats)
- **Playback path: PLAYBACK** (drives Shaka directly: track selection and ABR, playbackRate).
- **What/why:** the TV player hides the mouse-only Settings menu, so there was no quality/speed control on the TV. New panel inside the TV info panel; plain chip buttons in rows so the D-pad focus order reaches them; chosen option has a check icon as well as a colour (Matt is colourblind).
- **Files:**
  - New `materialious/src/lib/components/player/settings/TvPlaybackSettings.svelte`: props `player` (shaka.Player), `playerElement`, `displayRefreshRate`. Polls `refresh()` once a second (so remote changes show). Sections: quality (Auto + heights), speed (`tvRates`), Match frame rate On/Off bound to `playerMatchFrameRateStore`, and a stats line: `<height>p · <fps> fps · display <Hz> Hz · <dropped> of <total> frames dropped` from `getVideoPlaybackQuality()`.
  - New `materialious/src/lib/player/tvPlayback.ts`: shared helpers `tvRates` (`playbackRates` filtered 0.5 to 2), `qualityHeights(player)` (distinct heights, desc), `activeVideoTrack`, `isAutoQuality` (`getConfiguration().abr.enabled`), `chooseAutoQuality` (`configure({abr:{enabled:true}})`), `chooseQualityHeight(player, height)` (best frameRate then bandwidth at that height; `selectVideoTrack(track, true)` then `setActiveVideoTrack(player)` imported from `Settings.svelte`; returns false when none), `chooseSpeed` (sets `playbackRate`). The helpers file came in with the remote-control commit `9510659d`, which extracted them from the panel. Originally the panel had them inline.
  - `materialious/src/lib/components/player/Player.svelte`: new optional prop `onShakaPlayer?: (player: shaka.Player) => void`, called right after `player = new shaka.Player();` (before `player.configure({...})`).
  - `materialious/src/routes/(no-layout)/tv/[slug]/+page.svelte`: `shakaPlayer` state captured via `<Player onShakaPlayer={(p) => (shakaPlayer = p)}>`; renders `<TvPlaybackSettings>` as the first section of the info body when both `shakaPlayer` and `playerElement` exist.
  - `materialious/src/lib/stores/player.ts`: see section 5.
  - `en.json`: `player.controls.matchFrameRate` "Match frame rate", `display` "display", `droppedFrames` "{{dropped}} of {{total}} frames dropped".
- **Commit:** `5c551287`; ref `dd37dff9` (branch `bix`); tvPlayback.ts extraction in `9510659d`.
- **Reimplement:** the one hook upstream needs is the `onShakaPlayer` callback in `Player.svelte` so the TV page can reach the Shaka instance. Everything else is new files plus one section in the TV page.

## 5. Refresh-rate matching (DisplayMode)
- **Playback path: PLAYBACK** (Android activity window attributes, mode switch while a video loads). Documented cause of freezes on the Shield, hence off by default.
- **What/why:** switch the display to a refresh rate that is an exact multiple of the video's fps (24 fps on 59.94 Hz judders). Only modes at the current resolution are considered. Off by default because the mode switch on load froze playback on the Shield.
- **Files:**
  - New `materialious/android/app/src/main/java/us/materialio/app/DisplayMode.java` (Capacitor plugin `DisplayMode`): `current()` returns `{refreshRate, width, height}` of the display mode; `matchFrameRate({fps})` scans `Display.getSupportedModes()` at the current physical resolution, accepts modes where `round(rate/fps) >= 1` and `|rate - multiple*fps| <= rate*0.0005`, prefers the current mode if it already qualifies, else the highest-rate multiple, then sets `window.attributes.preferredDisplayModeId` (no-op if unchanged) and returns `{matched, refreshRate}` (logs a `WARNING` when nothing fits); `reset()` sets `preferredDisplayModeId = 0`. All on the UI thread.
  - `MainActivity.java`: `registerPlugin(DisplayMode.class); // bix` (before `super.onCreate`).
  - New `materialious/src/lib/android/plugins/displayMode.ts`: `registerPlugin('DisplayMode')` with a web stub that throws `unavailable`.
  - `materialious/src/lib/stores/player.ts`: new `playerMatchFrameRateStore = persist(writable(false), createStorage(), 'bixMatchFrameRate')`. It started as default on and was flipped to off in `e93d639c`.
  - TV page `+page.svelte`: `matchFrameRate()` (reads the active variant track's `frameRate`; skips if it equals `matchedFps`; when the store is off it resets once and refreshes `displayRefreshRate`), wired by `$effect` to Shaka events `loaded`, `adaptation`, `variantchanged`, and a second `$effect` on the store; `onMount` reads `displayMode.current()` into `displayRefreshRate`; `onDestroy` calls `displayMode.reset()`.
- **Commits:** `5c551287`; ref `dd37dff9`; default flipped in `e93d639c`.
- **Reimplement:** Java plugin as above (approach: `preferredDisplayModeId`, never change resolution), TS wrapper, store default `false`, TV page effects. If playback freezes appear, first test with the store off and with these effects removed; `onDestroy` reset also runs on every TV page teardown.

## 6. D-pad spatial navigation in the TV panel
- **Playback path: PLAYBACK** (TV player page key handling; unhandled keys fall through to seek).
- **What/why:** upstream walked a flat focus list for Up/Down/Left/Right; the settings chips made that unusable. Now Up/Down goes to the nearest item in the row above/below, Left/Right along the same row.
- **Files:** TV page `+page.svelte`.
  - `getInfoFocusables()` now filters out invisible elements (`getClientRects().length > 0`).
  - New `spatialTarget(from, key)`: measures bounding boxes; for Up/Down takes the candidates with the smallest vertical gap (tolerance 8px, ignores overlap beyond 4px and same-row elements), chooses the smallest horizontal offset; for Left/Right restricts to the same row and the correct side, smallest gap then vertical offset. Skips elements that contain or are contained by the source.
  - `moveInfoFocus(key)` (replaces `moveInfoFocus(direction)`): with no focus inside the panel, Up goes to the last focusable, other keys to the first. Focuses target and `scrollIntoView({block:'nearest', inline:'nearest'})`.
  - `handleInfoKeyDown`: only the four arrow keys; when nothing is further in that direction and the key is not Up, `preventDefault()` and set `keydownHandledMovement` so the video does not seek. Up with no target falls through (so Up can leave the panel).
- **Commit:** `5c551287`; ref `dd37dff9`.
- **Reimplement:** replace the index-walk with a geometry search as described.

## 7. Back closes the TV panel
- **Playback path: PLAYBACK** (Android Back handling on the TV player page).
- **What/why:** Back should close the info panel, not leave the video.
- **Files:** new `materialious/src/lib/backHandlers.ts` (`addBackHandler(fn): () => void`, `runBackHandlers(): boolean`; newest first; a handler returning true consumes Back). `materialious/src/routes/+layout.svelte`: first line of the `App.addListener('backButton', ...)` callback: `if (runBackHandlers()) return;`. TV page: `const removeBackHandler = addBackHandler(() => { if (!showInfo) return false; closeInfo(); return true; })`, removed in `onDestroy`.
- **Commit:** `5c551287`; ref `dd37dff9`.
- **Reimplement:** a stack of handlers consulted before the existing backButton logic.

## 8. Remote control of speed and quality (`BixRemote`)
- **Playback path: PLAYBACK** (changes playbackRate and Shaka tracks on command; exported broadcast receiver in the app).
- **What/why:** av_control sets speed and quality over adb. `am broadcast -a computer.bix.materialious.REMOTE -p computer.bix.materialious --es cmd state|speed|quality [--es value <v>]`. It is an ordered broadcast: result code 1 with the player state JSON as data, or 3 with a reason. It can only read and change speed/quality of an already-playing video.
- **Files:**
  - New `BixRemote.java` (Capacitor plugin `BixRemote`): `load()` registers a `BroadcastReceiver` (`RECEIVER_EXPORTED`, because adb is another process) for action `computer.bix.materialious.REMOTE`; unregisters in `handleOnDestroy`. `@PluginMethod report({state})` validates it parses as a JSON object and stores it in a volatile `lastState` (default `{"player":false}`). `handle()`: `state` replies with the stored state; `speed`/`quality` need a value and `player:true`, are validated against the last reported `speeds` (1e-9 tolerance) or `qualities` (or `auto`), then fire `notifyListeners("remoteCommand", {cmd, value})` and reply with the state from before the change. Failures reply code 3 with a reason and log a `WARNING`. `reply` only acts for ordered broadcasts.
  - `MainActivity.java`: `registerPlugin(BixRemote.class); // bix`.
  - New `materialious/src/lib/android/plugins/bixRemote.ts`: `RemoteState`/`RemoteCommand` types, `reportRemoteState(state)` (stringifies, logs failures), web stub that throws `unavailable`.
  - TV page: `reportPlayer(player, element)` sends `{player:true, speed, speeds: tvRates, quality: 'auto'|height, qualities}`; `applyRemoteCommand` validates again, then calls the shared `tvPlayback.ts` choosers and re-reports. An `$effect` (native platform only) subscribes to Shaka events `loaded, variantchanged, adaptation, trackschanged, abrstatuschanged` and element `ratechange` to report, adds the `remoteCommand` listener (handles the add/remove race with a `stopped` flag), and on cleanup reports `{player:false}`.
  - `TvPlaybackSettings.svelte` and `tvPlayback.ts` were refactored in the same commit so panel and remote share choosers.
- **Commit:** `9510659d` (PR #12, merge `ecd390b2`).
- **Reimplement:** the receiver plus the report/listener loop above. Keep validation on both sides.

## 9. App user agent for non-Google hosts (Android Node server)
- **Playback path: PLAYBACK** (the Node server inside the APK proxies every YouTube request; the host regex decides which requests get the desktop UA).
- **What/why:** `Materialious-bix (Android)` for everything that is not YouTube/Google, so watch-proxy's log can tell the app from a desktop browser. YouTube and Google hosts keep the desktop UA disguise.
- **Files:** `materialious/static/nodejsAndroid/index.js`: constants `APP_USER_AGENT`, `DISGUISED_HOSTS` (regex: youtube.com, youtu.be, googlevideo.com, google.com, ytimg.com, ggpht.com, googleapis.com, youtube-nocookie.com, with subdomains), `userAgentFor(hostname)`; `proxyRequest` uses `'user-agent': userAgentFor(parsedUrl.hostname)` instead of the fixed `USER_AGENT`. If a YouTube-related host is missing from the regex, requests to it carry the app UA, a candidate for playback failures.
- **Commit:** `5c551287`; ref `724565ed` (branch `bix`).
- **Reimplement:** as above; keep the disguise list in sync when YouTube adds hosts.

## 10. Watch on TV
- **Playback path: PLAYBACK** (starts playback on the TV by navigating the TV app to `/tv/<id>?time=`; also adds a long-lived SSE stream in the APK; adds a `CORS_HEADERS` entry in the Node server).
- **What/why:** send a video from the phone or browser to the TV app through upstream's login-less watch-party relay. The room name (`bixTvRoom`, a 128-bit hex string held in the account's encrypted synced settings) is the secret.
- **Files:**
  - New `materialious/src/lib/watchOnTv.ts`: `watchOnTvAvailable()` (`isMaterialiousAccountActive()`); `readRoom`/`createRoom` through `getKeyValue`/`addOrUpdateKeyValue` (reads back to confirm the save); `sendToTv(videoId, time)` POSTs `{event:'goToVideo', videoId, sent, currentTime: max(0,time) + random()/1000}` to `/api/watchParty/bix-tv` with header `X-Bix-Room`. The sub-millisecond random offset makes each send unique because the relay replays its last event, freshly stamped, to new listeners. `sendToTvAndReport` shows toasts (`watchOnTv.sent/noTv/failed`). `listenForTv(onPlay)`: loop with reconnect backoff 2s to 60s, reads the SSE stream with `backendFetch` (not EventSource, so the Android proxy supplies CORS), parses blocks, accepts only `goToVideo` per `watchPartyEventSchema`, drops events older than 60 s, and drops duplicates via `localStorage['bixTvLastHandled'] = "<videoId>@<currentTime>"`. Only the TV creates the room.
  - `materialious/src/lib/stores/backend.ts`: `bixTvRoomStore = persist(writable(), createStorage(), 'bixTvRoom')`.
  - `materialious/src/lib/externalSettings/settings.ts`: registers `{name:'bixTvRoom', store: bixTvRoomStore, schema: zString, excludeFromBookmarklet: true}` in `persistedStores` (imports the store). Required, or the server's key/value allowlist rejects the setting.
  - `materialious/src/routes/api/watchParty/[roomId]/+server.ts`: `resolveRoom(pathRoomId, headers)`: for the path id `bix-tv` the room is `bix-tv:<X-Bix-Room>` (header must match `^[0-9a-f]{32}$`, else 400); other paths behave as upstream. Used in both `GET` (SSE) and `POST`. The secret never reaches URL/access logs.
  - `materialious/static/nodejsAndroid/index.js`: adds `'X-Bix-Room'` to `CORS_HEADERS`.
  - `materialious/src/routes/+layout.svelte`: new `onMount` block; when `platform === 'androidTV'` and `isMaterialiousAccountActive()` (re-evaluated on `rawMasterKeyStore` and `configBackendCache` changes) it starts `listenForTv`, navigating via `goto(resolve('/tv/[videoId]' + (time >= 1 ? '?time=<floor>' : ''), {videoId}))`; stops when no longer wanted. Time under 1 s means resume from watch history. Imports: `listenForTv`, `resolvePlatform`, `isMaterialiousAccountActive`.
  - Sender UI: `materialious/src/routes/(app)/watch/[slug]/+page.svelte` (button next to Share; sends `playerCurrentTime`, pauses the local player on success; imports `isAndroidTv`, `sendToTvAndReport`, `watchOnTvAvailable`), `materialious/src/lib/components/thumbnail/VideoThumbnail.svelte` ("Watch on TV" entry in the tile menu, sends time 0, hidden on the TV itself).
  - `en.json`: `watchOnTv.button` "Watch on TV", `sent`, `noTv`, `failed` ({{reason}}).
- **Commits:** `5c551287` (original); `f1cc518b` moved the room from the URL path into the `X-Bix-Room` header (`resolveRoom`, `CORS_HEADERS`, `watchOnTv.ts`).
- **Reimplement:** sender POSTs the existing `goToVideo` watch-party event with a random sub-ms time offset; TV listens on the SSE stream and navigates; room in synced settings, secret carried in a header only.

## 11. Web sign-in without the session cookie
- **Playback path: PLAYBACK (web only).** Every YouTube request in the browser goes through `/api/proxy/`, and the poToken minter is part of video playback. A wrong header or an auth regression here means 401s on the web player; it does not affect the APK (the patch is gated to `Capacitor.getPlatform() === 'web'` and `isOwnBackend()`).
- **What/why:** the session cookie (Path `/api`, 60 days) lapses while the page's token still works, which left every proxied request 401 (no videos, no feed). The web client sends the token itself as `X-Bix-Auth`; the server accepts it only under `/api/proxy/` and strips it before forwarding. Not `Authorization`, since the proxy forwards that.
- **Files:**
  - `materialious/src/hooks.server.ts` in `handle`: if `locals.userId` is unset and header `x-bix-auth` is present and the path starts with `/api/proxy/`, set `locals.userId = unsign(bixAuth, env.COOKIE_SECRET)` when valid.
  - `materialious/src/routes/api/proxy/[urlToProxy]/+server.ts`: add `'x-bix-auth'` to the list of stripped request headers (next to `cookie`).
  - `materialious/src/lib/fetchProxy.ts`: `proxyAuthToken()` returns `authTokenStore` on web with an own backend; `fetchProxied` sets `X-Bix-Auth` on the rebuilt `Request`, and also in `requestOptions.headers` (youtubei.js calls `fetch(request, {headers})`, and those options replace the Request's headers); the `XMLHttpRequest.prototype.open` patch now calls the original `open` then `setRequestHeader('X-Bix-Auth', token)` for proxied URLs (previously `return`ed the call). Imports `get`, `authTokenStore`.
  - `materialious/src/lib/web/youtube/minter.ts`: the poToken call changes from `fetch('/api/poToken/', ...)` to `backendFetch('/api/poToken', ...)` (import from `$lib/api/backend/request`), so it carries the page token.
- **Commit:** `192ad930`.
- **Reimplement:** as above. Header must be stripped in the proxy or the login token leaks to YouTube.

## 12. Pinned web base image
- **Playback path: PLAYBACK (indirect)**: a Node version change in the web server could change proxy behaviour; it is pinned so it only moves deliberately.
- **Files:** `materialious/FullDockerfile` (both `FROM`s) `node:26-alpine` to `node:26.12.1-alpine`, with a `bix:` comment on the first.
- **Commit:** `826a4891`.
- **Reimplement:** pin an exact Node release; bump together with upstream releases.

## 13. Dependabot removed
- **Playback path: NO.**
- **Files:** deleted `.github/dependabot.yml` (npm weekly for `/materialious`, `/materialious/electron`, `/materialious/shared`).
- **Commit:** `826a4891`. Upstream's other GitHub workflows still ship and never run on push.
- **Reimplement:** delete the file. Restoring it re-creates update branches on our repo.

## 14. Dependency bump: undici 8.12.3
- **Playback path: NO** (undici is used by the Node server; a bump only, not our code).
- **Files:** `materialious/package.json` (`undici` `^8.10.2` to `^8.12.3`), `materialious/package-lock.json` (4 lines changed; lockfile churn only).
- **Commit:** `661035f0` (merge `72b759e2`). A reset to stock upstream drops it, which is fine if upstream's pinned version works.

## 15. Docs: README and CLAUDE.md
- **Playback path: NO.**
- **Files:** `README.md` (fork banner and change list prepended; upstream text below it unchanged), `CLAUDE.md` (new; the fork's operating notes, including the Patches list, upstream-update procedure and deployment).
- **Commits:** `5c551287`, `4e38f651`, later CLAUDE.md edits `34a47b39`, `1e3f485d`, `9a4e5e4a`.

## 16. Android build and APK signing (`bix/`)
- **Playback path: NO** (build only). It determines which source the APK has, but contains no runtime code.
- **Files:**
  - `bix/android.Dockerfile`: multi-stage image mirroring upstream's prod-android workflow. JDK 21 base; Node 24.11.1 tarball verified against SHASUMS256.txt; Android command-line tools (checksum pinned) with `platforms;android-36`, `build-tools;36.0.0`, `platform-tools`; `deps` stage (`npm ci` in root, `shared/`, `static/nodejsAndroid/`); `build` stage takes `VERSION_CODE`/`VERSION_NAME` build args, runs `npm run build && npm prune --omit=dev && npx cap sync android`, `sed`s `versionCode`/`versionName` in `app/build.gradle`, runs `gradlew assembleRelease`, copies the universal unsigned APK to `/unsigned.apk`. Build context is `materialious/`.
  - `bix/build-apk.sh`: builds the image, zipaligns and signs with the key in `~/.config/bix/watch-tv-apk/` (`release.jks`, `keystore.pass`; kept outside the repo; every build must use the same key or the TV refuses the update), outputs `bix/out/materialious.apk`. `VERSION_CODE` = minutes since epoch; `VERSION_NAME` = `<upstream package.json version>-bix.<UTC yyyymmddHHMM>` (reads the version from `materialious/package.json`; `f1cc518b` changed this from a hard-coded value). Logs an `ERROR` line if the key is missing.
  - `bix/.gitignore`: `out/`.
- **Commits:** `5c551287` (original; ref `3dd497ee` "bix: APK build and notes"), `f1cc518b` (version from package.json).
- **Reimplement:** the Dockerfile and script are self-contained; recreate from this description. `bix/tv-playback/` (this folder) is separate working material, not a patch.

---

## Not a patch, but noted
- Lockfile churn: only `materialious/package-lock.json` (undici, see 14).
- Nothing else differs from 1.18.10. Verified: the `git diff 1.18.10 origin/main --stat` file list is fully covered below.

## Summary table

| # | Patch | Playback path? | Files | Commit |
|---|---|---|---|---|
| 1 | Package ID | NO | `android/app/build.gradle` | `5c551287` |
| 2 | Feed durations, no Shorts | NO | `src/lib/api/youtubejs/subscriptions.ts` | `5c551287` |
| 3 | Refresh button | NO | `subscriptions.ts`, `routes/(app)/subscriptions/+page.svelte`, `en.json` | `5c551287` |
| 4 | TV player settings panel | PLAYBACK | `TvPlaybackSettings.svelte`, `lib/player/tvPlayback.ts`, `Player.svelte`, `routes/(no-layout)/tv/[slug]/+page.svelte`, `en.json` | `5c551287`, `9510659d` |
| 5 | Refresh-rate matching | PLAYBACK | `DisplayMode.java`, `MainActivity.java`, `plugins/displayMode.ts`, `stores/player.ts`, TV `+page.svelte` | `5c551287`, `e93d639c` |
| 6 | D-pad spatial navigation | PLAYBACK | TV `+page.svelte` | `5c551287` |
| 7 | Back closes TV panel | PLAYBACK | `lib/backHandlers.ts`, `routes/+layout.svelte`, TV `+page.svelte` | `5c551287` |
| 8 | Remote control (BixRemote) | PLAYBACK | `BixRemote.java`, `MainActivity.java`, `plugins/bixRemote.ts`, `tvPlayback.ts`, `TvPlaybackSettings.svelte`, TV `+page.svelte` | `9510659d` |
| 9 | App user agent | PLAYBACK | `static/nodejsAndroid/index.js` | `5c551287` |
| 10 | Watch on TV | PLAYBACK | `lib/watchOnTv.ts`, `stores/backend.ts`, `externalSettings/settings.ts`, `api/watchParty/[roomId]/+server.ts`, `nodejsAndroid/index.js`, `routes/+layout.svelte`, `watch/[slug]/+page.svelte`, `VideoThumbnail.svelte`, `en.json` | `5c551287`, `f1cc518b` |
| 11 | Web sign-in without cookie | PLAYBACK (web only) | `hooks.server.ts`, `api/proxy/[urlToProxy]/+server.ts`, `lib/fetchProxy.ts`, `lib/web/youtube/minter.ts` | `192ad930` |
| 12 | Pinned base image | indirect | `materialious/FullDockerfile` | `826a4891` |
| 13 | Dependabot removed | NO | `.github/dependabot.yml` (deleted) | `826a4891` |
| 14 | undici bump | NO | `package.json`, `package-lock.json` | `661035f0` |
| 15 | Docs | NO | `README.md`, `CLAUDE.md` | `5c551287`, `4e38f651`, later |
| 16 | APK build and signing | NO | `bix/android.Dockerfile`, `bix/build-apk.sh`, `bix/.gitignore` | `5c551287`, `f1cc518b` |

## Coverage check

All 36 files in `git diff 1.18.10 origin/main --stat`: `.github/dependabot.yml` (13), `CLAUDE.md` (15), `README.md` (15), `bix/.gitignore` (16), `bix/android.Dockerfile` (16), `bix/build-apk.sh` (16), `FullDockerfile` (12), `android/app/build.gradle` (1), `BixRemote.java` (8), `DisplayMode.java` (5), `MainActivity.java` (5, 8), `package-lock.json` (14, lockfile), `package.json` (14), `hooks.server.ts` (11), `plugins/bixRemote.ts` (8), `plugins/displayMode.ts` (5), `subscriptions.ts` (2, 3), `backHandlers.ts` (7), `Player.svelte` (4), `TvPlaybackSettings.svelte` (4, 8), `VideoThumbnail.svelte` (10), `externalSettings/settings.ts` (10), `fetchProxy.ts` (11), `en.json` (3, 4, 10), `player/tvPlayback.ts` (4, 8), `stores/backend.ts` (10), `stores/player.ts` (5), `watchOnTv.ts` (10), `web/youtube/minter.ts` (11), `subscriptions/+page.svelte` (3), `watch/[slug]/+page.svelte` (10), `tv/[slug]/+page.svelte` (4 to 8, 10), `routes/+layout.svelte` (7, 10), `api/proxy/[urlToProxy]/+server.ts` (11), `api/watchParty/[roomId]/+server.ts` (10), `static/nodejsAndroid/index.js` (9, 10).

All 32 `bix:` grep hits are in these files, each covered above (24 files). Unattributed: none by content. By commit, patches 1 to 7, 9, 10 (original form), 2, 3, 15, 16 sit in the squashed `5c551287`; the reference hashes come from the stale `bix` branch and are not verified against what `5c551287` contains beyond matching content.

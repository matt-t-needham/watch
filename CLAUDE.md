# CLAUDE.md — materialious (bix fork)

Our fork of [Materialious](https://github.com/wardpearce/Materialious)
(AGPL-3.0), based on upstream **1.18.10**. It's built two ways from this one
tree:

- **Web server** — `watch` in bix-infra's compose builds `materialious/`
  with upstream's `FullDockerfile`; it serves watch.bix.computer behind
  `watch-proxy`.
- **Android TV app** — `bix/build-apk.sh` → `computer.bix.materialious`,
  installed on the Shield over adb.

Both must stay on the same upstream version, and the server must never move
back a version (its database may have migrated).

## Commands

```bash
# Web server (from bix-infra) — about 10 s of downtime
cd /home/matt/apps/bix-infra && docker compose build watch && docker compose up -d watch

# TV app
bix/build-apk.sh                          # → bix/out/materialious.apk (Docker; ~4 min)
adb connect 192.168.0.36:5555             # the Shield (Developer options → Network debugging)
adb -s 192.168.0.36:5555 install -r bix/out/materialious.apk   # restarts the app if open

# Type check / lint (upstream has no tests): run in the deps stage
docker build -f bix/android.Dockerfile --target deps -t materialious-deps materialious
# then copy the tree into a container from it with /src/node_modules and
# /src/shared/node_modules, and run `npm run check` (baseline: 0 errors,
# 59 warnings) and `npx eslint <changed files>`; `npx prettier --write` too.
```

The APK is signed with the key in `~/.config/bix/watch-tv-apk/` (named after
the retired watch_tv app); losing that key means uninstalling first, which
wipes the TV's sign-in and local feed. Android has no self-updater
(Electron-only), so nothing offers upstream's APK. The 04:00 nightly restart
pulls `origin/main` (fast-forward only) and rebuilds the web server, so
merging deploys it; don't merge web changes you haven't checked. The TV app is
never built nightly.

## Git

- `origin` (`matt-t-needham/watch`) is ours. `upstream` is fetch-only (its
  push URL is `DISABLED-do-not-push-to-upstream`).
- `main` starts at one squashed commit (upstream 1.18.10 plus our patches), so
  it shares **no history** with upstream: you can't rebase or merge upstream
  into it. Local `bix` and `bix-on-1.18.7` are stale reference branches.

**Everyday changes:** mark our code with `bix:` comments; type check, lint,
prettier; build and deploy whichever outputs the change touches (web: browser
`src/`, `hooks.server.ts`, `routes/api`; APK: anything reaching the TV,
including `android/` and `static/nodejsAndroid/`; usually both); add a line to
**Patches** for anything new.

**Taking a new upstream release** — it goes in as a patch:

```bash
git fetch upstream --tags
OLD=1.18.10 NEW=<new tag>                       # OLD = the version this file names
git diff $OLD $NEW > /tmp/upstream-$NEW.patch
git apply -3 /tmp/upstream-$NEW.patch           # 3-way; stages what applies, conflicts get markers
git status                                      # fix every conflict; grep for <<<<<<<
grep -rn "bix:" materialious/src materialious/android materialious/static | wc -l   # our changes still there?
```

Read upstream's release notes first: a new database migration means the
server can't go back afterwards. Then check each **Patch** survived, type
check, build and install the APK, deploy the web server, update "based on
upstream" here and in bix-infra's `CLAUDE.md`, and commit as `Upstream $NEW`.
Upstream's `android/app/build.gradle` version lines sit next to our
`applicationId` and may conflict, as may `FullDockerfile`'s base image.

**Offering a change back upstream** (optional): `git switch -c upstream-pr
upstream/main`, cherry-pick, drop bix-only bits, push to a GitHub fork of
upstream and open the PR from there (never push to `upstream`). Generic fixes
are candidates (proxy sign-in, TV panel D-pad); `bix:`-specific ones aren't.

**Dependabot is off** (upstream's config opened update branches on our repo);
dependency bumps arrive with upstream releases. Upstream's GitHub workflows
came with the fork; they never run on push and would fail without upstream's
secrets.

## Patches

Everything we've changed, to check against a new upstream release. `grep -rn
"bix:"` finds the code.

- **Package ID** `computer.bix.materialious` (upstream `us.materialio.app`), so it never collides.
- **Pinned web base image** in `FullDockerfile`; bump it deliberately.
- **Feed: durations, no Shorts** (`api/youtubejs/subscriptions.ts`): RSS finds
  new videos, one Videos-tab fetch per changed channel gives durations; Shorts,
  streams and premieres are skipped. A failed channel throws.
- **Refresh button** on subscriptions: ignores the cooldown, names failed
  channels; the page reloads when the background refresh adds anything.
- **TV player settings** panel (quality, speed, Match frame rate, stats).
- **Refresh-rate matching** (`DisplayMode.java`): off by default because the
  mode switch on load froze playback on the Shield.
- **D-pad in the TV panel**: Up/Down to the nearest row (upstream walked a flat list).
- **App user agent** `Materialious-bix (Android)` for non-Google hosts, so
  watch-proxy's log can tell the app apart.
- **Watch on TV** (`src/lib/watchOnTv.ts`): the phone POSTs to upstream's
  login-less watch-party relay; the room name (`bixTvRoom`, a synced setting
  that must be registered in `externalSettings/settings.ts` or the server
  rejects it) is the secret, so it travels in an `X-Bix-Room` header, never a
  URL or log. The relay replays its last event, so each send carries a random
  sub-ms time offset and the TV remembers the last one it handled. Time 0
  means "resume from history".
- **Web sign-in doesn't depend on the cookie**: the session cookie lapses
  while the token still works, so `fetchProxy.ts` sends the token as
  `X-Bix-Auth` (only accepted under `/api/proxy/`, stripped before
  forwarding; `Authorization` is forwarded, so it can't be used).
- **Back closes the TV panel** (`src/lib/backHandlers.ts`).
- **Remote control of speed and quality** (`BixRemote.java`), used by
  av_control over adb: `am broadcast -a computer.bix.materialious.REMOTE -p
  computer.bix.materialious --es cmd state|speed|quality [--es value <v>]`;
  result 1 with the player state JSON, or 3 with a reason. It can only read
  and change speed/quality.

## Gotchas

- TV mode (`isAndroidTv()`) only switches on inside the APK; in a browser or
  WebView the same pages get the desktop layout, unusable with a D-pad.
- On Android, YouTube requests go through a Node server inside the app, so the
  TV fetches from its own IP — the home IP the Rage pipeline also uses.
- First run: answer "No" to Invidious, then Settings → Interface →
  Materialious URL `https://watch.bix.computer`, then Login → quick connect
  (code from Settings → Account → Quick connect on a signed-in device).
- watch-proxy masks personal data in its access log (`nginx/watch.conf`), so
  diagnosing from the log means working from request shapes, not which video
  or room.
- SponsorBlock does nothing until categories are chosen (synced per account).
  "Manual" segments offer Skip in a toast the D-pad may not reach — use
  "automatic" on TV.

## Deployment

Port 3013: watch (watch.bix.computer), behind `watch-proxy` (holds the port,
writes `logs/watch/access.log`); own login (SQLite) + Cloudflare Access with a
home-IP bypass for the TV app; data in `/home/matt/materialious/data`
(outside the apps tree). `MATERIALIOUS_REGISTRATION=true docker compose up -d
watch` opens sign-up; a plain `up -d watch` closes it.

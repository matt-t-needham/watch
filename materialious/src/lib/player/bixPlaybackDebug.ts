// bix: test-only hook for the TV playback harness (bix/tv-playback/). Loaded
// only in builds made with BIX_WEBVIEW_DEBUG=1 (bix/build-apk.sh), which also
// turn on WebView debugging; release builds never import this module. The
// harness attaches over CDP and reads window.__bixPlayback: a setter for the
// playback settings it switches between runs (from app start, +layout.svelte),
// and the live shaka player and <video> element (from Player.svelte). Synced
// settings reach the account as if changed in Settings, so the harness puts
// them back afterwards.
import type shaka from 'shaka-player/dist/shaka-player.ui';
import { get, type Writable } from 'svelte/store';
import { persistedStores } from '#lib/externalSettings/settings';
import { parseWithSchema } from '#lib/externalSettings';
import { playerMatchFrameRateStore } from '#lib/stores/player';

// TV-only settings that aren't in the synced list. Synced ones go through their
// schema (note zBoolean coerces "false" to true, so pass real booleans).
const localStores: Record<string, Writable<boolean>> = {
	bixMatchFrameRate: playerMatchFrameRateStore
};

function getSetting(name: string): unknown {
	const synced = persistedStores.find((entry) => entry.name === name);
	if (synced) return get(synced.store);
	const local = localStores[name];
	if (local) return get(local);
	throw new Error(`Unknown setting ${name}`);
}

function setSetting(name: string, value: unknown): unknown {
	const synced = persistedStores.find((entry) => entry.name === name);
	if (synced) {
		const parsed = parseWithSchema(synced.schema, value);
		if (parsed === undefined) throw new Error(`Setting ${name} rejected the value`);
		synced.store.set(parsed);
		return get(synced.store);
	}
	const local = localStores[name];
	if (!local) throw new Error(`Unknown setting ${name}`);
	if (typeof value !== 'boolean') throw new Error(`Setting ${name} takes true or false`);
	local.set(value);
	return get(local);
}

export interface BixPlaybackDebug {
	getSetting: (name: string) => unknown;
	setSetting: (name: string, value: unknown) => unknown;
	player?: shaka.Player;
	video?: HTMLMediaElement;
	videoId?: string;
	// Date.now() when this player was created; the harness waits for one newer than its button press.
	createdAt?: number;
}

declare global {
	interface Window {
		__bixPlayback?: BixPlaybackDebug;
	}
}

function debugObject(): BixPlaybackDebug {
	window.__bixPlayback ??= { getSetting, setSetting };
	return window.__bixPlayback;
}

export function exposeSettings() {
	debugObject();
}

export function exposePlayer(
	player: shaka.Player,
	video: HTMLMediaElement | undefined,
	videoId: string
) {
	Object.assign(debugObject(), { player, video, videoId, createdAt: Date.now() });
}

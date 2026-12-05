// bix: test-only hook for the TV playback harness (bix/tv-playback/). Loaded
// only in builds made with BIX_WEBVIEW_DEBUG=1 (bix/build-apk.sh), which also
// turn on WebView debugging; release builds never import this module. The
// harness attaches over CDP and reads window.__bixPlayback: the live shaka
// player and <video> element, and a setter for the playback settings it
// switches between runs (synced settings reach the account, as if changed in
// Settings, so the harness puts them back afterwards).
import type shaka from 'shaka-player/dist/shaka-player.ui';
import { get, type Writable } from 'svelte/store';
import { persistedStores } from '$lib/externalSettings/settings';
import { parseWithSchema } from '$lib/externalSettings';
import { playerMatchFrameRateStore } from '$lib/stores/player';

// TV-only settings that aren't in the synced list. Values are taken as given
// (synced ones go through their schema; note zBoolean coerces "false" to true).
const localStores: Record<string, Writable<unknown>> = {
	bixMatchFrameRate: playerMatchFrameRateStore
};

function findStore(name: string): { store: Writable<unknown>; parse: (raw: unknown) => unknown } {
	const synced = persistedStores.find((entry) => entry.name === name);
	if (synced) return { store: synced.store, parse: (raw) => parseWithSchema(synced.schema, raw) };
	const local = localStores[name];
	if (local) return { store: local, parse: (raw) => raw };
	throw new Error(`Unknown setting ${name}`);
}

export interface BixPlaybackDebug {
	player: shaka.Player;
	video: HTMLMediaElement | undefined;
	videoId: string;
	createdAt: number;
	getSetting: (name: string) => unknown;
	setSetting: (name: string, value: unknown) => unknown;
}

declare global {
	interface Window {
		__bixPlayback?: BixPlaybackDebug;
	}
}

export function exposePlayer(
	player: shaka.Player,
	video: HTMLMediaElement | undefined,
	videoId: string
) {
	window.__bixPlayback = {
		player,
		video,
		videoId,
		createdAt: Date.now(),
		getSetting: (name) => get(findStore(name).store),
		setSetting: (name, value) => {
			const { store, parse } = findStore(name);
			const parsed = parse(value);
			if (parsed === undefined) throw new Error(`Setting ${name} rejected the value`);
			store.set(parsed);
			return get(store);
		}
	};
}

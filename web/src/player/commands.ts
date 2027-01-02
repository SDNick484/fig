import { signal, type Signal } from '@preact/signals'
import { persistedSignal } from '../storage'

// What panes may ask of the player, and what they may know about it, without
// depending on it. The player itself is built on top of these.

/** The saved playlist the working playlist was loaded from. */
export interface LoadedFrom {
  playlistId: number
  name: string
  revision: number
}

export interface PlayerCommands {
  append(ids: number[]): void
  /** Before everything that is queued. */
  playNext(ids: number[]): void
  queue(ids: number[]): void
  playNow(ids: number[]): void
  replace(ids: number[], from?: LoadedFrom): void
  seek(ms: number): void
  togglePlay(): void
  /** Takes back the last replace or removal. Missing until the player can. */
  undo?(): void
  /** For a tap that plays something once the server has answered: iOS needs to see the tap. */
  unlock?(): void
  /** Replaces the working playlist with an endless one that starts with `ids`, and plays it. */
  playEndlessly?(playlistId: number, name: string, ids: number[]): void
  /** Ends the endless playlist, and brings back the one it replaced. */
  goBack?(): void
}

const nothing = () => {}

/** Call as commands.current.append(ids). The player replaces `current`. */
export const commands: { current: PlayerCommands } = {
  current: {
    append: nothing,
    playNext: nothing,
    queue: nothing,
    playNow: nothing,
    replace: nothing,
    seek: nothing,
    togglePlay: nothing,
  },
}

export interface DeviceSettings {
  quality: 'auto' | 'original' | 'smaller'
  shared: boolean
  lastPlayedAt: number | null // Unix seconds
  theme: 'auto' | 'light' | 'dark'
}

function parseSettings(value: unknown): DeviceSettings | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const { quality, shared, lastPlayedAt, theme } = value as Record<string, unknown>
  return {
    quality: quality === 'original' || quality === 'smaller' ? quality : 'auto',
    shared: shared === true,
    lastPlayedAt: typeof lastPlayedAt === 'number' ? lastPlayedAt : null,
    theme: theme === 'light' || theme === 'dark' ? theme : 'auto',
  }
}

/** Settings of this device, kept in browser storage. Assign a new object to change one. */
export const deviceSettings: Signal<DeviceSettings> = persistedSignal(
  'fig.deviceSettings',
  { quality: 'auto', shared: false, lastPlayedAt: null, theme: 'auto' },
  parseSettings,
)

/** The track the player holds, or null. Only the player writes it. */
export const nowPlaying = signal<{ trackId: number; positionMs: number; playing: boolean } | null>(null)

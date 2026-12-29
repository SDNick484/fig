// The lock screen, the media keys, and the title of the browser tab.
import { computed, effect, type ReadonlySignal } from '@preact/signals'
import { coverUrl } from '../covers/coverVersion'
import type { RadioShown } from '../radio/player'
import type { Player } from './createPlayer'

/** While there is one, it is shown in place of the song. */
interface Radio {
  readonly radio?: ReadonlySignal<RadioShown | null>
}
type Controls = Pick<Player, 'shown' | 'playing' | 'position' | 'tracks' | 'play' | 'pause' | 'previous' | 'next' | 'seek'> & Radio

/** The system counts on by itself, so it only has to hear about a difference this large. */
const DRIFT_MS = 1000

export function connectMediaSession(
  player: Controls,
  session: MediaSession | undefined = (navigator as Partial<Navigator>).mediaSession,
  now: () => number = () => Date.now(),
): () => void {
  if (!session) return () => {}

  const actions: [MediaSessionAction, MediaSessionActionHandler][] = [
    ['play', () => player.play()],
    ['pause', () => player.pause()],
    ['previoustrack', () => player.previous()],
    ['nexttrack', () => player.next()],
    ['seekto', ({ seekTime }) => {
      if (seekTime !== undefined) player.seek(seekTime * 1000)
    }],
  ]
  for (const [action, handler] of actions) {
    try {
      session.setActionHandler(action, handler)
    } catch {
      // This browser does not know the action.
    }
  }

  const trackId = computed(() => player.shown.value?.trackId ?? null)
  const station = computed(() => player.radio?.value?.station.name ?? null)
  const title = computed(() => player.radio?.value?.title ?? null)
  const stopMetadata = effect(() => {
    if (station.value !== null) {
      if (typeof MediaMetadata === 'undefined') return
      session.metadata = new MediaMetadata(
        title.value === null ? { title: station.value } : { title: title.value, artist: station.value },
      )
      return
    }
    const id = trackId.value
    const track = id === null ? undefined : player.tracks.get(id)
    if (typeof MediaMetadata === 'undefined') return
    session.metadata = track
      ? new MediaMetadata({
          title: track.title || 'Unknown',
          artist: track.artist,
          album: track.album,
          artwork: ([300, 1000] as const).map((size) => ({
            src: coverUrl(track.id, size),
            sizes: `${size}x${size}`,
            type: 'image/jpeg',
          })),
        })
      : null
  })

  let told: { trackId: number | null; playing: boolean; lengthMs: number; positionMs: number; at: number } | null = null
  const stopPosition = effect(() => {
    const live = station.value !== null
    // Radio has no position, like a player with nothing in it.
    const id = live ? null : trackId.value
    const playing = player.playing.value
    const { lengthMs, positionMs } = live ? { lengthMs: 0, positionMs: 0 } : player.position.value
    session.playbackState = id === null && !live ? 'none' : playing ? 'playing' : 'paused'

    const at = now()
    if (told?.trackId === id && told.playing === playing && told.lengthMs === lengthMs) {
      const expected = told.positionMs + (playing ? at - told.at : 0)
      if (Math.abs(positionMs - expected) < DRIFT_MS) return
    }
    told = { trackId: id, playing, lengthMs, positionMs, at }
    try {
      if (id === null || !(lengthMs > 0 && Number.isFinite(lengthMs))) session.setPositionState()
      else {
        const position = Math.min(Math.max(0, positionMs), lengthMs) / 1000
        session.setPositionState({ duration: lengthMs / 1000, position, playbackRate: 1 })
      }
    } catch {
      // Not there in older browsers, and it refuses values it does not like.
    }
  })

  return () => {
    stopMetadata()
    stopPosition()
  }
}

/** The song, or the station, in the title of the browser tab. */
export function connectTitle(player: Pick<Player, 'shown' | 'tracks'> & Radio): () => void {
  const title = computed(() => {
    const live = player.radio?.value
    if (live) return [live.title, live.station.name].filter(Boolean).join(', ')
    const track = player.tracks.get(player.shown.value?.trackId ?? 0)
    if (!track) return 'fig'
    return [track.title || 'Unknown', track.artist].filter(Boolean).join(', ')
  })
  return effect(() => {
    document.title = title.value
  })
}

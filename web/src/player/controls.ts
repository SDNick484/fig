// Songs or radio: whichever of the two is in use gets the buttons, here and on the lock screen.
import { computed, effect, untracked, type ReadonlySignal } from '@preact/signals'
import type { RadioPlayer, RadioShown } from '../radio/player'
import type { Player } from './createPlayer'

type Songs = Pick<
  Player,
  'playing' | 'play' | 'pause' | 'previous' | 'next' | 'seek' | 'sleep' | 'setSleep' | 'onSleepOver'
>

export interface Controls {
  /** What the radio shows, or null while the player bar belongs to songs. */
  readonly radio: ReadonlySignal<RadioShown | null>
  /** Someone wants sound, so the button to show is Pause. */
  readonly playing: ReadonlySignal<boolean>
  play(): void
  pause(): void
  togglePlay: () => void
  previous(): void
  next(): void
  /** In milliseconds. Radio has no position, and does nothing. */
  seek(ms: number): void
}

/** Joins the two players. What starts in one of them ends the other, within the same tap. */
export function createControls(songs: Songs, radio: RadioPlayer): Controls & { dispose(): void } {
  const live = () => radio.shown.peek() !== null
  const playing = computed(() => (radio.shown.value ? radio.playing.value : songs.playing.value))
  const play = () => (live() ? radio.resume() : songs.play())
  const pause = () => (live() ? radio.pause() : songs.pause())

  const whenStarted = (one: ReadonlySignal<boolean>, run: () => void) =>
    effect(() => {
      if (one.value) untracked(run)
    })
  const stops = [
    whenStarted(radio.playing, () => {
      songs.pause()
      // Radio has no end of a song to wait for. A timer with minutes goes on.
      if (songs.sleep.peek() === 'song') songs.setSleep(null)
    }),
    whenStarted(songs.playing, () => radio.stop()),
  ]
  // Paused and not stopped, so that Play in the morning brings the station back.
  songs.onSleepOver(() => {
    if (radio.playing.peek()) radio.pause()
  })

  return {
    radio: radio.shown,
    playing,
    play,
    pause,
    togglePlay: () => (playing.peek() ? pause() : play()),
    previous: () => (live() ? radio.previous() : songs.previous()),
    next: () => (live() ? radio.next() : songs.next()),
    seek(ms) {
      if (!live()) songs.seek(ms)
    },
    dispose() {
      for (const stop of stops) stop()
    },
  }
}

// The two players of the page, one for songs and one for radio, and what joins them. Their workings
// are in createPlayer.ts and in radio/player.ts.
import { effect } from '@preact/signals'
import { api, profileId } from '../api/client'
import { noteRadioListening } from '../profiles/device'
import { warmMoodbar } from '../moodbar/fetch'
import { currentProfile } from '../profiles/current'
import { createRadioPlayer, type RadioPlayer } from '../radio/player'
import { quietAudio, silenceWorks } from '../radio/silence'
import { stations } from '../radio/stations'
import { commands } from './commands'
import { createControls, type Controls } from './controls'
import { createPlayer, type Player } from './createPlayer'
import { createEngine } from './engine'
import { twoPlayersWork } from './gapless'
import { inUse } from './inUse'
import { connectMediaSession, connectTitle } from './mediaSession'
import { playableCodecs } from './playable'
import { volume } from './volume'

export type { Player, Shown } from './createPlayer'

const audio = new Audio()
const spare = twoPlayersWork(navigator) ? new Audio() : undefined

/**
 * iOS lets an element play without a tap only after it was started in one. The server is asked
 * before a song plays, and by then the tap may no longer count, so the first tap uses it up.
 */
let unlocked = false
function unlock(): void {
  if (unlocked) return
  unlocked = true
  spare?.load()
  if (!audio.paused) return
  if (audio.src) {
    // Never heard, because it is paused again at once.
    ;(audio.play() as Promise<void> | undefined)?.catch(() => {})
    audio.pause()
  } else {
    audio.load()
  }
}

function storage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

let codecs: string[] | null = null

const timers = {
  set: (run: () => void, ms: number) => setTimeout(run, ms),
  clear: (timer: unknown) => clearTimeout(timer as ReturnType<typeof setTimeout>),
}

export const player: Player = createPlayer({
  engine: createEngine({ audio, spare }),
  unlock,
  storage: storage(),
  page: { window, document },
  timers,
  playable: () => (codecs ??= playableCodecs()),
  request: (path, { method, body, profileId: profile, keepalive }) =>
    api(path, { method, body, profile, keepalive }),
  onNext(trackId) {
    if (profileId.peek() === null) return
    void warmMoodbar(trackId, currentProfile.peek()?.settings.moodbarStyle ?? 'normal')
  },
})

/** The tracks of the working playlist by id. The playlist pane reads its rows here. */
export const tracks = player.tracks

/** Stations. It has an element of its own, so that a song stays where it is. */
export const radio: RadioPlayer = createRadioPlayer({
  audio: new Audio(),
  createSilence: silenceWorks(navigator) ? quietAudio : null,
  stations,
  volume,
  request: (path, signal) => api(path, { signal }),
  page: { window, document },
  timers,
  onTick() {
    player.checkSleep()
    noteRadioListening()
  },
})

/** The buttons, for whichever of the two is in use. The player bar and the lock screen take these. */
export const controls: Controls = createControls(player, radio)
commands.current = { ...commands.current, togglePlay: controls.togglePlay }
inUse.value = { radio, controls }

const both = { ...player, ...controls }
connectMediaSession(both)
connectTitle(both)
effect(() => {
  audio.volume = volume.value
  if (spare) spare.volume = volume.value
})

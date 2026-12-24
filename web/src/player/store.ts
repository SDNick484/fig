// The one player of the page. Its workings are in createPlayer.ts.
import { effect } from '@preact/signals'
import { api, profileId } from '../api/client'
import { warmMoodbar } from '../moodbar/fetch'
import { currentProfile } from '../profiles/current'
import { createPlayer, type Player } from './createPlayer'
import { createEngine } from './engine'
import { twoPlayersWork } from './gapless'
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

export const player: Player = createPlayer({
  engine: createEngine({ audio, spare }),
  unlock,
  storage: storage(),
  page: { window, document },
  timers: {
    set: (run, ms) => setTimeout(run, ms),
    clear: (timer) => clearTimeout(timer as ReturnType<typeof setTimeout>),
  },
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

connectMediaSession(player)
connectTitle(player)
effect(() => {
  audio.volume = volume.value
  if (spare) spare.volume = volume.value
})

// Sound that nobody hears, for the time in which the radio has none. A locked Android phone takes
// the sound and the network from a page that no longer plays (docs/radio-lab.md, cases 5 to 8).
import { twoPlayersWork } from '../player/gapless'

/**
 * Ten seconds of a tone too low and too faint to hear. Chrome gives a clip of 5 seconds or less no
 * place on the lock screen, and takes what is below -72 dB for no sound. This is at -60 dB.
 */
export function quietClip(): Blob {
  const rate = 8000
  const count = rate * 10
  const wav = new DataView(new ArrayBuffer(44 + count * 2))
  const word = (at: number, letters: string) =>
    [...letters].forEach((letter, i) => wav.setUint8(at + i, letter.charCodeAt(0)))
  word(0, 'RIFF')
  wav.setUint32(4, 36 + count * 2, true)
  word(8, 'WAVEfmt ')
  wav.setUint32(16, 16, true)
  wav.setUint16(20, 1, true)
  wav.setUint16(22, 1, true)
  wav.setUint32(24, rate, true)
  wav.setUint32(28, rate * 2, true)
  wav.setUint16(32, 2, true)
  wav.setUint16(34, 16, true)
  word(36, 'data')
  wav.setUint32(40, count * 2, true)
  for (let i = 0; i < count; i++) {
    wav.setInt16(44 + i * 2, Math.round(33 * Math.sin((2 * Math.PI * 20 * i) / rate)), true)
  }
  return new Blob([wav.buffer], { type: 'audio/wav' })
}

/**
 * Where a second element may play beside the one of the radio: on computers, as for songs, and on
 * Android, where the trials were made. The two hardly ever sound together, so what keeps songs
 * from using two elements on a phone does not count here. On an iPhone or iPad nobody has tried.
 */
export function silenceWorks(browser: Pick<Navigator, 'userAgent' | 'maxTouchPoints'>): boolean {
  return /Android/.test(browser.userAgent) || twoPlayersWork(browser)
}

/** An element that plays the clip over and over. Its volume stays full, or it would be no sound. */
export function quietAudio(): HTMLAudioElement {
  const audio = new Audio(URL.createObjectURL(quietClip()))
  audio.loop = true
  return audio
}

export interface Silence {
  /** Does nothing while it plays, so that there is no gap. */
  start(): void
  stop(): void
}

export interface SilenceOptions {
  /** Called once, inside the first tap. Null where the browser cannot play two things. */
  create: (() => HTMLAudioElement) | null
  /** Someone else paused it, such as a phone call. */
  onPaused: () => void
  /** Several times a second while it plays, also where the timers of the page stand still. */
  onBeat: () => void
}

export function createSilence({ create, onPaused, onBeat }: SilenceOptions): Silence {
  let audio: HTMLAudioElement | null = null
  let on = false

  function make(): HTMLAudioElement | null {
    const made = create?.() ?? null
    made?.addEventListener('pause', () => {
      if (on && made.paused) onPaused()
    })
    made?.addEventListener('timeupdate', () => {
      if (on) onBeat()
    })
    return made
  }

  return {
    start() {
      on = true
      audio ??= make()
      // Refused, it is only missing. The radio goes on trying without it.
      if (audio?.paused) (audio.play() as Promise<void> | undefined)?.catch(() => {})
    },
    stop() {
      on = false
      audio?.pause()
    },
  }
}

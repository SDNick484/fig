// Test helper: a radio player with fake elements and a fake server.
import { signal } from '@preact/signals'
import { vi } from 'vitest'
import type { RadioNow, Station } from '../api/types'
import { fakePage, timers } from '../listening/testing'
import { FakeAudio, settled } from '../player/fakeAudio'
import { createRadioPlayer, type RadioOptions } from './player'

export const JAZZ: Station = { id: 1, name: 'Example Jazz', kind: 'mp3', bitrate: 128 }
export const CLASSICAL: Station = { id: 2, name: 'Sample Classical', kind: 'aac', bitrate: 96 }
export const TEST_FM: Station = { id: 3, name: 'Test FM', kind: 'mp3', bitrate: null }

export function setupRadio(overrides: Partial<RadioOptions> = {}) {
  const audio = new FakeAudio()
  const quiet = new FakeAudio()
  const page = fakePage()
  const stations = signal<Station[] | null>([JAZZ, CLASSICAL, TEST_FM])
  const volume = signal(1)
  /** The questions about what plays, and what they are answered with. An Error is thrown. */
  const asked: { path: string; signal: AbortSignal }[] = []
  const server: { now: () => RadioNow | Error | Promise<RadioNow> } = {
    now: () => ({ title: null, problem: null }),
  }
  const radio = createRadioPlayer({
    audio: audio.element,
    createSilence: vi.fn(() => quiet.element),
    stations,
    volume,
    async request(path, abort) {
      asked.push({ path, signal: abort })
      const answer = await server.now()
      if (answer instanceof Error) throw answer
      return answer
    },
    page,
    timers,
    ...overrides,
  })

  /** The streams that were joined, by station and by what they were asked with. */
  const joins = () =>
    audio.loads.map((path) => {
      const url = new URL(path, 'http://radio.example.com')
      const value = (name: string) => {
        const text = url.searchParams.get(name)
        return text === null ? null : Number(text)
      }
      return { station: Number(url.pathname.split('/')[4]), n: value('n')!, from: value('from'), at: value('at') }
    })

  return {
    audio, quiet, page, stations, volume, asked, server, radio, joins,
    /** The stream begins to sound. A live one has no length. */
    async begin() {
      await audio.ready(Infinity)
      await settled()
    },
    /** There is sound for this long. */
    async hear(seconds: number) {
      for (let i = 0; i < seconds; i++) {
        await vi.advanceTimersByTimeAsync(1000)
        audio.advance(1)
      }
      await settled()
    },
    /** The server ends the stream. */
    async cut() {
      audio.duration = audio.currentTime
      audio.finish()
      await settled()
    },
    /** A join that is refused. */
    async refuse() {
      audio.fail(4)
      await settled()
    },
  }
}

export type SetupRadio = ReturnType<typeof setupRadio>

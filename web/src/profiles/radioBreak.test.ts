// Radio that plays counts as listening for the question who is listening.
import { signal } from '@preact/signals'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { deviceSettings, nowPlaying } from '../player/commands'
import { inUse, type InUse } from '../player/inUse'
import type { RadioShown } from '../radio/player'
import { breakIsOver, kindAsked, lastChosenAt, noteRadioListening, nowSeconds } from './device'

const shown = signal<RadioShown | null>(null)
const playing = signal(false)

beforeEach(() => {
  vi.useFakeTimers()
  profileId.value = 1
  kindAsked.value = true
  lastChosenAt.value = null
  nowPlaying.value = null
  deviceSettings.value = { ...deviceSettings.value, shared: true, lastPlayedAt: nowSeconds() - 3600 }
  inUse.value = { radio: { shown, playing } } as unknown as InUse
  shown.value = null
  playing.value = false
})
afterEach(() => {
  inUse.value = null
  profileId.value = null
  vi.useRealTimers()
})

test('the break is not over while radio plays', () => {
  expect(breakIsOver()).toBe(true)
  playing.value = true
  expect(breakIsOver()).toBe(false)
})

test('the break starts when the radio was last heard', () => {
  shown.value = { status: 'playing' } as RadioShown
  noteRadioListening()
  expect(deviceSettings.value.lastPlayedAt).toBe(nowSeconds())
  vi.advanceTimersByTime(29 * 60_000)
  expect(breakIsOver()).toBe(false)
  vi.advanceTimersByTime(60_000)
  expect(breakIsOver()).toBe(true)
})

test('radio without sound is not listening', () => {
  const before = deviceSettings.value.lastPlayedAt
  shown.value = { status: 'stalled' } as RadioShown
  noteRadioListening()
  expect(deviceSettings.value.lastPlayedAt).toBe(before)
})

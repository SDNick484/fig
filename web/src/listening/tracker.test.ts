import { beforeEach, describe, expect, test } from 'vitest'
import type { PlayEvent } from '../api/types'
import { ListenTracker } from './tracker'

let time: number
let events: PlayEvent[]
let tracker: ListenTracker
let seed: number

beforeEach(() => {
  time = 1_000_000_500
  events = []
  seed = 0
  tracker = new ListenTracker({
    emit: (event) => events.push(event),
    now: () => time,
    random: (bytes) => bytes.fill(++seed),
  })
})

/** Plays on from one position to another, with a tick every `step` of real time. */
function play(fromMs: number, toMs: number, step = 250): void {
  tracker.tick(fromMs, true)
  for (let at = fromMs; at < toMs; ) {
    const next = Math.min(at + step, toMs)
    time += next - at
    at = next
    tracker.tick(at, true)
  }
}

const kinds = () => events.map((event) => event.kind)

describe('when a play counts', () => {
  test.each([
    [60_000, 31_000],
    [200_000, 100_000],
    [1_200_000, 240_000],
    [31_500, 31_000],
  ])('a track of %i ms counts at %i ms heard', (length, need) => {
    tracker.start(7, length)
    play(0, need - 250)
    expect(events).toEqual([])
    play(need - 250, need)
    expect(kinds()).toEqual(['play'])
  })

  test('the event is emitted at once, with its id, fraction, and time', () => {
    tracker.start(7, 60_000)
    play(0, 31_000)
    expect(events).toEqual([
      {
        id: '01'.repeat(16),
        trackId: 7,
        kind: 'play',
        fraction: 1,
        at: 1_000_031,
        startedAt: 1_000_000,
      },
    ])
  })

  test('a short track counts when it ends, and not before', () => {
    tracker.start(7, 20_000)
    play(0, 19_900)
    expect(events).toEqual([])
    tracker.ended()
    expect(kinds()).toEqual(['play'])
  })

  test('a track barely over 31 seconds counts when the first tick came late', () => {
    tracker.start(7, 31_200)
    play(400, 31_200)
    tracker.ended()
    expect(kinds()).toEqual(['play'])
  })

  test('the end counts the last stretch when no tick reported it', () => {
    tracker.start(7, 200_000)
    play(0, 60_000)
    tracker.tick(150_000, true) // a jump, so nothing
    time += 50_000
    tracker.ended()
    expect(kinds()).toEqual(['play'])
  })

  test('one listen gives at most one event', () => {
    tracker.start(7, 60_000)
    play(0, 50_000)
    tracker.leave(50_000)
    tracker.ended()
    tracker.leave(10_000)
    expect(kinds()).toEqual(['play'])
  })

  test('the same track starting again is a new listen with a new id', () => {
    for (let i = 0; i < 2; i++) {
      tracker.start(7, 60_000)
      play(0, 60_000)
      tracker.ended()
    }
    expect(kinds()).toEqual(['play', 'play'])
    expect(events[0]?.id).not.toBe(events[1]?.id)
  })
})

describe('heard time', () => {
  test('a 60 second gap in which the song advanced 60 seconds counts in full', () => {
    tracker.start(7, 200_000)
    tracker.tick(0, true)
    time += 60_000
    tracker.tick(60_000, true)
    expect(events).toEqual([])
    time += 40_000
    tracker.tick(100_000, true)
    expect(kinds()).toEqual(['play'])
  })

  test('a seek forward of 60 seconds within one second counts at most that second', () => {
    tracker.start(7, 60_000)
    play(0, 29_000)
    time += 1000
    tracker.tick(89_000, true)
    expect(events).toEqual([]) // 30 s heard, not 31
    play(89_000, 90_000)
    expect(kinds()).toEqual(['play'])
  })

  test('a seek backwards counts nothing', () => {
    tracker.start(7, 60_000)
    play(0, 20_000)
    time += 1000
    tracker.tick(5000, true)
    play(5000, 15_900)
    expect(events).toEqual([])
    play(15_900, 16_000)
    expect(kinds()).toEqual(['play'])
  })

  test('playback stalled by the network counts nothing', () => {
    tracker.start(7, 60_000)
    play(0, 30_000)
    for (let i = 0; i < 10; i++) {
      time += 10_000
      tracker.tick(30_000, true)
    }
    expect(events).toEqual([])
  })

  test('time spent paused does not count, nor does a seek made while paused', () => {
    tracker.start(7, 200_000)
    play(0, 50_000)
    time += 250
    tracker.tick(50_250, false)
    time += 600_000
    tracker.tick(180_000, false)
    time += 600_000
    tracker.tick(180_000, true)
    expect(events).toEqual([])
    play(180_000, 199_000)
    tracker.leave(199_000)
    expect(events).toEqual([]) // 69 s heard of 100
  })

  test('seeking to 90 percent and hearing the end does not count a 5 minute song', () => {
    tracker.start(7, 300_000)
    play(0, 1000)
    tracker.tick(270_000, true)
    play(270_000, 300_000)
    tracker.ended()
    expect(events).toEqual([])
  })

  test('the first tick of a restored position counts nothing', () => {
    tracker.start(7, 60_000)
    time += 3_600_000
    tracker.tick(40_000, true)
    expect(events).toEqual([])
  })

  test('the clock going backwards takes nothing away', () => {
    tracker.start(7, 60_000)
    play(0, 30_000)
    time -= 100_000
    tracker.tick(30_500, true)
    play(30_500, 31_500)
    expect(kinds()).toEqual(['play'])
  })
})

describe('skips', () => {
  test('a skip carries the position divided by the length', () => {
    tracker.start(7, 200_000)
    play(0, 50_000)
    tracker.leave(50_000)
    expect(events).toMatchObject([{ kind: 'skip', fraction: 0.25, trackId: 7 }])
  })

  test.each([
    ['5 seconds heard is not enough', 200_000, 5000, []],
    ['more than 5 seconds heard is', 200_000, 5250, ['skip']],
  ])('%s', (_name, length, heard, expected) => {
    tracker.start(7, length)
    play(0, heard)
    tracker.leave(heard)
    expect(kinds()).toEqual(expected)
  })

  test.each([
    [55_000, []],
    [54_000, ['skip']],
  ])('leaving at %i of 60000 needs more than 5 seconds left', (position, expected) => {
    tracker.start(7, 60_000)
    play(0, 6000)
    tracker.tick(position, true)
    tracker.leave(position)
    expect(kinds()).toEqual(expected)
  })

  test('leaving counts the last stretch, which can make it a play', () => {
    tracker.start(7, 60_000)
    tracker.tick(0, true)
    time += 40_000
    tracker.leave(40_000)
    expect(kinds()).toEqual(['play'])
  })
})

describe('the length the browser reports', () => {
  test('replaces the tag length', () => {
    tracker.start(7, 400_000)
    tracker.tick(0, true, 100_000)
    play(0, 50_000)
    expect(kinds()).toEqual(['play'])
  })

  test.each([0, NaN, Infinity])('is ignored when it is %s', (length) => {
    tracker.start(7, 60_000)
    tracker.tick(0, true, length)
    play(0, 31_000)
    expect(kinds()).toEqual(['play'])
  })

  test('without any length, a play counts at 4 minutes and there is no skip', () => {
    tracker.start(7, 0)
    play(0, 60_000, 1000)
    tracker.leave(60_000)
    expect(events).toEqual([])
    tracker.start(7, 0)
    play(0, 240_000, 1000)
    expect(kinds()).toEqual(['play'])
  })
})

describe('when a play started', () => {
  test('is the first tick that plays, in whole seconds', () => {
    time = 1_000_000_999
    tracker.start(7, 60_000)
    tracker.tick(0, true)
    time += 31_000
    tracker.tick(31_000, true)
    expect(events).toMatchObject([{ kind: 'play', startedAt: 1_000_000, at: 1_000_031 }])
  })

  test('is not set until the listen plays, when it starts paused', () => {
    tracker.start(7, 60_000)
    tracker.tick(0, false)
    time += 5000
    tracker.tick(0, false)
    time += 5000
    tracker.tick(0, true)
    time += 31_000
    tracker.tick(31_000, true)
    expect(events).toMatchObject([{ kind: 'play', startedAt: 1_000_010 }])
  })

  test('is less the position change heard before the first tick that plays', () => {
    time = 1_000_000_900
    tracker.start(7, 60_000)
    tracker.tick(30_000, false)
    time += 1500
    // The sound moved 1 s between the paused tick and this one.
    tracker.tick(31_000, true)
    time += 30_000
    tracker.tick(61_000, true)
    tracker.ended()
    expect(events).toMatchObject([{ startedAt: 1_000_001 }])
  })

  test('is no earlier than the paused tick, when a seek comes with the first tick that plays', () => {
    time = 1_000_000_000
    tracker.start(7, 300_000)
    tracker.tick(0, false)
    time += 200
    play(120_000, 280_000)
    expect(events).toMatchObject([{ kind: 'play', startedAt: 1_000_000 }])
  })

  test('is not moved by a seek made while paused', () => {
    time = 1_000_000_000
    tracker.start(7, 60_000)
    tracker.tick(0, false)
    time += 4000
    tracker.tick(50_000, false)
    time += 200
    tracker.tick(50_200, true)
    time += 31_000
    tracker.tick(81_200, true)
    tracker.ended()
    expect(events).toMatchObject([{ startedAt: 1_000_004 }])
  })

  test('is never later than the play itself', () => {
    tracker.start(7, 20_000)
    tracker.tick(0, true)
    tracker.ended()
    expect(events).toMatchObject([{ kind: 'play', startedAt: 1_000_000, at: 1_000_000 }])
  })

  test('is its own for each listen of the same track', () => {
    tracker.start(7, 60_000)
    tracker.tick(0, true)
    time += 40_000
    tracker.ended()
    time += 10_000
    tracker.start(7, 60_000)
    tracker.tick(0, true)
    time += 40_000
    tracker.ended()
    expect(events.map((e) => e.startedAt)).toEqual([1_000_000, 1_000_050])
  })

  test('is sent with a skip that happened after it played', () => {
    tracker.start(7, 200_000)
    tracker.tick(0, true)
    time += 10_000
    tracker.tick(10_000, true)
    tracker.leave(20_000)
    expect(events).toMatchObject([{ kind: 'skip', startedAt: 1_000_000 }])
  })

  test('is left out when the listen never played', () => {
    tracker.start(7, 60_000)
    tracker.tick(0, false)
    tracker.leave(0)
    expect(events).toEqual([])
    tracker.start(7, 20_000)
    tracker.tick(0, false)
    tracker.ended()
    expect(events).toHaveLength(1)
    expect(events[0]).not.toHaveProperty('startedAt')
  })
})

test('leave() says whether the listen counts as a play', () => {
  expect(tracker.leave(0)).toBe(false)
  tracker.start(1, 200_000)
  play(0, 20_000)
  expect(tracker.leave(20_000)).toBe(false)
  tracker.start(1, 200_000)
  play(0, 110_000)
  expect(tracker.leave(110_000)).toBe(true)
})

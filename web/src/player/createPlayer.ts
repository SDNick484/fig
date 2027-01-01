// Joins the playlist, the engine, the server, and the listener's history.
//
// A row asked for by hand waits in `pending` while the server prepares it, and what is playing
// carries on. Every answer that arrives late is compared with a token, so only the latest
// request counts: `loadToken` for the row to load now, `nextToken` for the one after it, and
// `profileToken` for the state of a profile.
import { batch, computed, effect, signal, untracked, type ReadonlySignal } from '@preact/signals'
import { loginNeeded, profileId } from '../api/client'
import type { Track } from '../api/types'
import { bumpStats } from '../context/music/refresh'
import { DeviceState } from '../listening/deviceState'
import { Outbox, type Page, type Request, type Store, type Timers } from '../listening/outbox'
import { ListenTracker } from '../listening/tracker'
import { peekNext, previous as previousRow } from '../playlist/order'
import { Undo } from '../playlist/undo'
import { apply, emptyWorking, type Action, type TrackLookup, type Working } from '../playlist/working'
import { statsOf } from '../stats/ratings'
import { showToast } from '../ui/Toast'
import { commands, deviceSettings, nowPlaying } from './commands'
import { createEndless, type Artists } from './endless'
import { KEEP_TRYING_MS, type Engine, type EngineState, type Source } from './engine'
import { prepare, type Prepared, type PrepareOptions } from './prepare'
import { parseSaved, type Saved } from './saved'
import { createSleep, type Sleep } from './sleep'
import { createTrackCache, type TrackCache } from './tracks'
import { createWaiting, inTime } from './wait'

/** After this many songs in a row that cannot be played, something else is wrong. */
const MOST_FAILURES = 10
const SAVE_EVERY_MS = 10_000
const NOTE_PLAYED_EVERY_S = 30
const PLAN_AGAIN_MS = 60_000
/** The server answers at once, also when a song is not ready yet. */
const ANSWER_MS = 15_000
const LOAD_AGAIN_MS = [5000, 15_000, 30_000, 60_000]

/** What the player bar shows. */
export interface Shown {
  trackId: number
  /** `loading` also while the server prepares it. After `failed`, play() is Retry. */
  status: Exclude<EngineState['status'], 'idle'>
  message: string | null
}

export interface Player {
  /** Change it with dispatch() only. */
  readonly working: ReadonlySignal<Working>
  /** Changes the working playlist. Edits of its rows can be undone. */
  dispatch: (action: Action) => void
  undo: () => void
  /** Says that the last edit was made, and offers to undo it until there is another one. */
  offerUndo: (message: string) => void
  /** Other songs in place of the upcoming ones of an endless list. */
  refill: () => void
  readonly refilling: ReadonlySignal<boolean>
  /** No song was left for the endless list when it asked last. */
  readonly ranOut: ReadonlySignal<boolean>
  /** Adds similar songs to the end, once. `done` gets the keys of their rows. */
  addSimilar: (done: (keys: string[]) => void) => void
  /** Makes the list endless with songs similar to its own. */
  keepSimilar: () => void
  /** The songs for one of these two are on their way. */
  readonly findingSimilar: ReadonlySignal<boolean>
  /** What the server said last about similar artists, for this list. */
  readonly similarArtists: ReadonlySignal<Artists | null>
  /** Plays a row because someone chose it. */
  playRow: (key: string) => void
  next: () => void
  previous: () => void
  play: () => void
  pause: () => void
  /** In milliseconds. */
  seek: (ms: number) => void
  /** The sleep timer. It belongs to this page, and nothing of it is saved or sent. */
  readonly sleep: ReadonlySignal<Sleep>
  /** Starts it with a number of minutes, or for the end of the song. Null turns it off. */
  setSleep: (choice: Sleep) => void
  /** Looks at the clock of the sleep timer. For the radio, where the page's own timers stand still. */
  checkSleep: () => void
  /** The time was up while no song played. The radio may be on. */
  onSleepOver: (callback: () => void) => void
  /** The tracks by id, for everything that shows rows. */
  readonly tracks: TrackCache
  readonly shown: ReadonlySignal<Shown | null>
  /** Someone wants sound, so the button to show is Pause. */
  readonly playing: ReadonlySignal<boolean>
  readonly position: ReadonlySignal<{ positionMs: number; lengthMs: number }>
}

export interface PlayerOptions {
  engine: Engine
  /** Called within a tap, before the server is asked, so that iOS lets the element play later. */
  unlock(): void
  request: Request
  storage: Store | null
  page: Page
  timers: Timers
  playable(): string[]
  /** The next track is known. */
  onNext?(trackId: number): void
  /** The time in milliseconds since 1970. */
  now?: () => number
  /** Milliseconds that go on evenly when the clock of the device is changed. */
  steady?: () => number
  random?: () => number
}

/**
 * - `tap`: chosen by hand, so the play order goes on from it
 * - `next` and `auto`: from peekNext, by the button or by itself
 * - `back`: from the history
 * - `resume`: the current row again, at a position
 */
type How = 'tap' | 'next' | 'auto' | 'back' | 'resume'

interface Wish {
  key: string
  trackId: number
  how: How
  startMs: number
  message: string | null
  /** Next was pressed on the song that is heard, and this row takes its place. */
  skips: boolean
}

interface Loaded {
  key: string
  source: Source
}

const EDITS: Action['type'][] = [
  'append', 'insert', 'insertAfterCurrent', 'replace', 'remove', 'move', 'sort', 'clear',
  'startDynamic', 'startSimilar', 'addSimilar', 'refill', 'stopDynamic', 'goBack',
]
const NOTHING_FITS = 'No other song fits this playlist.'
const ACTIVE: EngineState['status'][] = ['loading', 'playing', 'stalled']

export function createPlayer(options: PlayerOptions): Player & { dispose(): void } {
  const { engine, page, timers } = options
  const now = options.now ?? (() => Date.now())
  const random = options.random ?? (() => Math.random())
  const { wait, hurry } = createWaiting(timers)

  const working = signal(emptyWorking())
  const loaded = signal<Loaded | null>(null)
  const pending = signal<Wish | null>(null)
  /** What could not be loaded although nothing is wrong with the song. */
  const trouble = signal<Wish | null>(null)
  /** Someone wants sound. */
  const wanted = signal(false)
  /** Where the current row goes on when it is not in the engine. */
  const resumeMs = signal(0)

  /** The next row. `source` is null until the server has prepared it. */
  let planned: { key: string; trackId: number; source: Source | null } | null = null
  let loadToken = 0
  let nextToken = 0
  let profileToken = 0

  let owner: number | null = null
  let undoSteps = new Undo()
  /** The state of the profile is on its way, and `deferred` is what to do then. */
  let opening = false
  let deferred: (() => void)[] = []
  /** The server may have a state that could not be read. Nothing may overwrite it. */
  let sealed = false
  /** Something has changed that is worth saving. */
  let touched = false
  let savedAt = 0

  /** Tracks the server or the browser could not turn into sound. */
  const unplayable = new Set<number>()
  /** Codecs taken out of `playable` for one track, because its file could not be decoded. */
  const undecodable = new Map<number, string | null>()
  let failures = 0
  let nextFailures = 0
  let lastStatus: EngineState['status'] = 'idle'

  /** There was sound, or it was on its way, when that last changed. */
  let sounding = false
  /** The row the sleep timer stopped after, until another one starts. */
  let sleptAfter: string | null = null
  let sleepOver = () => {}

  // What it is built on

  const tracks = createTrackCache({
    wait,
    async fetch(ids) {
      if (owner === null) return []
      const path = `/api/tracks?ids=${ids.join(',')}`
      const answer = await options.request(path, { method: 'GET', profileId: owner })
      return (answer as { tracks: Track[] }).tracks
    },
  })

  // Before the outbox and the device state, whose own listeners send what is saved here.
  const onHidden = () => {
    if (page.document.visibilityState === 'hidden') saveNow()
    else {
      checkSleep()
      // A hidden page without sound may have been asleep, and its timers with it.
      hurry()
      engine.retryNow()
    }
  }
  const saveNow = () => {
    save()
    deviceState.flush()
  }
  page.document.addEventListener('visibilitychange', onHidden)
  page.window.addEventListener('pagehide', saveNow)
  const onOnline = () => {
    hurry()
    endless.retry()
  }
  page.window.addEventListener('online', onOnline)

  const outbox = new Outbox({
    storage: options.storage,
    page,
    timers,
    async request(path, init) {
      const answer = await options.request(path, init)
      const accepted = (answer as { accepted?: unknown } | null | undefined)?.accepted
      if (Array.isArray(accepted) && accepted.length > 0 && init.profileId === owner) {
        const { events } = init.body as { events: { trackId: number }[] }
        tracks.refresh(new Set(events.map((event) => event.trackId)))
        bumpStats()
      }
      return answer
    },
  })

  /** Profiles whose state could not be asked for the last time. */
  const unread = new Set<number>()
  const deviceState = new DeviceState<Saved>({
    storage: options.storage,
    page,
    timers,
    now,
    validate: parseSaved,
    empty: () => ({ working: emptyWorking(), positionMs: 0 }),
    // The playlist that an endless one replaced can be long. Without it, only Go back is lost.
    smaller({ working: w, positionMs }) {
      return w.dynamic?.before ? { working: { ...w, dynamic: { ...w.dynamic, before: null } }, positionMs } : null
    },
    async request(path, init) {
      if (init.method !== 'GET') return options.request(path, init)
      unread.add(init.profileId)
      const answer = await options.request(path, init)
      unread.delete(init.profileId)
      return answer
    },
  })

  const sleep = createSleep({
    now,
    steady: options.steady ?? (() => performance.now()),
    timers,
    onTimer: () => checkSleep(),
  })

  const tracker = new ListenTracker({
    now,
    random: (bytes) => void crypto.getRandomValues(bytes),
    emit(event) {
      if (owner !== null) outbox.add(event, owner)
    },
  })

  const endless = createEndless({
    request: options.request,
    owner: () => owner,
    working: () => working.peek(),
    sounding() {
      const w = working.peek()
      const ids = [loaded.peek()?.source.trackId, trackOf(w, w.current), pending.peek()?.trackId]
      return ids.filter((id) => id !== undefined)
    },
    lookup: (id) => lookup(id),
    add(picks, refill) {
      if (!refill) return set(change({ type: 'topUp', picks }), false)
      const before = working.peek()
      const next = change({ type: 'refill', picks, keep: pending.peek()?.key })
      if (next === before) return
      undoSteps.push(before)
      set(next, false)
      offerUndo('Refilled the playlist')
    },
    nothing: (name) => showToast(working.peek().dynamic?.similar ? NOTHING_FITS : `No other song matches ${name}`),
    refused(message) {
      showToast(`The playlist could not be refilled. ${message}`, { label: 'Retry', run: refill })
    },
    gone(name) {
      set(change({ type: 'stopDynamic' }))
      showToast(`${name} is gone, so no more songs are added. The ones here stay.`)
    },
    found(how, picks, short) {
      if (picks.length === 0) return showToast(NOTHING_FITS)
      if (how === 'start') {
        const before = working.peek()
        dispatch({ type: 'startSimilar', name: before.loadedFrom?.name ?? '', picks })
        if (working.peek() === before) return
        const run = () => commands.current.goBack?.()
        return showToast('Similar songs follow from now on', { label: 'Go back', run })
      }
      const { next, keys } = added({ type: 'addSimilar', picks })
      edit(next)
      const said = `Added ${keys.length} similar ${keys.length === 1 ? 'song' : 'songs'}`
      offerUndo(short ? `${said}. No other song fits.` : said)
      onAdded(keys)
    },
    notFound(how, message) {
      const run = () => (how === 'add' ? addSimilar(onAdded) : keepSimilar())
      showToast(`No similar songs could be picked. ${message}`, { label: 'Retry', run })
    },
  })
  /** Who asked for similar songs last wants to know which rows they are. */
  let onAdded: (keys: string[]) => void = () => {}

  // Looking things up. Inside an effect, none of this may subscribe it.

  const lookup: TrackLookup = (id) => {
    const track = tracks.all.peek().get(id)
    return track && unplayable.has(id) ? { ...track, missing: true } : track
  }
  /** With the newest statistics, for sorting. */
  const lookupWithStats: TrackLookup = (id) => {
    const track = lookup(id)
    return track && { ...track, stats: untracked(() => statsOf(track)) }
  }
  const trackOf = (w: Working, key: string | null): number | undefined =>
    key === null ? undefined : w.rows.find((row) => row.key === key)?.trackId
  const change = (action: Action, w = working.peek()): Working =>
    apply(w, action, action.type === 'sort' ? lookupWithStats : lookup, random)

  /** Something is heard, or about to be. */
  const audible = () => loaded.peek() !== null && ACTIVE.includes(engine.state.peek().status)

  function positionMs(): number {
    const row = loaded.peek()
    if (!row) return resumeMs.peek()
    const state = engine.state.peek()
    return state.rowKey === row.key ? state.positionMs : 0
  }

  function sayTrouble(id: number, missing: boolean): void {
    const title = tracks.all.peek().get(id)?.title
    const what = missing ? 'is missing from the library' : 'could not be played'
    showToast(`${title ? `“${title}”` : 'A song'} ${what}, so it was skipped.`)
  }

  // Changing the playlist

  /**
   * Everything that follows from a new playlist, or from a new current row. `fill` is false when
   * the rows come from the server just now, so that a short list is not asked about twice.
   */
  function set(next: Working, fill = true): void {
    const before = working.peek()
    if (next !== before) {
      working.value = next
      touched = true
    }
    if (next.rows !== before.rows) wantTracks()
    if (next.dynamic?.playlistId !== before.dynamic?.playlistId) endless.forget()
    const moved = next.rows !== before.rows || next.place !== before.place
    if (fill && next.dynamic && (moved || !before.dynamic)) endless.topUp()

    const wish = pending.peek()
    const goneFrom = (key: string) =>
      trackOf(next, key) === undefined && loaded.peek()?.key !== key
    if (trouble.peek() && goneFrom(trouble.peek()!.key)) trouble.value = null
    if (wish && goneFrom(wish.key)) {
      drop()
      // Between two songs nothing else would carry on.
      if (wish.how === 'auto' && !audible()) return goOn('button')
      wanted.value = audible()
    }
    nextFailures = 0
    plan()
    save()
  }

  function wantTracks(): void {
    const w = working.peek()
    const first = trackOf(w, w.current)
    const ids = w.rows.map((row) => row.trackId)
    tracks.want(first === undefined ? ids : [first, ...ids])
  }

  /** Changes the rows, as one step to undo. */
  function edit(next: Working): void {
    const before = working.peek()
    if (next === before) return
    undoSteps.push(before)
    set(next)
  }

  /** A row starts. In an endless list, that is as far back as undo goes. */
  function begin(next: Working): void {
    const { current } = working.peek()
    set(next)
    if (next.dynamic && next.current !== current) undoSteps = new Undo()
  }

  /**
   * The playlist that the endless one replaced. As with Replace and Undo, a song that is heard
   * plays to its end, and the list then goes on after the row where it was. Without sound, that
   * row is the one to play.
   */
  function goBackToEarlier(): void {
    const before = working.peek()
    let next = change({ type: 'goBack' })
    if (next === before) return
    if (!audible() && pending.peek()?.how !== 'auto') unload()
    const row = loaded.peek()
    if (row && row.key !== next.current) next = change({ type: 'setCurrent', key: null }, next)
    edit(next)
  }

  /**
   * Undo. It may bring back another playlist, or another list of similar songs, and nothing in the
   * state tells two of those apart. So what is on its way for the one here is dropped.
   */
  function restored(snapshot: Working): Working {
    const w = working.peek()
    const here = new Set(w.rows.map((row) => row.key))
    const both = w.dynamic?.similar && snapshot.dynamic?.similar
    if (both || !snapshot.rows.some((row) => here.has(row.key))) endless.drop()
    return change({ type: 'restore', snapshot })
  }

  function dispatch(action: Action): void {
    if (action.type === 'goBack') return goBackToEarlier()
    if (action.type === 'startSimilar') {
      const next = change(action)
      // set() cannot tell one list of similar songs from another.
      if (next !== working.peek()) endless.forget()
      return edit(next)
    }
    if (action.type === 'replace' || action.type === 'clear') endless.forget()
    // Without sound, the old song would only stand in the way of the new list.
    if ((action.type === 'replace' || action.type === 'clear') && !audible() && !pending.peek()) {
      const at = positionMs()
      unload()
      resumeMs.value = at
    }
    if (action.type === 'restore') set(restored(action.snapshot))
    else if (EDITS.includes(action.type)) edit(change(action))
    else set(change(action))
  }

  /** Adds rows, and gives their keys. */
  function added(action: Action): { next: Working; keys: string[] } {
    const known = new Set(working.peek().rows.map((row) => row.key))
    const next = change(action)
    return { next, keys: next.rows.map((row) => row.key).filter((key) => !known.has(key)) }
  }

  // Loading a row

  function drop(): void {
    loadToken++
    pending.value = null
  }

  function start(key: string, how: How, startMs = 0, skips = how === 'next'): void {
    sleptAfter = null
    const row = loaded.peek() // It plays on when it has left the playlist.
    const trackId = trackOf(working.peek(), key) ?? (row?.key === key ? row.source.trackId : undefined)
    if (trackId === undefined) return
    trouble.value = null
    pending.value = { key, trackId, how, startMs, message: null, skips }
    void load(++loadToken, trackId)
  }

  function ask(
    trackId: number,
    next: boolean,
    stillWanted: () => boolean,
    more?: Pick<PrepareOptions, 'onTrouble' | 'patient' | 'late'>,
  ) {
    const without = undecodable.get(trackId)
    // Null is a codec nobody could name, so nothing is left but a transcode.
    const playable = without === null ? [] : options.playable().filter((codec) => codec !== without)
    const body = { playable, quality: deviceSettings.peek().quality, next }
    return prepare(trackId, body, {
      request: (path, init) => inTime(timers, options.request(path, init), ANSWER_MS),
      profileId: owner!,
      wait,
      wanted: stillWanted,
      ...more,
    })
  }

  async function load(token: number, trackId: number): Promise<void> {
    const current = () => token === loadToken
    const since = now()
    const answer = await ask(trackId, false, current, {
      onTrouble(message) {
        if (current()) pending.value = { ...pending.peek()!, message }
      },
      patient: () => wanted.peek() && !audible(),
      late: () => now() - since >= KEEP_TRYING_MS,
    })
    if (!current()) return
    batch(() => {
      checkSleep()
      if (current()) finishLoad(pending.peek()!, answer)
    })
  }

  function finishLoad(wish: Wish, answer: Prepared): void {
    switch (answer.kind) {
      case 'ready':
        tracks.markFound(wish.trackId)
        commit(wish, answer.source)
        break
      case 'missing':
        tracks.markMissing(wish.trackId)
        failed(wish)
        break
      case 'failed':
        unplayable.add(wish.trackId)
        failed(wish)
        break
      case 'login':
        // The banner says it already.
        giveUp({ ...wish, message: 'Sign in again, then press Retry.' }, false)
        break
      case 'unavailable':
        // It may be in memory already.
        if (planned?.source?.trackId === wish.trackId) commit(wish, planned.source)
        else giveUp({ ...wish, message: answer.message.replace(/\.?$/, '.') }, true)
        break
      case 'unwanted':
    }
  }

  /** The song stays where it is, to be tried again. */
  function giveUp(wish: Wish, say: boolean): void {
    drop()
    if (audible()) {
      if (say) showToast(wish.message!, { label: 'Retry', run: () => again(wish) })
    } else if (wish.how !== 'resume' || wanted.peek()) {
      trouble.value = wish
      wanted.value = false
    }
  }

  function again(wish: Wish): void {
    failures = 0
    wanted.value = true
    options.unlock()
    start(wish.key, wish.how, wish.startMs, wish.skips)
  }

  /** The row becomes the current one, and the engine gets it. */
  function commit(wish: Wish, source: Omit<Source, 'rowKey'>): void {
    const { key, trackId, how, startMs } = wish
    // The same listen goes on when only the file is another one.
    const row = loaded.peek()
    const same = how === 'resume' && row?.key === key
    const heard = !same && tracker.leave(positionMs())
    // A song that stopped because of an error is no skip, and neither is one that counts as played.
    const skipped = wish.skips && !heard && engine.state.peek().status !== 'failed' ? row?.source.trackId : undefined
    drop()
    const next = withSkip(how === 'resume' ? working.peek() : made(wish), skipped)
    const own: Source = { ...source, trackId, rowKey: key }
    loaded.value = { key, source: own }
    resumeMs.value = 0
    if (!same) forgetNext()
    engine.load(own, { autoplay: wanted.peek(), startMs })
    lastStatus = engine.state.peek().status
    if (!same) tracker.start(trackId, tracks.all.peek().get(trackId)?.lengthMs ?? 0)
    begin(next)
  }

  const withSkip = (w: Working, trackId: number | undefined): Working =>
    trackId === undefined ? w : change({ type: 'skip', trackId }, w)

  /** The playlist once the row plays. */
  function made({ key, how }: Pick<Wish, 'key' | 'how'>): Working {
    let w = working.peek()
    if (how === 'back') return change({ type: 'setCurrent', key, back: true }, w)
    if (how === 'tap') {
      if (w.queue.includes(key)) w = change({ type: 'toggleQueue', keys: [key] }, w)
    } else {
      w = withoutSkipped(w, key)
    }
    // A row tapped while this one was about to start must still be there when its turn comes.
    return change({ type: 'setCurrent', key, keep: pending.peek()?.key }, w)
  }

  /** Says which rows are passed over on the way to `key`, and takes them out of the queue. */
  function withoutSkipped(w: Working, key: string | null): Working {
    const bad = (row: string) => lookup(trackOf(w, row)!)?.missing === true
    const inQueue = key === null ? -1 : w.queue.indexOf(key)
    const queued = (inQueue < 0 ? w.queue : w.queue.slice(0, inQueue)).filter(bad)
    let rows = queued
    if (inQueue < 0) {
      const from = w.place === null ? 0 : w.order.indexOf(w.place) + 1
      const to = key === null ? w.order.length : w.order.indexOf(key)
      // Coming round again, everything has been said.
      if (w.repeat !== 'album') rows = [...queued, ...w.order.slice(from, Math.max(from, to)).filter(bad)]
    }
    const [first] = rows
    if (rows.length > 1) showToast(`${rows.length} songs that are missing or cannot be played were skipped.`)
    else if (first !== undefined) {
      const id = trackOf(w, first)!
      sayTrouble(id, !unplayable.has(id))
    }
    return queued.length ? change({ type: 'toggleQueue', keys: queued }, w) : w
  }

  /** Leaves a row that was never heard behind: the order goes on after it, and no history has it. */
  function passed({ key, how }: Pick<Wish, 'key' | 'how'>): Working {
    const w = working.peek()
    if (how === 'resume') return w
    const at = w.history.lastIndexOf(key)
    if (how === 'back') return at < 0 ? w : { ...w, history: w.history.slice(0, at) }
    let next = w
    if (how === 'tap' && w.queue.includes(key)) next = change({ type: 'toggleQueue', keys: [key] }, next)
    next = change({ type: 'setCurrent', key }, next)
    // An endless list may have dropped its oldest rows.
    const left = new Set(next.rows.map((row) => row.key))
    return { ...next, current: w.current, history: w.history.filter((row) => left.has(row)) }
  }

  /** The row cannot be played. On to the next one, unless that has happened too often. */
  function failed(wish: Wish): void {
    drop()
    // Opening the page is no reason to complain, or to move on.
    if (wish.how === 'resume' && !wanted.peek()) return
    sayTrouble(wish.trackId, !unplayable.has(wish.trackId))
    const marked = working.peek().stopAfter === wish.key
    // The song that was heard has broken off, and it was to be the last one.
    const sleeps = wish.how === 'resume' && sleep.state.peek() === 'song'
    set(marked ? change({ type: 'setStopAfter', key: null }, passed(wish)) : passed(wish))
    if (++failures >= MOST_FAILURES) {
      if (audible()) showToast(`${MOST_FAILURES} songs in a row could not be played.`)
      else stopForFailures()
    } else if (sleeps) {
      fallAsleep()
    } else if (marked) {
      if (!audible()) finish()
    } else if (wish.how === 'back') {
      if (!goBack()) wanted.value = audible()
    } else {
      goOn('button', wish.skips)
    }
  }

  function goOn(reason: 'ended' | 'button', skips = false): void {
    const key = peekNext(working.peek(), lookup, reason)
    if (key !== null) start(key, 'auto', 0, skips)
    else if (!audible()) {
      set(withoutSkipped(working.peek(), null))
      finish()
    } else wanted.value = true
  }

  /** False when nothing before this can be played. */
  function goBack(): boolean {
    for (;;) {
      const target = previousRow(working.peek(), 0)
      if (!target || target.restart) return false
      if (!lookup(trackOf(working.peek(), target.row)!)?.missing) {
        start(target.row, 'back')
        return true
      }
      set(passed({ key: target.row, how: 'back' }))
    }
  }

  function stopForFailures(): void {
    finish()
    showToast(`Playback stopped, because ${MOST_FAILURES} songs in a row could not be played.`)
  }

  /** Nothing is left to play. The place in the order stays, for the play button. */
  function finish(): void {
    unload()
    set(change({ type: 'setCurrent', key: null }))
  }

  // The sleep timer

  /**
   * The time may be up, with nobody to say so: a locked tablet stops the timers of a page. So this
   * is called wherever another song could start, and with what was heard until now.
   */
  function checkSleep(): void {
    const counted = typeof sleep.state.peek() === 'number'
    if (!sleep.check(sounding)) {
      if (counted && sleep.state.peek() === null) sleepOver()
      return
    }
    // Between two songs the last one has ended already.
    if (pending.peek()?.how === 'auto' && !audible()) batch(fallAsleep)
    else plan()
  }

  function fallAsleep(): void {
    const { current } = working.peek()
    sleep.set(null)
    finish()
    sleptAfter = current
  }

  /** What Play starts when no row is the current one. */
  function firstRow(): string | null {
    const w = working.peek()
    if (trackOf(w, sleptAfter) !== undefined) {
      // What would have come if the timer had not stopped the music, also with a repeat mode.
      const key = peekNext({ ...w, current: sleptAfter }, lookup, 'ended')
      if (key !== null) return key
    }
    return peekNext(w, lookup, 'button')
  }

  function setSleep(choice: Sleep): void {
    batch(() => {
      sleep.set(choice)
      plan()
    })
  }

  /** Takes the song out of the player. */
  function unload(): void {
    tracker.leave(positionMs())
    drop()
    trouble.value = null
    wanted.value = false
    loaded.value = null
    resumeMs.value = 0
    forgetNext()
    engine.setNext(null)
    engine.pause()
  }

  // The next row

  function forgetNext(): void {
    nextToken++
    planned = null
  }

  /** Works out the next row, and has it prepared if it is another one than before. */
  function plan(): void {
    const w = working.peek()
    const follows = loaded.peek() && nextFailures < MOST_FAILURES && sleep.state.peek() !== 'song'
    const key = follows ? peekNext(w, lookup, 'ended') : null
    if (key === (planned?.key ?? null)) return
    const held = planned?.source
    forgetNext()
    // Nobody may ever press play, so nothing is prepared before.
    if (key === null || !wanted.peek()) return engine.setNext(null)
    const trackId = trackOf(w, key)!
    if (held?.trackId === trackId) {
      // Another row with the same song, which may be in memory already.
      planned = { key, trackId, source: { ...held, rowKey: key } }
      return engine.setNext(planned.source)
    }
    // The old one must not play if the current song ends now.
    engine.setNext(null)
    planned = { key, trackId, source: null }
    void prepareNext(nextToken, planned)
  }

  async function prepareNext(token: number, next: NonNullable<typeof planned>): Promise<void> {
    const current = () => token === nextToken
    const answer = await ask(next.trackId, true, current)
    if (!current()) return
    if (answer.kind === 'ready') {
      nextFailures = 0
      next.source = { ...answer.source, rowKey: next.key }
      engine.setNext(next.source)
      options.onNext?.(next.trackId)
      return
    }
    if (answer.kind === 'unavailable' || answer.kind === 'login') {
      await wait(PLAN_AGAIN_MS)
      if (!current()) return
    } else {
      nextFailures++
      if (answer.kind === 'failed') unplayable.add(next.trackId)
    }
    forgetNext()
    // This makes a new plan by itself, through the effect on the tracks.
    if (answer.kind === 'missing') tracks.markMissing(next.trackId)
    plan()
  }

  // What the engine says

  engine.onEnding(checkSleep)

  engine.onAdvance((key) =>
    batch(() => {
      const source = planned?.source
      if (source?.rowKey !== key) return
      tracker.ended()
      if (pending.peek()?.key === key) drop()
      loaded.value = { key, source }
      forgetNext()
      const next = made({ key, how: 'auto' })
      tracker.start(source.trackId, tracks.all.peek().get(source.trackId)?.lengthMs ?? 0)
      begin(next)
    }),
  )

  engine.onEnd(() =>
    batch(() => {
      if (!loaded.peek()) return
      tracker.ended()
      loaded.value = null
      forgetNext()
      const w = working.peek()
      const stopHere = w.stopAfter !== null && w.stopAfter === w.current
      if (stopHere) set(change({ type: 'useStopAfter' }))
      // A song chosen by hand is on its way.
      if (pending.peek()) return
      if (sleep.state.peek() === 'song') fallAsleep()
      else if (stopHere) finish()
      else if (nextFailures >= MOST_FAILURES) stopForFailures()
      else goOn('ended')
    }),
  )

  engine.onUndecodable((source) =>
    batch(() => {
      const row = loaded.peek()
      if (row?.key !== source.rowKey || pending.peek()) return
      const { trackId } = source
      const wish: Wish = { key: row.key, trackId, how: 'resume', startMs: positionMs(), message: null, skips: false }
      if (undecodable.has(trackId)) {
        unplayable.add(trackId)
        failed(wish)
        return
      }
      undecodable.set(trackId, tracks.all.peek().get(trackId)?.codec || null)
      start(row.key, 'resume', wish.startMs)
    }),
  )

  function onEngine(state: EngineState): void {
    const row = loaded.peek()
    const playing = state.status === 'playing'
    if (!row) {
      // A headset or the system can start an element that is only paused.
      if (playing) engine.pause()
      return
    }
    if (state.rowKey !== row.key) return
    tracker.tick(state.positionMs, playing, state.durationMs || undefined)

    // The browser pauses, refuses to play, and resumes by itself. That is the listener's wish
    // too, but not while another row is on its way.
    if (state.status !== lastStatus && !pending.peek()) {
      if (state.status === 'paused') wanted.value = false
      if (playing && !wanted.peek()) {
        wanted.value = true
        plan()
      }
    }
    lastStatus = state.status

    if (!playing) return
    if (!pending.peek()) failures = 0
    touched = true
    if (now() - savedAt >= SAVE_EVERY_MS) save()
    const seconds = Math.floor(now() / 1000)
    const settings = deviceSettings.peek()
    if (seconds - (settings.lastPlayedAt ?? 0) >= NOTE_PLAYED_EVERY_S) {
      deviceSettings.value = { ...settings, lastPlayedAt: seconds }
    }
  }

  // The state of a profile

  function save(): void {
    if (owner === null || opening || sealed || !touched) return
    savedAt = now()
    const w = working.peek()
    const isCurrent = !loaded.peek() || loaded.peek()!.key === w.current
    deviceState.save(owner, { working: w, positionMs: isCurrent ? positionMs() : 0 })
  }

  function switchTo(id: number | null): void {
    if (id === owner) return
    const token = ++profileToken
    // The listen and the state belong to the old profile, so they go first.
    tracker.leave(positionMs())
    save()
    unload()

    sleep.set(null)
    sleptAfter = null
    owner = id
    undoSteps = new Undo()
    endless.forget()
    unplayable.clear()
    failures = 0
    deferred = []
    sealed = false
    touched = false
    tracks.forget()
    working.value = emptyWorking()
    opening = id !== null
    if (id !== null) void open(id, token)
  }

  async function open(id: number, token: number): Promise<void> {
    const saved = await deviceState.load(id)
    if (token !== profileToken) return
    batch(() => {
      opening = false
      sealed = unread.has(id)
      if (sealed) void openLater(id, token)
      else adopt(saved)
      for (const run of deferred.splice(0)) run()
    })
  }

  /** The server could not be asked. Until it can, its copy is safe from what happens here. */
  async function openLater(id: number, token: number): Promise<void> {
    for (let tries = 0; unread.has(id); tries++) {
      await wait(LOAD_AGAIN_MS[Math.min(tries, LOAD_AGAIN_MS.length - 1)]!)
      if (token !== profileToken) return
      const saved = await deviceState.load(id)
      if (token !== profileToken) return
      if (unread.has(id)) continue
      sealed = false
      if (!touched) batch(() => adopt(saved))
      else if (saved.working.rows.length > 0) {
        showToast('The playlist you had here before could be loaded only now.', {
          label: 'Bring it back',
          run: () => {
            if (token === profileToken) edit(restored(saved.working))
          },
        })
      }
      save()
    }
  }

  function adopt(saved: Saved): void {
    working.value = saved.working
    resumeMs.value = saved.positionMs
    wantTracks()
    // In the engine before anyone presses play, so that iOS sees the tap and the sound together.
    if (saved.working.current !== null) start(saved.working.current, 'resume', saved.positionMs)
    // An answer may have been on its way when the page closed.
    endless.topUp()
  }

  /** What someone does before the playlist is there is done as soon as it is. */
  function act<T extends unknown[]>(run: (...args: T) => void): (...args: T) => void {
    return (...args) => {
      if (owner === null) return
      if (opening) deferred.push(() => run(...args))
      else batch(() => run(...args))
    }
  }

  // What people do

  const playRow = act((key: string) => {
    const w = working.peek()
    const trackId = trackOf(w, key)
    if (trackId === undefined) return
    const wish = pending.peek()
    failures = 0
    options.unlock()
    if (wish?.key === key && wish.how === 'tap') {
      wanted.value = true
      return
    }
    if (loaded.peek()?.key === key && engine.state.peek().status !== 'failed') {
      drop()
      restart()
      set(made({ key, how: 'tap' }))
      return
    }
    unplayable.delete(trackId)
    wanted.value = true
    start(key, 'tap')
  })

  /** The row that is current, from its beginning. */
  function restart(): void {
    const row = loaded.peek()
    wanted.value = true
    if (row && engine.state.peek().status !== 'failed') {
      engine.seek(0)
      engine.play()
      plan()
      return
    }
    const key = row?.key ?? working.peek().current
    if (key !== null) start(key, 'resume')
  }

  /**
   * Gives up the row that is on its way or could not be had. True if that is all Next or
   * Previous has to do, because the other one was pressed before and a song is still loaded.
   */
  function takeBack(opposite: boolean): boolean {
    const wish = pending.peek() ?? trouble.peek()
    // Next before the song was heard. If it has trouble, that may be the reason.
    const skipped = wish?.how !== 'back' && pending.peek()?.message === null ? wish?.trackId : undefined
    drop()
    trouble.value = null
    if (!wish || wish.how === 'resume') return false
    if (opposite && loaded.peek()) {
      wanted.value = audible()
      return true
    }
    if (!opposite) set(withSkip(passed(wish), skipped))
    return false
  }

  const next = act(() => {
    const how = (pending.peek() ?? trouble.peek())?.how
    if (takeBack(how === 'back')) return
    failures = 0
    options.unlock()
    const key = peekNext(working.peek(), lookup, 'button')
    if (key === null) {
      wanted.value = audible()
      return
    }
    wanted.value = true
    start(key, 'next')
  })

  const previous = act(() => {
    const how = (pending.peek() ?? trouble.peek())?.how
    if (takeBack(how !== 'back')) return
    failures = 0
    options.unlock()
    const { current } = working.peek()
    const back = how === 'back' || !previousRow(working.peek(), positionMs())?.restart
    wanted.value = true
    if (back && goBack()) return
    if (current !== null) restart()
    else wanted.value = audible()
  })

  const play = act(() => {
    wanted.value = true
    failures = 0
    const row = loaded.peek()
    const wish = trouble.peek()
    if (row && !wish && !pending.peek() && engine.state.peek().status !== 'failed') {
      engine.play()
      return plan()
    }
    options.unlock()
    if (pending.peek()) return
    if (wish) return start(wish.key, wish.how, wish.startMs, wish.skips)
    // A new request, because the file behind the old address may be gone.
    if (row) return start(row.key, 'resume', positionMs())
    const w = working.peek()
    if (w.current !== null) return start(w.current, 'resume', resumeMs.peek())
    const key = firstRow()
    if (key !== null) return start(key, 'next')
    // The end was reached: from the top.
    const first = w.order.find((one) => !lookup(trackOf(w, one)!)?.missing)
    if (first !== undefined) start(first, 'tap')
    else wanted.value = false
  })

  const pause = act(() => {
    wanted.value = false
    engine.pause()
    save()
  })

  const seek = act((ms: number) => {
    if (!Number.isFinite(ms)) return
    touched = true
    const wish = pending.peek() ?? trouble.peek()
    // The row on its way is the one in the bar.
    if (pending.peek()) pending.value = { ...pending.peek()!, startMs: ms }
    else if (trouble.peek()) trouble.value = { ...trouble.peek()!, startMs: ms }
    if (!wish || wish.how === 'resume') {
      if (loaded.peek()) engine.seek(ms)
      else resumeMs.value = Math.max(0, ms)
    }
    save()
  })

  const undo = act(() => {
    const snapshot = undoSteps.undo()
    if (snapshot) set(restored(snapshot))
  })

  function offerUndo(message: string): void {
    const step = undoSteps.last
    showToast(message, {
      label: 'Undo',
      run() {
        // It takes back the last edit, which by now may be another one.
        if (step !== null && undoSteps.last === step) undo()
        else showToast('The playlist has changed since, so nothing was undone.')
      },
    })
  }

  const refill = act(() => endless.refill())

  const addSimilar = act((done: (keys: string[]) => void) => {
    onAdded = done
    endless.once('add')
  })
  const keepSimilar = act(() => endless.once('start'))

  const playEndlessly = act((playlistId: number, name: string, trackIds: number[]) => {
    const next = change({ type: 'startDynamic', playlistId, name, trackIds })
    if (next === working.peek()) return
    // It may be the same smart playlist again.
    endless.forget()
    undoSteps.push(working.peek())
    set(next, false)
    playRow(next.rows[0]!.key)
  })

  // What others see

  const engineStatus = computed(() => engine.state.value.status)
  const playing = computed(
    () => wanted.value && (pending.value !== null || (loaded.value !== null && ACTIVE.includes(engineStatus.value))),
  )
  const currentTrack = computed(() => trackOf(working.value, working.value.current) ?? null)

  const shown = computed<Shown | null>(() => {
    const wish = pending.value
    if (wish && (wish.how !== 'resume' || wanted.value)) {
      return { trackId: wish.trackId, status: 'loading', message: wish.message }
    }
    const bad = trouble.value
    if (bad) return { trackId: bad.trackId, status: 'failed', message: bad.message }
    const row = loaded.value
    if (row) {
      const status = engineStatus.value === 'idle' ? 'loading' : engineStatus.value
      const message = status === 'failed' ? 'The song stopped, because it could not be loaded.' : null
      return { trackId: row.source.trackId, status, message }
    }
    const id = currentTrack.value
    return id === null ? null : { trackId: id, status: 'paused', message: null }
  })

  const position = computed(() => {
    const wish = pending.value ?? trouble.value
    const row = loaded.value
    const state = engine.state.value
    const lengthMs = tracks.get(shown.value?.trackId ?? 0)?.lengthMs ?? 0
    if (wish && wish.trackId === shown.value?.trackId) return { positionMs: wish.startMs, lengthMs }
    if (!row) return { positionMs: shown.value ? resumeMs.value : 0, lengthMs }
    if (state.rowKey !== row.key) return { positionMs: 0, lengthMs }
    return { positionMs: state.positionMs, lengthMs: state.durationMs || lengthMs }
  })

  const heard = computed(() => {
    const row = loaded.value
    const trackId = row ? row.source.trackId : currentTrack.value
    if (trackId === null) return null
    const state = engine.state.value
    if (!row) return { trackId, positionMs: resumeMs.value, playing: false }
    const mine = state.rowKey === row.key
    return { trackId, positionMs: mine ? state.positionMs : 0, playing: ACTIVE.includes(state.status) }
  })

  // Reads the signals named in `read`, and none that `run` happens to touch.
  const follow = <T>(read: () => T, run: (value: T) => void) =>
    effect(() => {
      const value = read()
      untracked(() => run(value))
    })
  // `playing` is false for a moment at the end of every song, and this is not.
  const sound = computed(
    () => wanted.value && (pending.value !== null || engineStatus.value !== 'failed'),
  )
  const quality = computed(() => deviceSettings.value.quality)
  const stops = [
    follow(() => heard.value, (value) => (nowPlaying.value = value)),
    follow(() => engine.state.value, onEngine),
    follow(() => sound.value, (now) => {
      checkSleep()
      sounding = now
    }),
    follow(() => tracks.all.value, plan),
    follow(() => quality.value, () => {
      // Prepared with the old setting.
      forgetNext()
      plan()
    }),
    follow(() => loginNeeded.value, (needed) => {
      if (needed) return
      hurry()
      endless.retry()
    }),
    follow(() => profileId.value, (id) => batch(() => switchTo(id))),
  ]

  const player: Player = {
    working,
    dispatch: act(dispatch),
    undo,
    offerUndo,
    refill,
    refilling: endless.refilling,
    ranOut: endless.ranOut,
    addSimilar,
    keepSimilar,
    findingSimilar: endless.finding,
    similarArtists: endless.artists,
    playRow,
    next,
    previous,
    play,
    pause,
    seek,
    sleep: sleep.state,
    setSleep,
    checkSleep,
    onSleepOver: (callback) => (sleepOver = callback),
    tracks,
    shown,
    playing,
    position,
  }

  commands.current = {
    append: act((ids: number[]) => dispatch({ type: 'append', trackIds: ids })),
    playNext: act((ids: number[]) => {
      const { next, keys } = added({ type: 'insertAfterCurrent', trackIds: ids })
      edit(change({ type: 'queueNext', keys }, next))
    }),
    queue: act((ids: number[]) => {
      const { next, keys } = added({ type: 'append', trackIds: ids })
      edit(change({ type: 'toggleQueue', keys }, next))
    }),
    playNow: act((ids: number[]) => {
      const { next, keys } = added({ type: 'insertAfterCurrent', trackIds: ids })
      edit(next)
      if (keys[0] !== undefined) playRow(keys[0])
    }),
    replace: act((ids: number[], from?) => {
      dispatch({ type: 'replace', trackIds: ids, loadedFrom: from ?? null })
    }),
    seek,
    togglePlay: () => (playing.peek() ? pause() : play()),
    undo,
    unlock: () => options.unlock(),
    playEndlessly,
    goBack: act(() => dispatch({ type: 'goBack' })),
  }

  return {
    ...player,
    dispose() {
      profileToken++
      drop()
      forgetNext()
      sleep.set(null)
      endless.forget()
      tracks.forget()
      for (const stop of stops) stop()
      outbox.dispose()
      deviceState.dispose()
      page.document.removeEventListener('visibilitychange', onHidden)
      page.window.removeEventListener('pagehide', saveNow)
      page.window.removeEventListener('online', onOnline)
    },
  }
}

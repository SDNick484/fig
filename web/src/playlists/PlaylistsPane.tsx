import { signal } from '@preact/signals'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError, profileId } from '../api/client'
import type { PaneTab } from '../paneTab'
import { commands } from '../player/commands'
import { KEEP_UPCOMING } from '../playlist/dynamic'
import { Menu, type MenuItem } from '../ui/Menu'
import { showToast } from '../ui/Toast'
import { closeEditor, editor, openEditor, SmartEditor } from './SmartEditor'
import './playlists.css'

interface Summary {
  id: number
  name: string
  kind: 'static' | 'smart'
  revision: number
  trackCount: number
}

const list = signal<{
  profile: number | null
  playlists: Summary[] | null
  error: string | null
  loading: boolean
}>({ profile: null, playlists: null, error: null, loading: false })
let reloads = 0
/** Settles when every move asked for has been answered. It never rejects. */
let moves: Promise<void> = Promise.resolve()
let moving = 0
/** Moves asked for before one failed were made on a list that was wrong. */
let failures = 0

/** Asks for the list again, for instance after Save and Save as. It never rejects. */
export async function reloadPlaylists(): Promise<void> {
  const mine = ++reloads
  const profile = profileId.peek()
  const before = list.peek().profile === profile ? list.peek().playlists : null
  list.value = { profile, playlists: before, error: null, loading: false }
  const slow = setTimeout(() => {
    if (mine === reloads) list.value = { ...list.peek(), loading: true }
  }, 200)
  try {
    // Asked for during a move, the list would undo what already shows.
    if (moving > 0) await moves
    if (mine !== reloads) return
    const { playlists } = await api<{ playlists: Summary[] }>('/api/playlists')
    if (mine === reloads) list.value = { profile, playlists, error: null, loading: false }
  } catch (error) {
    const { message } = error as ApiError
    if (mine === reloads) list.value = { profile, playlists: before, error: message, loading: false }
  } finally {
    clearTimeout(slow)
  }
}

/** Shows a change at once, ahead of the list that the server sends next. */
function changeList(to: (playlists: Summary[]) => Summary[]): void {
  const { playlists } = list.peek()
  if (playlists) list.value = { ...list.peek(), playlists: to(playlists) }
}

/** Where the playlist lands if it moves by one among its own kind, or -1. */
function neighbor(playlists: Summary[], item: Summary, by: 1 | -1): number {
  let at = playlists.findIndex((p) => p.id === item.id) + by
  while (at >= 0 && at < playlists.length && playlists[at]!.kind !== item.kind) at += by
  return at >= 0 && at < playlists.length ? at : -1
}

/** Moves a playlist at once, and tells the server, one move after another. */
function move(item: Summary, by: 1 | -1): void {
  const { profile, playlists } = list.peek()
  if (profile === null || !playlists) return
  const to = neighbor(playlists, item, by)
  if (to < 0) return
  const next = playlists.filter((p) => p.id !== item.id)
  next.splice(to, 0, item)
  // A list already on its way is from before this move.
  reloads++
  list.value = { profile, playlists: next, error: null, loading: false }
  const since = failures
  moving++
  const send = async () => {
    try {
      if (since !== failures) return
      await api(`/api/playlists/${item.id}`, { method: 'PATCH', body: { position: to }, profile })
    } catch (error) {
      failures++
      if (list.peek().profile === profile) list.value = { ...list.peek(), playlists }
      showToast(`${item.name} could not be moved. ${(error as ApiError).message}`)
    } finally {
      // The last one asks what the server holds now.
      if (--moving === 0 && profileId.peek() === profile) void reloadPlaylists()
    }
  }
  moves = moves.then(send)
}

type Use = 'open' | 'append' | 'playNext' | 'queue' | 'endless'
const DONE = { open: 'Opened', append: 'Appended', playNext: 'Playing next:', queue: 'Queued' }
const FAILED = {
  open: 'opened', append: 'appended', playNext: 'added', queue: 'queued', endless: 'played endlessly',
}
/** The song to start with, and those an endless list keeps after it. */
const FIRST_PICKS = { count: 1 + KEEP_UPCOMING, upcoming: [], recent: [] }
let opened = 0

interface Given {
  trackIds: number[]
  /** Of a saved playlist. */
  name: string
  revision: number
}

/** Gives a playlist's tracks to the player. Of several opened, the last one wins. */
async function give(item: Summary, how: Use): Promise<void> {
  const opens = how === 'open' || how === 'endless'
  const mine = opens ? ++opened : opened
  const profile = profileId.peek()
  const stale = () => profile !== profileId.peek() || (opens && mine !== opened)
  // Before the server is asked, while this is still a tap.
  if (how === 'endless') commands.current.unlock?.()
  try {
    const smart = item.kind === 'smart'
    const got = await (how === 'endless'
      ? api<Given>(`/api/smart/${item.id}/next`, { method: 'POST', body: FIRST_PICKS })
      : api<Given>(smart ? `/api/smart/${item.id}/tracks` : `/api/playlists/${item.id}`))
    if (stale()) return
    const ids = got.trackIds
    if (ids.length === 0 && (smart || how !== 'open')) {
      showToast(smart ? `No tracks match ${item.name}` : `${item.name} is empty`)
      return
    }
    if (how === 'endless') {
      commands.current.playEndlessly?.(item.id, item.name, ids)
      showToast(`Playing ${item.name} endlessly`, {
        label: 'Go back',
        run: () => commands.current.goBack?.(),
      })
      return
    }
    if (how === 'append') commands.current.append(ids)
    else if (how === 'playNext') commands.current.playNext(ids)
    else if (how === 'queue') commands.current.queue(ids)
    else if (smart) commands.current.replace(ids)
    else {
      const from = { playlistId: item.id, name: got.name, revision: got.revision }
      commands.current.replace(ids, from)
    }
    const undo = how === 'open' && typeof commands.current.undo === 'function'
    showToast(
      `${DONE[how]} ${item.name}`,
      undo ? { label: 'Undo', run: () => commands.current.undo?.() } : undefined,
    )
  } catch (error) {
    if (stale()) return
    showToast(`${item.name} could not be ${FAILED[how]}. ${(error as ApiError).message}`, {
      label: 'Retry',
      run: () => void give(item, how),
    })
  }
}

interface RowProps {
  item: Summary
  /** The index among all playlists, and whether there is room to move. */
  at: number
  up: boolean
  down: boolean
  onDeleted: () => void
}

function Row({ item, at, up, down, onDeleted }: RowProps) {
  const [mode, setMode] = useState<'idle' | 'rename' | 'delete'>('idle')
  const [name, setName] = useState(item.name)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const row = useRef<HTMLLIElement>(null)
  const first = useRef<HTMLInputElement & HTMLButtonElement>(null)
  const was = useRef(mode)
  const moved = useRef(false)

  // Moving the row in the page may take the focus from its menu button.
  useLayoutEffect(() => {
    if (moved.current) row.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus()
    moved.current = false
  }, [at])

  const shift = (by: 1 | -1) => {
    moved.current = true
    move(item, by)
  }

  // Focus goes into the question, and back to the menu button after it.
  useLayoutEffect(() => {
    if (mode !== 'idle') first.current?.focus()
    else if (was.current !== 'idle') {
      row.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus()
    }
    was.current = mode
  }, [mode])

  const ask = (next: 'rename' | 'delete') => {
    setName(item.name)
    setError(null)
    setMode(next)
  }

  const send = async (init: { method: string; body?: unknown }, done: () => void) => {
    setBusy(true)
    setError(null)
    try {
      await api(`/api/playlists/${item.id}`, init)
      done()
      void reloadPlaylists()
    } catch (caught) {
      setError((caught as ApiError).message)
    } finally {
      setBusy(false)
    }
  }

  const rename = (event: Event) => {
    event.preventDefault()
    const to = name.trim()
    if (to === '') return
    void send({ method: 'PATCH', body: { name: to } }, () => {
      changeList((all) => all.map((p) => (p.id === item.id ? { ...p, name: to } : p)))
      setMode('idle')
    })
  }

  const remove = () =>
    void send({ method: 'DELETE' }, () => {
      onDeleted()
      changeList((all) => all.filter((p) => p.id !== item.id))
      showToast(`Deleted ${item.name}`)
    })

  const items: MenuItem[] = [
    { label: 'Append', onSelect: () => void give(item, 'append') },
    { label: 'Play next', onSelect: () => void give(item, 'playNext') },
    { label: 'Queue', onSelect: () => void give(item, 'queue') },
    { label: 'Move up', disabled: !up, onSelect: () => shift(-1) },
    { label: 'Move down', disabled: !down, onSelect: () => shift(1) },
    { label: 'Rename', onSelect: () => ask('rename') },
    { label: 'Delete', onSelect: () => ask('delete') },
  ]
  if (item.kind === 'smart') {
    items.unshift({ label: 'Play endlessly', onSelect: () => void give(item, 'endless') })
    items.push({
      label: 'Edit rules',
      // The menu has given the focus back to its button, which gets it again later.
      onSelect: () => openEditor(item.id, document.activeElement as HTMLElement),
    })
  }

  const problem = error && (
    <p class="fig-playlists-problem" role="alert">
      {error}
    </p>
  )
  return (
    <li
      ref={row}
      class="fig-row"
      onKeyDown={(event) => {
        if (mode !== 'idle' && event.key === 'Escape') setMode('idle')
      }}
    >
      {mode === 'rename' ? (
        <form class="fig-playlists-question" onSubmit={rename}>
          <input
            ref={first}
            type="text"
            maxLength={200}
            aria-label={`New name for ${item.name}`}
            value={name}
            onInput={(event) => setName(event.currentTarget.value)}
          />
          <button type="submit" class="fig-button" disabled={busy}>
            Save
          </button>
          <button type="button" class="fig-button" onClick={() => setMode('idle')}>
            Cancel
          </button>
          {problem}
        </form>
      ) : mode === 'delete' ? (
        <div class="fig-playlists-question">
          <span>Delete {item.name}?</span>
          <button type="button" class="fig-button" disabled={busy} onClick={remove}>
            Delete
          </button>
          <button ref={first} type="button" class="fig-button" onClick={() => setMode('idle')}>
            Cancel
          </button>
          {problem}
        </div>
      ) : (
        <>
          <button type="button" class="fig-playlists-open" onClick={() => void give(item, 'open')}>
            <span>{item.name}</span>
            {item.kind === 'static' && (
              <>
                {' '}
                <span class="fig-playlists-count">
                  {item.trackCount === 1 ? '1 track' : `${item.trackCount} tracks`}
                </span>
              </>
            )}
          </button>
          <Menu label={`Actions for ${item.name}`} items={items} />
        </>
      )}
    </li>
  )
}

/** The saved and smart playlists, and the editor of the smart ones. */
export function PlaylistsPane() {
  const profile = profileId.value
  const state = list.value
  const mine = state.profile === profile
  const playlists = mine ? state.playlists : null
  const session = editor.value?.profile === profile ? editor.value : null
  const editing = session !== null
  const create = useRef<HTMLButtonElement>(null)
  const opener = useRef<HTMLElement | null | undefined>(undefined)

  useEffect(() => {
    // What was being edited belongs to the profile before.
    if (editor.peek() && editor.peek()!.profile !== profile) closeEditor()
    void reloadPlaylists()
  }, [profile])

  useLayoutEffect(() => {
    if (editing) opener.current = editor.peek()?.opener
    else if (opener.current !== undefined) {
      const back = opener.current?.isConnected ? opener.current : create.current
      back?.focus()
      opener.current = undefined
    }
  }, [editing])

  const rows = (kind: Summary['kind']) => (
    <ul class="fig-rows fig-playlists-list">
      {playlists!
        .filter((item) => item.kind === kind)
        .map((item) => (
          <Row
            key={item.id}
            item={item}
            at={playlists!.indexOf(item)}
            up={neighbor(playlists!, item, -1) >= 0}
            down={neighbor(playlists!, item, 1) >= 0}
            onDeleted={() => create.current?.focus()}
          />
        ))}
    </ul>
  )
  const none = (kind: Summary['kind']) => !playlists!.some((item) => item.kind === kind)

  return (
    <div class="fig-pane fig-playlists-pane">
      <div class="fig-scroll" data-testid="playlists-list" inert={editing}>
        {mine && state.error !== null && (
          <div class="fig-empty">
            <p role="alert">The playlists could not be loaded. {state.error}</p>
            <button type="button" class="fig-button" onClick={() => void reloadPlaylists()}>
              Retry
            </button>
          </div>
        )}
        {mine && state.loading && !playlists && <p class="fig-empty">Loading…</p>}
        <section aria-labelledby="fig-playlists-smart">
          <div class="fig-pane-header">
            <h2 id="fig-playlists-smart">Smart playlists</h2>
            <button
              ref={create}
              type="button"
              class="fig-button"
              onClick={(event) => openEditor(null, event.currentTarget)}
            >
              New smart playlist
            </button>
          </div>
          {playlists && (none('smart') ? <p class="fig-empty">No smart playlists yet.</p> : rows('smart'))}
        </section>
        <section aria-labelledby="fig-playlists-saved">
          <div class="fig-pane-header">
            <h2 id="fig-playlists-saved">Saved playlists</h2>
          </div>
          {playlists &&
            (none('static') ? (
              <p class="fig-empty">
                No saved playlists yet. Save as, in the playlist, makes one.
              </p>
            ) : (
              rows('static')
            ))}
        </section>
      </div>
      {session && (
        <SmartEditor key={session.key} session={session} onSaved={() => void reloadPlaylists()} />
      )}
    </div>
  )
}

export const playlistsTab: PaneTab = {
  id: 'playlists',
  label: 'Playlists',
  order: 30,
  component: PlaylistsPane,
}

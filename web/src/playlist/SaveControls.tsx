// The playlist's name, Save, Save as, and Clear, and the questions saving can raise.
import { useLayoutEffect, useRef, useState } from 'preact/hooks'
import type { ComponentChildren } from 'preact'
import { api, ApiError, profileId } from '../api/client'
import type { LoadedFrom } from '../player/commands'
import { player } from '../player/store'
import { reloadPlaylists } from '../playlists/PlaylistsPane'
import { showToast } from '../ui/Toast'
import { isChanged } from './working'

/** The playlist as it was when Save or Save as was pressed. */
interface Pressed {
  ids: number[]
  keys: Set<string>
  from: LoadedFrom | null
}

type Question =
  | { kind: 'name'; pressed: Pressed; error?: string }
  | { kind: 'stale'; pressed: Pressed; revision: number }
  | { kind: 'gone'; pressed: Pressed }
  | { kind: 'failed'; pressed: Pressed; message: string; revision: number }

function press(): Pressed {
  const { rows, loadedFrom } = player.working.peek()
  return {
    ids: rows.map((row) => row.trackId),
    keys: new Set(rows.map((row) => row.key)),
    from: loadedFrom,
  }
}

/**
 * Says that `pressed` is now saved as `saved`, unless another playlist has taken its place
 * meanwhile: replacing and clearing leave none of the rows.
 */
function markSaved(pressed: Pressed, saved: LoadedFrom): void {
  const { rows, loadedFrom } = player.working.peek()
  const same =
    loadedFrom?.playlistId === pressed.from?.playlistId &&
    (rows.some((row) => pressed.keys.has(row.key)) || (rows.length === 0 && pressed.keys.size === 0))
  if (same) player.dispatch({ type: 'markSaved', loadedFrom: saved, trackIds: pressed.ids })
}

interface SaveControlsProps {
  onClear: () => void
  /** The pane is narrow. */
  narrow: boolean
  /** The filter and the sort menu, between the name and the buttons. */
  children?: ComponentChildren
  /** The menu of the playlist, after the buttons. */
  menu?: ComponentChildren
}

export function SaveControls({ onClear, narrow, children, menu }: SaveControlsProps) {
  const working = player.working.value
  const { loadedFrom } = working
  const [question, setQuestion] = useState<Question | null>(null)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const input = useRef<HTMLInputElement>(null)

  useLayoutEffect(() => {
    if (question?.kind === 'name') input.current?.focus()
  }, [question?.kind])

  const askName = (pressed: Pressed) => {
    setName(pressed.from?.name ?? '')
    setQuestion({ kind: 'name', pressed })
  }

  /** Runs one request, unless the profile has changed by the time it is answered. */
  const during = async (run: (stale: () => boolean) => Promise<void>) => {
    const profile = profileId.peek()
    setBusy(true)
    try {
      await run(() => profile !== profileId.peek())
    } finally {
      setBusy(false)
    }
  }

  const put = (pressed: Pressed, revision: number) =>
    during(async (stale) => {
      const from = pressed.from!
      setQuestion(null)
      try {
        const saved = await api<{ revision: number }>(`/api/playlists/${from.playlistId}`, {
          method: 'PUT',
          body: { trackIds: pressed.ids, baseRevision: revision },
        })
        if (stale()) return
        markSaved(pressed, { ...from, revision: saved.revision })
        showToast(`Saved ${from.name}`)
        void reloadPlaylists()
      } catch (error) {
        if (stale()) return
        const { code, status, details, message } = error as ApiError
        if (code === 'stale_revision' && typeof details?.revision === 'number') {
          setQuestion({ kind: 'stale', pressed, revision: details.revision })
        } else if (status === 404) setQuestion({ kind: 'gone', pressed })
        else setQuestion({ kind: 'failed', pressed, message, revision })
      }
    })

  const post = (pressed: Pressed, to: string) =>
    during(async (stale) => {
      try {
        const made = await api<{ id: number; revision: number }>('/api/playlists', {
          method: 'POST',
          body: { name: to, trackIds: pressed.ids },
        })
        if (stale()) return
        markSaved(pressed, { playlistId: made.id, name: to, revision: made.revision })
        setQuestion(null)
        showToast(`Saved ${to}`)
        void reloadPlaylists()
      } catch (error) {
        if (!stale()) setQuestion({ kind: 'name', pressed, error: (error as ApiError).message })
      }
    })

  const save = () => {
    const pressed = press()
    if (pressed.from) void put(pressed, pressed.from.revision)
    else askName(pressed)
  }

  const submit = (event: Event) => {
    event.preventDefault()
    const to = name.trim()
    if (question?.kind === 'name' && to !== '') void post(question.pressed, to)
  }

  const cancel = (
    <button type="button" class="fig-button" onClick={() => setQuestion(null)}>
      Cancel
    </button>
  )
  const saveAs = (pressed: Pressed) => (
    <button type="button" class="fig-button" onClick={() => askName(pressed)}>
      Save as
    </button>
  )
  const nothing = working.rows.length === 0 && loadedFrom === null
  const endless = working.dynamic !== null

  return (
    <>
      <header class={`fig-pane-header fig-playlist-header${narrow ? ' fig-playlist-narrow' : ''}`}>
        <h2>
          {loadedFrom ? loadedFrom.name : 'Playlist'}
          {isChanged(working) && ' (changed)'}
        </h2>
        {children}
        {!endless && (
          <button type="button" class="fig-button" disabled={busy || nothing} onClick={save}>
            Save
          </button>
        )}
        <button
          type="button"
          class="fig-button"
          disabled={busy || nothing}
          onClick={() => askName(press())}
        >
          Save as
        </button>
        <button type="button" class="fig-button" disabled={nothing && !endless} onClick={onClear}>
          Clear
        </button>
        {menu}
      </header>
      {question?.kind === 'name' && (
        <form
          class="fig-playlist-question"
          onSubmit={submit}
          onKeyDown={(event) => event.key === 'Escape' && setQuestion(null)}
        >
          <input
            ref={input}
            type="text"
            maxLength={200}
            aria-label="Name of the new playlist"
            value={name}
            onInput={(event) => setName(event.currentTarget.value)}
          />
          <button type="submit" class="fig-button" disabled={busy || name.trim() === ''}>
            Save
          </button>
          {cancel}
          {question.error && <p role="alert">{question.error}</p>}
        </form>
      )}
      {question?.kind === 'stale' && (
        <div class="fig-playlist-question">
          <p role="alert">{question.pressed.from!.name} has changed since you loaded it.</p>
          <button
            type="button"
            class="fig-button"
            onClick={() => void put(question.pressed, question.revision)}
          >
            Replace
          </button>
          {saveAs(question.pressed)}
          {cancel}
        </div>
      )}
      {question?.kind === 'gone' && (
        <div class="fig-playlist-question">
          <p role="alert">{question.pressed.from!.name} has been deleted.</p>
          {saveAs(question.pressed)}
          {cancel}
        </div>
      )}
      {question?.kind === 'failed' && (
        <div class="fig-playlist-question">
          <p role="alert">The playlist was not saved. {question.message}</p>
          <button
            type="button"
            class="fig-button"
            onClick={() => void put(question.pressed, question.revision)}
          >
            Retry
          </button>
          {cancel}
        </div>
      )}
    </>
  )
}

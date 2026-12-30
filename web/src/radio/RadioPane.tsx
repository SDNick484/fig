// The Radio tab: the stations of the house.
import { signal } from '@preact/signals'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import type { Station } from '../api/types'
import { visiblePane } from '../layout/panes'
import type { PaneTab } from '../paneTab'
import { inUse } from '../player/inUse'
import { Menu, type MenuItem } from '../ui/Menu'
import { showToast } from '../ui/Toast'
import { AddAddress, sentence } from './AddAddress'
import { useSearch } from './Search'
import { changeStations, reloadStations, stations } from './stations'
import { about, statusWords } from './words'
import './radio.css'

const loadProblem = signal<string | null>(null)
/** Settles when every change in the queue has been answered. It never rejects. */
let sent: Promise<void> = Promise.resolve()
let waiting = 0
/** Moves asked for before one failed were made on a list that was wrong. */
let failures = 0

async function reload(): Promise<void> {
  // Asked for during a change, the list would undo what already shows.
  if (waiting > 0) await sent
  try {
    await reloadStations()
    loadProblem.value = null
  } catch (error) {
    loadProblem.value = sentence((error as ApiError).message)
  }
}

/** Sends one change after another, and asks after the last one what the server holds now. */
function inTurn(send: () => Promise<void>): void {
  waiting++
  sent = sent.then(send).finally(() => {
    if (--waiting === 0) void reload()
  })
}

const said = (error: unknown) => sentence((error as ApiError).message)

function move(station: Station, by: 1 | -1): void {
  const before = stations.peek()
  if (!before) return
  const to = before.findIndex(({ id }) => id === station.id) + by
  if (to < 0 || to >= before.length) return
  changeStations((all) => {
    const next = all.filter(({ id }) => id !== station.id)
    next.splice(to, 0, station)
    return next
  })
  const since = failures
  inTurn(async () => {
    if (since !== failures) return
    try {
      await api(`/api/radio/stations/${station.id}`, { method: 'PATCH', body: { position: to } })
    } catch (error) {
      failures++
      changeStations(() => before)
      showToast(`${station.name} could not be moved. ${said(error)}`)
    }
  })
}

function restore(station: Station): void {
  inTurn(async () => {
    try {
      await api(`/api/radio/stations/${station.id}/restore`, { method: 'POST' })
    } catch (error) {
      showToast(`${station.name} could not be brought back. ${said(error)}`)
    }
  })
}

/** If it is the one that plays, it goes on until someone changes it. */
function remove(station: Station): void {
  const at = stations.peek()?.findIndex(({ id }) => id === station.id) ?? -1
  changeStations((all) => all.filter(({ id }) => id !== station.id))
  inTurn(async () => {
    try {
      await api(`/api/radio/stations/${station.id}`, { method: 'DELETE' })
      showToast(`Removed ${station.name}`, { label: 'Undo', run: () => restore(station) })
    } catch (error) {
      changeStations((all) => {
        const next = all.filter(({ id }) => id !== station.id)
        next.splice(at, 0, station)
        return next
      })
      showToast(`${station.name} could not be removed. ${said(error)}`)
    }
  })
}

interface RowProps {
  station: Station
  at: number
  last: boolean
  onRemove: () => void
}

function Row({ station, at, last, onRemove }: RowProps) {
  const [renaming, setRenaming] = useState(false)
  const [name, setName] = useState(station.name)
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const row = useRef<HTMLLIElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const was = useRef(renaming)
  const moved = useRef(false)

  const radio = inUse.value?.radio
  const shown = radio?.shown.value
  const current = shown?.station.id === station.id

  const menuButton = () => row.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus()

  // Moving the row in the page may take the focus from its menu button.
  useLayoutEffect(() => {
    if (moved.current) menuButton()
    moved.current = false
  }, [at])

  useLayoutEffect(() => {
    if (renaming) field.current?.focus()
    else if (was.current) menuButton()
    was.current = renaming
  }, [renaming])

  const shift = (by: 1 | -1) => {
    moved.current = true
    move(station, by)
  }

  const rename = async (event: Event) => {
    event.preventDefault()
    const to = name.trim()
    if (to === '' || busy) return
    setBusy(true)
    setProblem(null)
    try {
      await api(`/api/radio/stations/${station.id}`, { method: 'PATCH', body: { name: to } })
      changeStations((all) => all.map((s) => (s.id === station.id ? { ...s, name: to } : s)))
      setRenaming(false)
      void reload()
    } catch (error) {
      setProblem(said(error))
    } finally {
      setBusy(false)
    }
  }

  const items: MenuItem[] = [
    {
      label: 'Rename',
      onSelect: () => {
        setName(station.name)
        setProblem(null)
        setRenaming(true)
      },
    },
    { label: 'Move up', disabled: at === 0, onSelect: () => shift(-1) },
    { label: 'Move down', disabled: last, onSelect: () => shift(1) },
    { label: 'Remove', onSelect: onRemove },
  ]

  return (
    <li ref={row} class={current ? 'fig-row fig-current' : 'fig-row'}>
      {renaming ? (
        <form
          class="fig-radio-form"
          onSubmit={(event) => void rename(event)}
          onKeyDown={(event) => event.key === 'Escape' && setRenaming(false)}
        >
          <input
            ref={field}
            type="text"
            maxLength={255}
            aria-label={`New name for ${station.name}`}
            value={name}
            onInput={(event) => setName(event.currentTarget.value)}
          />
          <button type="submit" class="fig-button" disabled={busy}>
            Save
          </button>
          <button type="button" class="fig-button" onClick={() => setRenaming(false)}>
            Cancel
          </button>
          {problem && (
            <p class="fig-radio-problem" role="alert">
              {problem}
            </p>
          )}
        </form>
      ) : (
        <>
          <button
            type="button"
            class="fig-radio-station"
            aria-current={current ? 'true' : undefined}
            onClick={() => radio?.play(station)}
          >
            <strong dir="auto">{station.name}</strong>{' '}
            <span class="fig-radio-about">{about(station)}</span>{' '}
            {current && <span class="fig-radio-status">{statusWords(shown.status)}</span>}
          </button>
          <Menu label={`Actions for ${station.name}`} items={items} />
        </>
      )}
    </li>
  )
}

export function RadioPane() {
  const list = stations.value
  const inView = visiblePane.value === 'radio'
  const tools = useRef<HTMLDivElement>(null)
  const search = useSearch(() => void reload())

  // Another device may have changed the list.
  useEffect(() => {
    if (inView) void reload()
  }, [inView])

  return (
    <section class="fig-pane" aria-label="Radio">
      <div ref={tools} class="fig-radio-tools">
        {search.form}
        <AddAddress onAdded={() => void reload()} />
      </div>
      <div class="fig-scroll">
        {search.results}
        {/* Hidden, not gone, so that the rows keep what is being typed in them. */}
        <div hidden={search.results !== null}>
          {loadProblem.value && (
            <div class="fig-empty">
              <p role="alert">The stations could not be loaded. {loadProblem.value}</p>
              <button type="button" class="fig-button" onClick={() => void reload()}>
                Retry
              </button>
            </div>
          )}
          {list?.length === 0 && (
            <p class="fig-empty">
              No stations yet. Add address takes the address of a stream, or of a .pls or .m3u file.
            </p>
          )}
          <ul class="fig-rows fig-radio-list">
            {list?.map((station, at) => (
              <Row
                key={station.id}
                station={station}
                at={at}
                last={at === list.length - 1}
                onRemove={() => {
                  tools.current?.querySelector<HTMLElement>('[aria-expanded]')?.focus()
                  remove(station)
                }}
              />
            ))}
          </ul>
        </div>
      </div>
    </section>
  )
}

export const radioTab: PaneTab = {
  id: 'radio',
  label: 'Radio',
  order: 40,
  component: RadioPane,
  // Until the list has arrived, nobody knows whether the server allows radio.
  hidden: () => stations.value === null,
}

// The search of the station directory. The words leave the house, so they are sent only when the
// form is sent, never after a pause in typing: half a word is nobody's search.
import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import type { Station } from '../api/types'
import { showToast } from '../ui/Toast'
import { sentence } from './AddAddress'
import { changeStations, stations } from './stations'
import { about } from './words'

interface Found {
  directoryId: string
  name: string
  kind: Station['kind']
  bitrate: number | null
  country: string
  stationId: number | null
}

interface Answer {
  words: string
  results?: Found[]
  problem?: string
}

const LATE_MS = 200

function Result({ found, onAdded }: { found: Found; onAdded: () => void }) {
  const [added, setAdded] = useState<number | null>(found.stationId)
  const [adding, setAdding] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  // It may have been removed since the answer came.
  const inList = added !== null && (stations.value?.some(({ id }) => id === added) ?? true)
  const { name } = found

  const add = async () => {
    if (adding || inList) return
    setAdding(true)
    setProblem(null)
    try {
      const station = await api<Station>('/api/radio/stations', {
        method: 'POST',
        body: { directoryId: found.directoryId },
      })
      changeStations((all) => [...all.filter(({ id }) => id !== station.id), station])
      setAdded(station.id)
      showToast(`Added ${station.name}`)
      // Also after the search was closed: the station is there now.
      onAdded()
    } catch (error) {
      setProblem(sentence((error as ApiError).message))
    } finally {
      setAdding(false)
    }
  }

  const details = [about(found), found.country].filter(Boolean).join(', ')
  const label = inList ? `${name} is in your list` : `${adding ? 'Adding' : 'Add'} ${name}`

  return (
    <li class="fig-row fig-radio-found">
      <div class="fig-radio-station">
        <strong dir="auto">{name}</strong> <span class="fig-radio-about">{details}</span>
      </div>
      {/* Not `disabled`, which would take the focus away. */}
      <button type="button" class="fig-button" aria-label={label} aria-disabled={adding || inList} onClick={() => void add()}>
        {inList ? 'In your list' : adding ? 'Adding…' : 'Add'}
      </button>
      {problem && (
        <p class="fig-radio-problem" role="alert">
          {problem}
        </p>
      )}
    </li>
  )
}

/** The form for the tools of the pane, and what it found, or null while nothing is searched for. */
export function useSearch(onAdded: () => void): { form: ComponentChildren; results: ComponentChildren } {
  const [words, setWords] = useState('')
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [late, setLate] = useState(false)
  /** The one search whose answer counts. */
  const running = useRef<AbortController | null>(null)
  const field = useRef<HTMLInputElement>(null)

  const drop = () => {
    running.current?.abort()
    running.current = null
    setLate(false)
  }
  useEffect(() => () => running.current?.abort(), [])

  const search = async (to: string) => {
    drop()
    const mine = (running.current = new AbortController())
    setAnswer({ words: to })
    const timer = setTimeout(() => running.current === mine && setLate(true), LATE_MS)
    try {
      // The server drops a search whose request has ended.
      const { results } = await api<{ results: Found[] }>(`/api/radio/search?q=${encodeURIComponent(to)}`, {
        signal: mine.signal,
      })
      if (running.current === mine) setAnswer({ words: to, results })
    } catch (error) {
      if (running.current === mine) setAnswer({ words: to, problem: sentence((error as ApiError).message) })
    } finally {
      clearTimeout(timer)
      if (running.current === mine) setLate(false)
    }
  }

  const close = () => {
    drop()
    setAnswer(null)
    setWords('')
    field.current?.focus()
  }

  const form = (
    <form
      class="fig-radio-search"
      role="search"
      onSubmit={(event) => {
        event.preventDefault()
        const to = words.trim()
        if (to !== '') void search(to)
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        close()
      }}
    >
      <input
        ref={field}
        type="search"
        enterKeyHint="search"
        autoComplete="off"
        maxLength={100}
        aria-label="Search the station directory"
        placeholder="Search the station directory"
        value={words}
        onInput={(event) => setWords(event.currentTarget.value)}
      />
      <button type="submit" class="fig-button">
        Search
      </button>
      {(words !== '' || answer) && (
        <p class="fig-radio-sends">Searching sends these words to Radio Browser, a public directory.</p>
      )}
    </form>
  )

  const results = answer && (
    <>
      <div class="fig-radio-found-head">
        <h3>Station directory</h3>
        <button type="button" class="fig-button" onClick={close}>
          Close search
        </button>
      </div>
      <p class="fig-radio-trying" role="status">
        {late && 'Searching…'}
      </p>
      {answer.problem && (
        <div class="fig-empty">
          <p role="alert">{answer.problem}</p>
          <button type="button" class="fig-button" onClick={() => void search(answer.words)}>
            Retry
          </button>
        </div>
      )}
      {answer.results?.length === 0 && <p class="fig-empty">No stations found. Adding by address still works.</p>}
      <ul class="fig-rows fig-radio-list">
        {answer.results?.map((found) => (
          <Result key={found.directoryId} found={found} onAdded={onAdded} />
        ))}
      </ul>
    </>
  )

  return { form, results }
}

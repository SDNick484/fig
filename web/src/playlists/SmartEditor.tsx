import { signal } from '@preact/signals'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError, profileId } from '../api/client'
import type { Track } from '../api/types'
import { layoutKind } from '../layout/panes'
import { CloseIcon } from '../ui/icons'
import { Stars } from '../ui/Stars'
import {
  bare,
  changeField,
  changeOp,
  FIELDS,
  fromRules,
  kindOf,
  limitProblem,
  newDraft,
  newTerm,
  opsFor,
  termProblem,
  toRules,
  UNITS,
  type Draft,
  type DraftTerm,
  type Match,
  type Rules,
} from './rules'

/** Why the server did not take the rules in `sent`. */
interface Refusal {
  sent: string
  message: string
  /** The index of the term at fault, or null for the whole. */
  term: number | null
  /** Whether asking again could help: not for a rule the server does not take. */
  again: boolean
}

interface Session {
  key: number
  /** Null for a new playlist. */
  id: number | null
  profile: number | null
  opener: HTMLElement | null
  /** Null while the rules are loading. */
  draft: Draft | null
  baseline: string
  revision: number
  loadError: string | null
  saving: boolean
  refusal: Refusal | null
  /** The revision a save was refused over, when somebody else saved first. */
  conflict: number | null
}

// Kept outside the component, so that turning a tablet, which swaps the layout,
// loses nothing that was typed.
export const editor = signal<Session | null>(null)
let sessions = 0

const snapshot = (draft: Draft) =>
  JSON.stringify({ ...draft, terms: draft.terms.map((term) => ({ ...term, key: 0 })) })

function change(key: number, to: Partial<Session>): void {
  if (editor.peek()?.key === key) editor.value = { ...editor.peek()!, ...to }
}

export function closeEditor(): void {
  editor.value = null
}

/** Opens the editor, on a new playlist when `id` is null. */
export function openEditor(id: number | null, opener: HTMLElement | null): void {
  const draft = id === null ? newDraft() : null
  editor.value = {
    key: ++sessions,
    id,
    profile: profileId.value,
    opener,
    draft,
    baseline: draft ? snapshot(draft) : '',
    revision: 0,
    loadError: null,
    saving: false,
    refusal: null,
    conflict: null,
  }
  if (id !== null) void load(sessions, id)
}

async function load(key: number, id: number): Promise<void> {
  change(key, { loadError: null })
  try {
    const got = await api<{ name: string; revision: number; rules: Rules }>(`/api/smart/${id}`)
    const rules = fromRules(got.rules)
    if (!rules) {
      change(key, { loadError: 'This playlist has a rule that cannot be edited here.' })
      return
    }
    const draft = { ...rules, name: got.name }
    change(key, { draft, baseline: snapshot(draft), revision: got.revision })
  } catch (error) {
    change(key, { loadError: (error as ApiError).message })
  }
}

function refusal(sent: string, error: ApiError): Refusal {
  const bad = error.code === 'bad_rule'
  const term = bad && typeof error.details?.term === 'number' ? error.details.term : null
  return { sent, message: error.message, term, again: !bad }
}

async function save(rules: Rules, saved: () => void): Promise<void> {
  const session = editor.peek()!
  const { key, id } = session
  const name = session.draft!.name.trim()
  change(key, { saving: true, refusal: null, conflict: null })
  try {
    if (id === null) await api('/api/smart', { method: 'POST', body: { name, rules } })
    else {
      const body = { name, rules, baseRevision: session.revision }
      await api(`/api/smart/${id}`, { method: 'PUT', body })
    }
    if (editor.peek()?.key === key) closeEditor()
    saved()
  } catch (caught) {
    const error = caught as ApiError
    const revision = error.details?.revision
    if (error.status === 409 && typeof revision === 'number') {
      change(key, { saving: false, conflict: revision })
    } else change(key, { saving: false, refusal: refusal(JSON.stringify(rules), error) })
  }
}

interface Preview {
  sent: string
  result?: { count: number; tracks: Track[] }
  refusal?: Refusal
}

/** What the rules match, asked 400 ms after the last change to them. */
function usePreview(sent: string | null) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [loading, setLoading] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (sent === null) return
    let stale = false
    let slow: ReturnType<typeof setTimeout> | undefined
    const wait = setTimeout(() => {
      slow = setTimeout(() => setLoading(true), 200)
      const body = { rules: JSON.parse(sent) as Rules }
      void api<Preview['result']>('/api/smart/preview', { method: 'POST', body })
        .then(
          (result) => ({ sent, result }),
          (error: ApiError) => ({ sent, refusal: refusal(sent, error) }),
        )
        .then((answer) => {
          if (stale) return
          clearTimeout(slow)
          setLoading(false)
          setPreview(answer)
        })
    }, 400)
    return () => {
      stale = true
      clearTimeout(wait)
      clearTimeout(slow)
      setLoading(false)
    }
  }, [sent, attempt])
  const retry = () => {
    setPreview(null)
    setAttempt((n) => n + 1)
  }
  return { preview, loading, retry }
}

interface TermProps {
  term: DraftTerm
  number: number
  problem: string | null
  onChange: (term: DraftTerm) => void
  onRemove: () => void
}

function TermValue({ term, onChange }: Pick<TermProps, 'term' | 'onChange'>) {
  const set = (part: 'value' | 'value2') => (event: { currentTarget: { value: string } }) =>
    onChange({ ...term, [part]: event.currentTarget.value })
  const number = (label: string, part: 'value' | 'value2') => (
    <input
      type="number"
      inputMode="numeric"
      min="0"
      class="fig-playlists-number"
      aria-label={label}
      value={term[part]}
      onInput={set(part)}
    />
  )
  if (bare(term.op)) return null
  switch (kindOf(term.field)) {
    case 'text':
      return <input type="text" aria-label="Value" value={term.value} onInput={set('value')} />
    case 'number':
      return number('Value', 'value')
    case 'length':
      return (
        <span class="fig-playlists-length">
          {number('Minutes', 'value')}
          <span aria-hidden="true">min</span>
          {number('Seconds', 'value2')}
          <span aria-hidden="true">s</span>
        </span>
      )
    case 'rating':
      return (
        <Stars
          value={term.value === '' ? null : Number(term.value)}
          onChange={(value) => onChange({ ...term, value: value === null ? '' : String(value) })}
        />
      )
    default:
      if (term.op === 'between') {
        return (
          <>
            <label class="fig-playlists-date">
              From
              <input type="date" value={term.value} onInput={set('value')} />
            </label>
            <label class="fig-playlists-date">
              To
              <input type="date" value={term.value2} onInput={set('value2')} />
            </label>
          </>
        )
      }
      return (
        <>
          {number('Amount', 'value')}
          <select aria-label="Unit" value={term.value2} onChange={set('value2')}>
            {UNITS.map((unit) => (
              <option key={unit} value={unit}>
                {unit}
              </option>
            ))}
          </select>
        </>
      )
  }
}

function TermRow({ term, number, problem, onChange, onRemove }: TermProps) {
  return (
    <div class="fig-playlists-term" role="group" aria-label={`Rule ${number}`}>
      <div class="fig-playlists-line fig-playlists-choice">
        <select
          aria-label={`Field of rule ${number}`}
          value={term.field}
          onChange={(event) => onChange(changeField(term, event.currentTarget.value))}
        >
          {FIELDS.map(([field, label]) => (
            <option key={field} value={field}>
              {label}
            </option>
          ))}
        </select>
        <button
          type="button"
          class="fig-icon-button fig-playlists-remove"
          aria-label={`Remove rule ${number}`}
          onClick={onRemove}
        >
          <CloseIcon />
        </button>
      </div>
      <div class="fig-playlists-line">
        <select
          aria-label={`Operator of rule ${number}`}
          value={term.op}
          onChange={(event) => onChange(changeOp(term, event.currentTarget.value))}
        >
          {opsFor(term.field).map(([op, label]) => (
            <option key={op} value={op}>
              {label}
            </option>
          ))}
        </select>
        <TermValue term={term} onChange={onChange} />
      </div>
      {problem && (
        <p class="fig-playlists-problem" role="alert">
          {problem}
        </p>
      )}
    </div>
  )
}

function Form({ session, draft, onSaved }: { session: Session; draft: Draft; onSaved: () => void }) {
  const [tried, setTried] = useState(false)
  const rules = toRules(draft)
  const sent = rules && JSON.stringify(rules)
  const { preview, loading, retry } = usePreview(sent)

  // A refusal is about the rules it was sent, and goes when they change.
  const current = preview?.sent === sent ? preview.refusal : undefined
  const refused = session.refusal?.sent === sent ? session.refusal : current
  const whole = refused && refused.term === null ? refused.message : null

  const set = (to: Partial<Draft>) => change(session.key, { draft: { ...draft, ...to } })
  const setTerms = (terms: DraftTerm[]) => set({ terms })
  const sort = draft.sort === 'random' ? null : draft.sort

  const submit = (event: Event) => {
    event.preventDefault()
    setTried(true)
    if (rules && draft.name.trim() !== '') void save(rules, onSaved)
  }
  const saveAnyway = () => {
    setTried(true)
    if (!rules || draft.name.trim() === '') return
    change(session.key, { revision: session.conflict! })
    void save(rules, onSaved)
  }

  return (
    <form class="fig-playlists-form" noValidate onSubmit={submit}>
      <fieldset disabled={session.saving}>
        <label class="fig-playlists-field">
          Name
          <input
            type="text"
            aria-label="Name"
            maxLength={200}
            value={draft.name}
            onInput={(event) => set({ name: event.currentTarget.value })}
          />
        </label>
        {tried && draft.name.trim() === '' && (
          <p class="fig-playlists-problem" role="alert">
            Enter a name.
          </p>
        )}
        <label class="fig-playlists-field">
          Match
          <select
            aria-label="Match"
            value={draft.match}
            onChange={(event) => set({ match: event.currentTarget.value as Match })}
          >
            <option value="all">All of these rules</option>
            <option value="any">Any of these rules</option>
            <option value="everything">Every track</option>
          </select>
        </label>
        {draft.match !== 'everything' && (
          <>
            {draft.terms.map((term, index) => (
              <TermRow
                key={term.key}
                term={term}
                number={index + 1}
                problem={
                  (tried ? termProblem(term) : null) ??
                  (refused?.term === index ? refused.message : null)
                }
                onChange={(to) => setTerms(draft.terms.map((t) => (t.key === to.key ? to : t)))}
                onRemove={() => setTerms(draft.terms.filter((t) => t.key !== term.key))}
              />
            ))}
            <button type="button" class="fig-button" onClick={() => setTerms([...draft.terms, newTerm()])}>
              Add rule
            </button>
          </>
        )}
        <label class="fig-playlists-field">
          Order by
          <select
            aria-label="Order by"
            value={sort?.field ?? 'random'}
            onChange={(event) => {
              const field = event.currentTarget.value
              set({
                sort:
                  field === 'random' ? 'random' : { field, descending: sort?.descending ?? false },
              })
            }}
          >
            <option value="random">Random</option>
            {FIELDS.map(([field, label]) => (
              <option key={field} value={field}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {sort && (
          <label class="fig-playlists-field">
            Direction
            <select
              aria-label="Direction"
              value={sort.descending ? 'down' : 'up'}
              onChange={(event) =>
                set({ sort: { ...sort, descending: event.currentTarget.value === 'down' } })
              }
            >
              <option value="up">Ascending</option>
              <option value="down">Descending</option>
            </select>
          </label>
        )}
        <label class="fig-playlists-field">
          Limit
          <input
            type="number"
            inputMode="numeric"
            min="1"
            aria-label="Limit"
            placeholder="No limit"
            value={draft.limit}
            onInput={(event) => set({ limit: event.currentTarget.value })}
          />
        </label>
        {limitProblem(draft.limit) && (
          <p class="fig-playlists-problem" role="alert">
            {limitProblem(draft.limit)}
          </p>
        )}
      </fieldset>

      <section class="fig-box">
        <h3 class="fig-box-head">Preview</h3>
        <div class="fig-box-body">
          {sent === null && <p>Finish the rules to see what matches.</p>}
          {loading && <p>Loading…</p>}
          {whole !== null && (
            <p class="fig-playlists-problem" role="alert">
              {whole}
            </p>
          )}
          {current?.again && (
            <button type="button" class="fig-button" onClick={retry}>
              Retry
            </button>
          )}
          {sent !== null && !current && preview?.result && (
            <>
              <p role="status">
                {preview.result.count === 1
                  ? '1 track matches'
                  : `${preview.result.count} tracks match`}
              </p>
              <ol class="fig-playlists-preview">
                {preview.result.tracks.map((track) => (
                  <li key={track.id}>
                    <span>{track.title}</span> <span class="fig-dim">{track.artist}</span>
                  </li>
                ))}
              </ol>
            </>
          )}
        </div>
      </section>

      {session.conflict !== null && (
        <div class="fig-banner" role="alert">
          <p>This playlist changed somewhere else after you opened it.</p>
          <button type="button" class="fig-button" onClick={saveAnyway}>
            Save anyway
          </button>
        </div>
      )}
      <button type="submit" class="fig-button" disabled={session.saving}>
        Save
      </button>
    </form>
  )
}

const FOCUSABLE = 'button, input, select, [tabindex="0"]'

/** The panel over the sidebar, or over the whole screen on a phone. */
export function SmartEditor({ session, onSaved }: { session: Session; onSaved: () => void }) {
  const panel = useRef<HTMLDivElement>(null)
  const keep = useRef<HTMLButtonElement>(null)
  const [asking, setAsking] = useState(false)
  const full = layoutKind.value === 'phone'
  const { draft, saving } = session

  // Before the panel is painted. Later, it could take the focus from a field that was touched at
  // once, and what is typed would be lost.
  useLayoutEffect(() => {
    panel.current?.focus()
  }, [])
  useEffect(() => {
    keep.current?.focus()
  }, [asking])

  const requestClose = () => {
    if (saving) return
    if (draft && snapshot(draft) !== session.baseline) setAsking(true)
    else closeEditor()
  }
  const keepEditing = () => {
    setAsking(false)
    panel.current?.focus()
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      if (asking) keepEditing()
      else requestClose()
      return
    }
    // Full screen, what is behind cannot be seen, so Tab goes round inside.
    if (event.key !== 'Tab' || !full) return
    const all = Array.from(panel.current!.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
      (element) => !element.matches(':disabled'),
    )
    const at = all.indexOf(document.activeElement as HTMLElement)
    const edge = event.shiftKey ? at <= 0 : at === all.length - 1
    if (!edge) return
    event.preventDefault()
    all[event.shiftKey ? all.length - 1 : 0]?.focus()
  }

  const title = session.id === null ? 'New smart playlist' : 'Edit rules'
  return (
    <div
      ref={panel}
      class={full ? 'fig-playlists-editor fig-playlists-editor-full' : 'fig-playlists-editor'}
      role="dialog"
      aria-label={title}
      aria-modal={full ? 'true' : undefined}
      tabIndex={-1}
      onKeyDown={onKeyDown}
    >
      <header class="fig-pane-header">
        <h2>{title}</h2>
        <button
          type="button"
          class="fig-icon-button"
          aria-label="Close"
          disabled={saving}
          onClick={requestClose}
        >
          <CloseIcon />
        </button>
      </header>
      {asking && (
        <div class="fig-banner">
          <p>Discard your changes?</p>
          <button ref={keep} type="button" class="fig-button" onClick={keepEditing}>
            Keep editing
          </button>
          <button type="button" class="fig-button" onClick={closeEditor}>
            Discard
          </button>
        </div>
      )}
      <div class="fig-scroll">
        {draft ? (
          <Form session={session} draft={draft} onSaved={onSaved} />
        ) : session.loadError ? (
          <div class="fig-empty">
            <p role="alert">{session.loadError}</p>
            <button type="button" class="fig-button" onClick={() => void load(session.key, session.id!)}>
              Retry
            </button>
          </div>
        ) : (
          <p class="fig-empty">Loading…</p>
        )}
      </div>
    </div>
  )
}

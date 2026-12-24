// The rules of a smart playlist, as the server takes them and as the editor holds them.

export type Match = 'all' | 'any' | 'everything'
export type Sort = { field: string; descending: boolean } | 'random'

export interface Term {
  field: string
  op: string
  value: string | number | null
  value2?: string | number | null
}

export interface Rules {
  match: Match
  terms: Term[]
  sort: Sort
  limit: number | null
}

/** How a field's value is typed in. Text, the two dates, and three sorts of number. */
export type Kind = 'text' | 'number' | 'length' | 'rating' | 'date'

export const FIELDS: readonly (readonly [field: string, label: string, kind: Kind])[] = [
  ['title', 'Title', 'text'],
  ['artist', 'Artist', 'text'],
  ['albumArtist', 'Album artist', 'text'],
  ['album', 'Album', 'text'],
  ['genre', 'Genre', 'text'],
  ['composer', 'Composer', 'text'],
  ['comment', 'Comment', 'text'],
  ['filename', 'File name', 'text'],
  ['year', 'Year', 'number'],
  ['trackNo', 'Track number', 'number'],
  ['discNo', 'Disc number', 'number'],
  ['length', 'Length', 'length'],
  ['bitrate', 'Bit rate', 'number'],
  ['playCount', 'Play count', 'number'],
  ['skipCount', 'Skip count', 'number'],
  ['score', 'Score', 'number'],
  ['rating', 'Rating', 'rating'],
  ['addedAt', 'Date added', 'date'],
  ['firstPlayed', 'First played', 'date'],
  ['lastPlayed', 'Last played', 'date'],
]

type Ops = readonly (readonly [op: string, label: string])[]

const TEXT_OPS: Ops = [
  ['contains', 'contains'],
  ['notContains', 'does not contain'],
  ['startsWith', 'starts with'],
  ['endsWith', 'ends with'],
  ['equals', 'is'],
  ['notEquals', 'is not'],
  ['empty', 'is empty'],
  ['notEmpty', 'is not empty'],
]
const NUMBER_OPS: Ops = [
  ['equals', 'is'],
  ['notEquals', 'is not'],
  ['greater', 'is greater than'],
  ['less', 'is less than'],
]
const DATE_OPS: Ops = [
  ['inLast', 'in the last'],
  ['notInLast', 'not in the last'],
  ['between', 'between'],
]

export const UNITS = ['hours', 'days', 'weeks', 'months', 'years']

export const kindOf = (field: string): Kind | undefined => FIELDS.find(([f]) => f === field)?.[2]

export function opsFor(field: string): Ops {
  const kind = kindOf(field)
  return kind === 'text' ? TEXT_OPS : kind === 'date' ? DATE_OPS : NUMBER_OPS
}

/** Whether the operator asks for no value. */
export const bare = (op: string) => op === 'empty' || op === 'notEmpty'

/**
 * A term while it is typed. What `value` and `value2` hold follows the kind:
 * text or a number; minutes and seconds; half stars; an amount and its unit; or
 * two dates, as yyyy-mm-dd.
 */
export interface DraftTerm {
  key: number
  field: string
  op: string
  value: string
  value2: string
}

export interface Draft {
  name: string
  match: Match
  terms: DraftTerm[]
  sort: Sort
  limit: string
}

let keys = 0

const blank = (field: string, op: string) => ({
  value: '',
  value2: kindOf(field) === 'date' && op !== 'between' ? 'days' : '',
})

export function newTerm(): DraftTerm {
  return { key: ++keys, field: 'title', op: 'contains', ...blank('title', 'contains') }
}

export function newDraft(): Draft {
  return {
    name: '',
    match: 'all',
    terms: [newTerm()],
    sort: { field: 'artist', descending: false },
    limit: '',
  }
}

/** The operator stays if it fits the new field, else it is the first that does. */
export function changeField(term: DraftTerm, field: string): DraftTerm {
  const ops = opsFor(field)
  const op = ops.some(([o]) => o === term.op) ? term.op : ops[0]![0]
  const same = kindOf(field) === kindOf(term.field)
  return { ...term, field, op, ...(same ? {} : blank(field, op)) }
}

export function changeOp(term: DraftTerm, op: string): DraftTerm {
  const reshaped = kindOf(term.field) === 'date' && (op === 'between') !== (term.op === 'between')
  return { ...term, op, ...(reshaped ? blank(term.field, op) : {}) }
}

const whole = (text: string) => /^\d+$/.test(text.trim())

/** The first second, or the last, of a day in this device's time zone. */
function seconds(date: string, end: boolean): number {
  const [year = 0, month = 1, day = 1] = date.split('-').map(Number)
  const time = end ? new Date(year, month - 1, day, 23, 59, 59) : new Date(year, month - 1, day)
  return Math.floor(time.getTime() / 1000)
}

function dateText(at: number): string {
  const date = new Date(at * 1000)
  const two = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
}

/** What is missing or wrong in a term, or null when it can be sent. */
export function termProblem({ field, op, value, value2 }: DraftTerm): string | null {
  if (bare(op)) return null
  switch (kindOf(field)) {
    case 'text':
      return value === '' ? 'Enter some text.' : null
    case 'number':
      if (value.trim() === '' || !(Number(value) >= 0)) return 'Enter a number.'
      return field !== 'score' && !whole(value) ? 'Enter a whole number.' : null
    case 'length':
      if (value === '' && value2 === '') return 'Enter a length.'
      if (!whole(value || '0') || !whole(value2 || '0')) return 'Enter whole numbers for the length.'
      return Number(value2) > 59 ? 'Seconds go up to 59.' : null
    case 'rating':
      return value === '' ? 'Choose a rating.' : null
    default:
      if (op !== 'between') {
        return whole(value) && Number(value) > 0 ? null : 'Enter a whole number, 1 or more.'
      }
      if (value === '' || value2 === '') return 'Choose both dates.'
      return value > value2 ? 'The first date is after the second.' : null
  }
}

function toTerm(term: DraftTerm): Term {
  const { field, op, value, value2 } = term
  if (bare(op)) return { field, op, value: null }
  switch (kindOf(field)) {
    case 'text':
      return { field, op, value }
    case 'length':
      return { field, op, value: Number(value || 0) * 60 + Number(value2 || 0) }
    case 'date':
      return op === 'between'
        ? { field, op, value: seconds(value, false), value2: seconds(value2, true) }
        : { field, op, value: Number(value), value2 }
    default:
      return { field, op, value: Number(value) }
  }
}

export const limitProblem = (limit: string): string | null =>
  limit === '' || (whole(limit) && Number(limit) > 0) ? null : 'Enter a whole number, 1 or more.'

/** The rules to send, or null while something is unfinished. */
export function toRules(draft: Draft): Rules | null {
  const terms = draft.match === 'everything' ? [] : draft.terms
  if (limitProblem(draft.limit) || terms.some((term) => termProblem(term))) return null
  return {
    match: draft.match,
    terms: terms.map(toTerm),
    sort: draft.sort,
    limit: draft.limit === '' ? null : Number(draft.limit),
  }
}

function fromTerm({ field, op, value, value2 }: Term): DraftTerm {
  const term = { key: ++keys, field, op, value: '', value2: '' }
  if (bare(op)) return term
  const kind = kindOf(field)
  if (kind === 'length') {
    const total = Number(value)
    return { ...term, value: String(Math.floor(total / 60)), value2: String(total % 60) }
  }
  if (kind === 'date' && op === 'between') {
    return { ...term, value: dateText(Number(value)), value2: dateText(Number(value2)) }
  }
  return { ...term, value: String(value ?? ''), value2: String(value2 ?? '') }
}

/** The draft of stored rules, without a name. Null if the editor cannot show them. */
export function fromRules(rules: Rules): Draft | null {
  const known = rules.terms.every(
    ({ field, op }) => kindOf(field) !== undefined && opsFor(field).some(([o]) => o === op),
  )
  if (!known) return null
  return {
    name: '',
    match: rules.match,
    terms: rules.terms.map(fromTerm),
    sort: rules.sort,
    limit: rules.limit === null ? '' : String(rules.limit),
  }
}

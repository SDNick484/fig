import { describe, expect, test } from 'vitest'
import {
  changeField,
  changeOp,
  FIELDS,
  fromRules,
  newDraft,
  newTerm,
  opsFor,
  termProblem,
  toRules,
  type Draft,
  type DraftTerm,
  type Rules,
} from './rules'

const term = (field: string, op: string, value = '', value2 = ''): DraftTerm => ({
  ...newTerm(),
  field,
  op,
  value,
  value2,
})
const draft = (...terms: DraftTerm[]): Draft => ({ ...newDraft(), terms })
const sent = (t: DraftTerm) => toRules(draft(t))!.terms[0]

describe('operators', () => {
  test('are those of the kind of field', () => {
    const ops = (field: string) => opsFor(field).map(([op]) => op)
    const text = [
      'contains',
      'notContains',
      'startsWith',
      'endsWith',
      'equals',
      'notEquals',
      'empty',
      'notEmpty',
    ]
    for (const field of ['title', 'artist', 'albumArtist', 'album', 'genre', 'composer', 'comment', 'filename']) {
      expect(ops(field)).toEqual(text)
    }
    const number = ['equals', 'notEquals', 'greater', 'less']
    for (const field of ['year', 'trackNo', 'discNo', 'length', 'bitrate', 'playCount', 'skipCount', 'score', 'rating']) {
      expect(ops(field)).toEqual(number)
    }
    for (const field of ['addedAt', 'firstPlayed', 'lastPlayed']) {
      expect(ops(field)).toEqual(['inLast', 'notInLast', 'between'])
    }
    expect(FIELDS).toHaveLength(20)
  })

  test('are kept on a change of field when they still fit, else the first is taken', () => {
    expect(changeField(term('title', 'equals', 'a'), 'album')).toMatchObject({ op: 'equals', value: 'a' })
    expect(changeField(term('title', 'equals', 'a'), 'year')).toMatchObject({ op: 'equals', value: '' })
    expect(changeField(term('title', 'endsWith', 'a'), 'year')).toMatchObject({ op: 'equals' })
    expect(changeField(term('year', 'greater', '1'), 'addedAt')).toMatchObject({
      op: 'inLast',
      value: '',
      value2: 'days',
    })
  })

  test('keep the values between the two "in the last", and drop them for between', () => {
    const last = term('addedAt', 'inLast', '3', 'weeks')
    expect(changeOp(last, 'notInLast')).toMatchObject({ value: '3', value2: 'weeks' })
    expect(changeOp(last, 'between')).toMatchObject({ value: '', value2: '' })
  })
})

describe('the rules sent', () => {
  test('carry text, numbers, and no value for empty', () => {
    expect(sent(term('artist', 'contains', 'Sam'))).toEqual({ field: 'artist', op: 'contains', value: 'Sam' })
    expect(sent(term('genre', 'empty', 'left over'))).toEqual({ field: 'genre', op: 'empty', value: null })
    expect(sent(term('playCount', 'equals', '0'))).toEqual({ field: 'playCount', op: 'equals', value: 0 })
  })

  test('carry length in whole seconds and rating in half stars', () => {
    expect(sent(term('length', 'greater', '3', '30'))).toEqual({ field: 'length', op: 'greater', value: 210 })
    expect(sent(term('length', 'less', '', '45'))).toMatchObject({ value: 45 })
    expect(sent(term('rating', 'greater', '7'))).toMatchObject({ value: 7 })
  })

  test('carry an amount with its unit, and dates as the first and last second of the day', () => {
    expect(sent(term('lastPlayed', 'inLast', '2', 'months'))).toEqual({
      field: 'lastPlayed',
      op: 'inLast',
      value: 2,
      value2: 'months',
    })
    expect(sent(term('addedAt', 'between', '2024-01-05', '2024-02-10'))).toEqual({
      field: 'addedAt',
      op: 'between',
      value: new Date(2024, 0, 5).getTime() / 1000,
      value2: new Date(2024, 1, 10, 23, 59, 59).getTime() / 1000,
    })
  })

  test('are not made while a term is unfinished, which says why', () => {
    const cases: [DraftTerm, RegExp][] = [
      [term('title', 'contains'), /text/],
      [term('year', 'equals'), /number/],
      [term('year', 'equals', '1.5'), /whole number/],
      [term('length', 'less'), /length/],
      [term('length', 'less', '1', '75'), /59/],
      [term('rating', 'equals'), /rating/],
      [term('addedAt', 'inLast', '0', 'days'), /whole number/],
      [term('addedAt', 'between', '2024-01-05', ''), /dates/],
      [term('addedAt', 'between', '2024-02-05', '2024-01-05'), /after/],
    ]
    for (const [t, why] of cases) {
      expect(termProblem(t)).toMatch(why)
      expect(toRules(draft(t))).toBeNull()
    }
  })

  test('have no terms when every track matches, and a limit only when given', () => {
    const rules = toRules({ ...draft(term('title', 'contains')), match: 'everything', limit: '' })!
    expect(rules).toMatchObject({ match: 'everything', terms: [], limit: null })
    expect(toRules({ ...newDraft(), terms: [], limit: '50' })!.limit).toBe(50)
    expect(toRules({ ...newDraft(), terms: [], limit: '0' })).toBeNull()
    expect(toRules({ ...newDraft(), terms: [], sort: 'random' })!.sort).toBe('random')
  })

  test('come back the same from what the server gave', () => {
    const rules: Rules = {
      match: 'any',
      terms: [
        { field: 'title', op: 'startsWith', value: 'A' },
        { field: 'comment', op: 'notEmpty', value: null },
        { field: 'length', op: 'less', value: 125 },
        { field: 'rating', op: 'greater', value: 0 },
        { field: 'addedAt', op: 'notInLast', value: 4, value2: 'hours' },
        {
          field: 'firstPlayed',
          op: 'between',
          value: new Date(2023, 2, 1).getTime() / 1000,
          value2: new Date(2023, 2, 2, 23, 59, 59).getTime() / 1000,
        },
      ],
      sort: { field: 'score', descending: true },
      limit: 25,
    }
    expect(toRules(fromRules(rules)!)).toEqual(rules)
  })

  test('that use a field or an operator this version does not know are not read', () => {
    const rules = (field: string, op: string): Rules => ({
      match: 'all',
      terms: [{ field, op, value: 1 }],
      sort: 'random',
      limit: null,
    })
    expect(fromRules(rules('mood', 'equals'))).toBeNull()
    expect(fromRules(rules('year', 'contains'))).toBeNull()
  })
})

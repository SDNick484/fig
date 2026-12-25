// @vitest-environment node
import { expect, test } from 'vitest'
import { whySentence } from './why'
import type { Reason } from './working'

test.each<[Reason, string]>([
  [{ kind: 'similarArtist', name: 'Band one' }, 'Listeners of Band one also play Band three.'],
  [{ kind: 'sameArtist', name: 'Band three' }, 'Another song by Band three.'],
  [{ kind: 'genre', name: 'Folk' }, 'The same genre: Folk.'],
  [{ kind: 'years' }, 'From the same years.'],
  [{ kind: 'playlist' }, 'You saved it in a playlist together with songs from this one.'],
  [{ kind: 'sitting' }, 'You have played it along with songs from this one.'],
])('%o', (reason, sentence) => {
  expect(whySentence(reason, 'Band three')).toBe(sentence)
})

test('a song whose artist is not known, and a name with its own full stop', () => {
  expect(whySentence({ kind: 'similarArtist', name: 'Band one' })).toBe('Listeners of Band one also play this artist.')
  expect(whySentence({ kind: 'similarArtist', name: 'Band one' }, '')).toMatch(/this artist\.$/)
  expect(whySentence({ kind: 'sameArtist', name: 'Example Co.' })).toBe('Another song by Example Co.')
})

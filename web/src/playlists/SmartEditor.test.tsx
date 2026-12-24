import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { layoutKind } from '../layout/panes'
import { PlaylistsPane } from './PlaylistsPane'
import { closeEditor } from './SmartEditor'
import { fakeServer, held, track } from './testServer'

const LIST = { playlists: [{ id: 1, name: 'Favorites', kind: 'smart', revision: 3, trackCount: 0 }] }
const RULES = {
  match: 'all',
  terms: [{ field: 'rating', op: 'greater', value: 7 }],
  sort: { field: 'score', descending: true },
  limit: 50,
}
const PREVIEW = { count: 12, tracks: [track(1, 'First song'), track(2, 'Second song', 'Jordan')] }

function server(extra: Parameters<typeof fakeServer>[0] = {}) {
  return fakeServer({
    'GET /api/playlists': () => ({ body: LIST }),
    'GET /api/smart/1': () => ({ body: { id: 1, name: 'Favorites', revision: 3, rules: RULES } }),
    'POST /api/smart/preview': () => ({ body: PREVIEW }),
    'POST /api/smart': () => ({ body: { id: 9, revision: 1 } }),
    'PUT /api/smart/1': () => ({ body: { revision: 4 } }),
    ...extra,
  })
}

const panel = () => screen.getByRole('dialog')
const field = (n = 1) => screen.getByRole('combobox', { name: `Field of rule ${n}` })
const operator = (n = 1) => screen.getByRole('combobox', { name: `Operator of rule ${n}` })
const rule = (n = 1) => screen.getByRole('group', { name: `Rule ${n}` })
const wait = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
const settle = () => wait(400)

/** With fake timers, so the 400 ms of the preview are under the test's hand. */
async function openNew() {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) })
  const view = render(<PlaylistsPane />)
  await user.click(await screen.findByRole('button', { name: 'New smart playlist' }))
  return { user, view }
}

async function openFavorites() {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) })
  render(<PlaylistsPane />)
  await user.click(await screen.findByRole('button', { name: 'Actions for Favorites' }))
  await user.click(screen.getByRole('menuitem', { name: 'Edit rules' }))
  await screen.findByRole('textbox', { name: 'Name' })
  return user
}

beforeEach(() => {
  profileId.value = 1
  layoutKind.value = 'wide'
})

afterEach(() => {
  void act(() => closeEditor())
  profileId.value = null
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test('offers only the operators that fit the field, keeping the chosen one if it does', async () => {
  server()
  const { user } = await openNew()
  const labels = () => within(operator()).getAllByRole('option').map((o) => o.textContent)
  expect(labels()).toEqual([
    'contains',
    'does not contain',
    'starts with',
    'ends with',
    'is',
    'is not',
    'is empty',
    'is not empty',
  ])
  await user.selectOptions(operator(), 'equals')
  await user.selectOptions(field(), 'year')
  expect(labels()).toEqual(['is', 'is not', 'is greater than', 'is less than'])
  expect(operator()).toHaveValue('equals')
  await user.selectOptions(field(), 'addedAt')
  expect(labels()).toEqual(['in the last', 'not in the last', 'between'])
  expect(operator()).toHaveValue('inLast')
})

test('takes each kind of value with its own control', async () => {
  const fake = server()
  const { user } = await openNew()
  await user.selectOptions(field(), 'length')
  await user.type(within(rule()).getByRole('spinbutton', { name: 'Minutes' }), '3')
  await user.type(within(rule()).getByRole('spinbutton', { name: 'Seconds' }), '30')
  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  await user.selectOptions(field(2), 'rating')
  const stars = within(rule(2)).getByRole('slider', { name: 'Rating' })
  stars.focus()
  await user.keyboard('{End}{ArrowLeft}')
  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  await user.selectOptions(field(3), 'lastPlayed')
  await user.type(within(rule(3)).getByRole('spinbutton', { name: 'Amount' }), '2')
  await user.selectOptions(within(rule(3)).getByRole('combobox', { name: 'Unit' }), 'weeks')
  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  await user.selectOptions(field(4), 'addedAt')
  await user.selectOptions(operator(4), 'between')
  const from = within(rule(4)).getByLabelText('From')
  expect(from).toHaveAttribute('type', 'date')
  fireEvent.input(from, { target: { value: '2024-01-01' } })
  fireEvent.input(within(rule(4)).getByLabelText('To'), { target: { value: '2024-01-31' } })
  await settle()
  expect(fake.sent('POST /api/smart/preview').at(-1)!.body).toEqual({
    rules: {
      match: 'all',
      terms: [
        { field: 'length', op: 'equals', value: 210 },
        { field: 'rating', op: 'equals', value: 9 },
        { field: 'lastPlayed', op: 'inLast', value: 2, value2: 'weeks' },
        {
          field: 'addedAt',
          op: 'between',
          value: new Date(2024, 0, 1).getTime() / 1000,
          value2: new Date(2024, 0, 31, 23, 59, 59).getTime() / 1000,
        },
      ],
      sort: { field: 'artist', descending: false },
      limit: null,
    },
  })
})

test('previews the count and tracks, 400 ms after the last change', async () => {
  const fake = server()
  const { user } = await openNew()
  expect(screen.getByText('Finish the rules to see what matches.')).toBeInTheDocument()
  await user.type(within(rule()).getByRole('textbox', { name: 'Value' }), 'so')
  await wait(300)
  expect(fake.sent('POST /api/smart/preview')).toHaveLength(0)
  await wait(100)
  expect(fake.sent('POST /api/smart/preview')).toHaveLength(1)
  expect(await screen.findByText('12 tracks match')).toBeInTheDocument()
  expect(screen.getByText('First song')).toBeInTheDocument()
  expect(screen.getByText('Jordan')).toBeInTheDocument()
})

test('a late preview does not replace a newer one', async () => {
  const slow = held()
  const fake = server({ 'POST /api/smart/preview': slow.handler })
  const { user } = await openNew()
  await user.type(within(rule()).getByRole('textbox', { name: 'Value' }), 'a')
  await settle()
  fake.routes['POST /api/smart/preview'] = () => ({ body: { count: 1, tracks: [track(3, 'Third')] } })
  await user.type(within(rule()).getByRole('textbox', { name: 'Value' }), 'b')
  await settle()
  expect(await screen.findByText('1 track matches')).toBeInTheDocument()
  slow.give({ body: PREVIEW })
  await settle()
  expect(screen.getByText('1 track matches')).toBeInTheDocument()
  expect(screen.queryByText('First song')).not.toBeInTheDocument()
})

test('a preview that fails can be tried again', async () => {
  const fake = server({
    'POST /api/smart/preview': () => ({
      status: 500,
      body: { error: { code: 'broken', message: 'It broke' } },
    }),
  })
  const user = await openFavorites()
  await settle()
  expect(await screen.findByRole('alert')).toHaveTextContent('It broke')
  fake.routes['POST /api/smart/preview'] = () => ({ body: PREVIEW })
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  await settle()
  expect(await screen.findByText('12 tracks match')).toBeInTheDocument()
})

test('explains a refused rule beside that rule', async () => {
  server({
    'POST /api/smart/preview': () => ({
      status: 400,
      body: { error: { code: 'bad_rule', message: 'That year is too early' }, term: 1 },
    }),
  })
  const { user } = await openNew()
  await user.type(within(rule()).getByRole('textbox', { name: 'Value' }), 'a')
  await user.click(screen.getByRole('button', { name: 'Add rule' }))
  await user.selectOptions(field(2), 'year')
  await user.type(within(rule(2)).getByRole('spinbutton', { name: 'Value' }), '1')
  await settle()
  expect(await within(rule(2)).findByRole('alert')).toHaveTextContent('That year is too early')
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  expect(within(rule(1)).queryByRole('alert')).not.toBeInTheDocument()
  await user.type(within(rule(2)).getByRole('spinbutton', { name: 'Value' }), '9')
  expect(within(rule(2)).queryByRole('alert')).not.toBeInTheDocument()
})

test('a problem with the whole is shown by the preview', async () => {
  server({
    'POST /api/smart': () => ({
      status: 400,
      body: { error: { code: 'bad_rule', message: 'Too many rules' }, term: null },
    }),
  })
  const { user } = await openNew()
  await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Mine')
  await user.type(within(rule()).getByRole('textbox', { name: 'Value' }), 'a')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Too many rules')
  expect(panel()).toBeInTheDocument()
})

test('Save asks for what is missing before it sends anything', async () => {
  const fake = server()
  const { user } = await openNew()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(screen.getByText('Enter a name.')).toBeInTheDocument()
  expect(within(rule()).getByRole('alert')).toHaveTextContent('Enter some text.')
  expect(fake.sent('POST /api/smart')).toHaveLength(0)
})

test('Save makes a new playlist, closes, and reloads the list', async () => {
  const fake = server()
  const { user } = await openNew()
  await user.type(screen.getByRole('textbox', { name: 'Name' }), ' Never played ')
  await user.selectOptions(field(), 'playCount')
  await user.type(within(rule()).getByRole('spinbutton', { name: 'Value' }), '0')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Order by' }), 'random')
  await user.type(screen.getByRole('spinbutton', { name: 'Limit' }), '50')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(fake.sent('POST /api/smart')[0]!.body).toEqual({
    name: 'Never played',
    rules: {
      match: 'all',
      terms: [{ field: 'playCount', op: 'equals', value: 0 }],
      sort: 'random',
      limit: 50,
    },
  })
  expect(fake.sent('GET /api/playlists')).toHaveLength(2)
  expect(screen.getByRole('button', { name: 'New smart playlist' })).toHaveFocus()
})

test('editing loads the rules, and saves them over the revision loaded', async () => {
  const fake = server()
  const user = await openFavorites()
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Favorites')
  expect(field()).toHaveValue('rating')
  expect(screen.getByRole('spinbutton', { name: 'Limit' })).toHaveValue(50)
  await user.selectOptions(screen.getByRole('combobox', { name: 'Match' }), 'everything')
  expect(screen.queryByRole('group', { name: 'Rule 1' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(fake.sent('PUT /api/smart/1')[0]!.body).toEqual({
    name: 'Favorites',
    rules: { ...RULES, match: 'everything', terms: [] },
    baseRevision: 3,
  })
})

test('a 409 offers to save anyway, over the new revision', async () => {
  const fake = server({
    'PUT /api/smart/1': () => ({
      status: 409,
      body: { error: { code: 'stale_revision', message: 'Changed' }, revision: 6 },
    }),
  })
  const user = await openFavorites()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText(/changed somewhere else/)).toBeInTheDocument()
  fake.routes['PUT /api/smart/1'] = () => ({ body: { revision: 7 } })
  await user.click(screen.getByRole('button', { name: 'Save anyway' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(fake.sent('PUT /api/smart/1')[1]!.body).toMatchObject({ baseRevision: 6 })
})

test('rules that cannot be loaded say so, with Retry', async () => {
  const fake = server({
    'GET /api/smart/1': () => ({
      status: 500,
      body: { error: { code: 'broken', message: 'It broke' } },
    }),
  })
  render(<PlaylistsPane />)
  await userEvent.click(await screen.findByRole('button', { name: 'Actions for Favorites' }))
  await userEvent.click(screen.getByRole('menuitem', { name: 'Edit rules' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('It broke')
  fake.routes['GET /api/smart/1'] = () => ({ body: { id: 1, name: 'Favorites', revision: 3, rules: RULES } })
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Favorites')
})

test('focus moves in, and back to what opened it', async () => {
  server()
  const user = await openFavorites()
  expect(panel()).toContainElement(document.activeElement as HTMLElement)
  await user.click(screen.getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Actions for Favorites' })).toHaveFocus()
})

test('closing with changes asks first, inside the panel', async () => {
  server()
  const user = await openFavorites()
  const confirm = vi.spyOn(window, 'confirm')
  await user.type(screen.getByRole('textbox', { name: 'Name' }), '!')
  await user.click(screen.getByRole('button', { name: 'Close' }))
  expect(within(panel()).getByText('Discard your changes?')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Keep editing' })).toHaveFocus()
  await user.click(screen.getByRole('button', { name: 'Keep editing' }))
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Favorites!')
  await user.keyboard('{Escape}')
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(confirm).not.toHaveBeenCalled()
})

test('covers the sidebar when wide, and the screen on the phone, where Tab stays in it', async () => {
  server()
  const user = await openFavorites()
  expect(panel()).not.toHaveAttribute('aria-modal')
  expect(screen.getByTestId('playlists-list')).toHaveAttribute('inert')
  await act(() => void (layoutKind.value = 'phone'))
  expect(panel()).toHaveAttribute('aria-modal', 'true')
  expect(panel()).toHaveClass('fig-playlists-editor-full')
  for (let i = 0; i < 20; i++) {
    await user.tab()
    expect(panel()).toContainElement(document.activeElement as HTMLElement)
  }
})

test('keeps what was typed when the layout changes, and drops it with the profile', async () => {
  server()
  const { user, view } = await openNew()
  await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Draft')
  view.unmount()
  render(<PlaylistsPane />)
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Draft')
  await act(() => void (profileId.value = 2))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('a field that is touched as soon as the editor shows keeps the focus', async () => {
  server()
  render(<PlaylistsPane />)
  const button = await screen.findByRole('button', { name: 'New smart playlist' })
  // Without act(), which would run at once what a browser does only after it has painted.
  button.click()
  await Promise.resolve()
  expect(panel()).toHaveFocus()
  const name = screen.getByRole('textbox', { name: 'Name' })
  name.focus()
  await new Promise((resolve) => setTimeout(resolve, 150))
  expect(name).toHaveFocus()
})

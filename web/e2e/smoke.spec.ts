// The whole app in a real browser, against the real server and generated songs (see SMOKE in
// scripts/make_fixtures.py). It does not replace the test on a real iPad.
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { fileURLToPath } from 'node:url'
import { expect, test as base, type ConsoleMessage, type Page } from '@playwright/test'
import { expectReadable } from './contrast'

/** Each worker, so each browser and size, has a server of its own that has never been used. */
async function startServer(): Promise<{ address: string; stop: () => Promise<void> }> {
  const script = fileURLToPath(new URL('serve.sh', import.meta.url))
  const server = spawn(script, { stdio: ['pipe', 'pipe', 'pipe'] })
  const exited = once(server, 'exit')
  let output = ''
  const address = await new Promise<string>((resolve, reject) => {
    const read = (data: Buffer) => {
      output += data.toString()
      const found = /running on (http:\/\/127\.0\.0\.1:\d+)/.exec(output)
      if (found) resolve(found[1]!)
    }
    server.stdout.on('data', read)
    server.stderr.on('data', read)
    server.on('error', reject)
    server.on('exit', () => reject(new Error(`The server did not start:\n${output}`)))
  })
  const stop = async () => {
    // The end of its input stops it, as it would if this process were gone.
    server.stdin.end()
    await exited
    // A request can go well for the page and still leave an error behind.
    expect(output).not.toMatch(/^(ERROR|CRITICAL|Traceback)/m)
  }
  return { address, stop }
}

/**
 * The console errors that are allowed. Browsers log each refused request, and no page can prevent
 * it. A song without a cover is answered with 404, by design, and the page then shows an empty
 * square. And on a server that cannot search for covers, the Covers screen asks and says in words
 * that it cannot: its routes are not there, or they refuse with 409.
 */
function isExpectedRefusal(message: ConsoleMessage) {
  const status = /^Failed to load resource:.* (404|409) /.exec(message.text())?.[1]
  const { url } = message.location()
  if (/\/api\/cover-lookup$/.test(url)) return status !== undefined
  return (
    status === '404' &&
    /\/api\/(covers\/\d+\?size=\d+(&v=\d+)?|albums\/\d+\/cover-candidates)$/.test(url)
  )
}

const test = base.extend<{ streams: string[] }, { server: string }>({
  server: [
    // eslint-disable-next-line no-empty-pattern
    async ({}, provide) => {
      const { address, stop } = await startServer()
      await provide(address)
      await stop()
    },
    { scope: 'worker' },
  ],
  baseURL: ({ server }, provide) => provide(server),

  /** The audio that was asked for. Also fails the test for what must not happen on any page. */
  streams: [
    async ({ context, server }, provide) => {
      const streams: string[] = []
      const problems: string[] = []
      context.on('request', (request) => {
        const url = new URL(request.url())
        if (/^\/api\/stream\/.*\/(original|aac-160)$/.test(url.pathname)) streams.push(url.pathname)
        if (url.origin !== server && !['blob:', 'data:'].includes(url.protocol)) {
          problems.push(`request to another origin: ${request.url()}`)
        }
      })
      context.on('weberror', (error) => problems.push(`page error: ${error.error().stack}`))
      context.on('console', (message) => {
        if (message.type() !== 'error' || isExpectedRefusal(message)) return
        problems.push(`console error: ${message.text()} (${message.location().url})`)
      })
      await provide(streams)
      expect(problems).toEqual([])
    },
    { auto: true },
  ],
})

const player = (page: Page) => page.getByRole('region', { name: 'Player' })
const rows = (page: Page) => page.getByRole('list', { name: 'Playlist tracks' }).getByRole('listitem')
const current = (page: Page) => rows(page).locator('[aria-current="true"]')
const nowPlaying = (page: Page) => page.getByRole('region', { name: 'Now playing' })

/** On the phone, one pane at a time. Beside the sidebar, the playlist is always there. */
async function show(page: Page, pane: 'Context' | 'Collection' | 'Playlist') {
  const tab = page.getByRole('tab', { name: pane, exact: true }).first()
  if (pane !== 'Playlist' || (await tab.isVisible())) await tab.tap()
}

async function press(page: Page, name: 'Play' | 'Pause' | 'Next') {
  await player(page).getByRole('button', { name, exact: true }).tap()
}

async function expectSong(page: Page, title: string) {
  await expect(player(page)).toContainText(`${title}, Jordan Vale`)
}

/** Waits until the song has gone on by a second or more. */
async function expectToMove(page: Page) {
  const seconds = async () =>
    Number(await page.getByRole('slider', { name: 'Seek' }).getAttribute('aria-valuenow'))
  const start = await seconds()
  await expect.poll(seconds).toBeGreaterThan(start)
}

/** The message on screen lies over neither the player nor the footer of the playlist. */
async function expectToastInTheClear(page: Page, message: string) {
  const toast = page.locator('.fig-toast > div', { hasText: message })
  await expect(async () => {
    const box = await toast.boundingBox({ timeout: 1000 })
    expect(box).not.toBeNull()
    for (const below of [player(page), page.locator('.fig-playlist-footer')]) {
      // The footer is not there while the phone shows another pane.
      const other = (await below.isVisible()) ? await below.boundingBox() : null
      if (other) expect(box!.y + box!.height).toBeLessThanOrEqual(other.y)
    }
  }).toPass({ timeout: 3000 })
}

/** The saved and smart playlists. The phone reaches them from the collection. */
async function showPlaylists(page: Page) {
  const tab = page.getByRole('tab', { name: 'Playlists', exact: true })
  if (await tab.isVisible()) return tab.tap()
  await show(page, 'Collection')
  await page.getByRole('button', { name: 'Playlists', exact: true }).tap()
}

async function createProfile(page: Page, name: string) {
  await page.getByRole('textbox', { name: 'Name' }).fill(name)
  await page.getByRole('button', { name: 'Create profile' }).tap()
}

/** A new listener on a new device, whether or not others have used this server. */
async function arrive(page: Page, name: string) {
  await page.goto('/')
  const field = page.getByRole('textbox', { name: 'Name' })
  const another = page.getByRole('button', { name: 'New profile' })
  await expect(field.or(another)).toBeVisible()
  if (await another.isVisible()) await another.tap()
  await createProfile(page, name)
  await page.getByRole('button', { name: /^Just me/ }).tap()
}

async function switchProfile(page: Page, from: string) {
  await page.getByRole('button', { name: `Profile: ${from}` }).tap()
  await page.getByRole('menuitem', { name: 'Switch profile' }).tap()
}

async function openSettings(page: Page, profile: string) {
  await page.getByRole('button', { name: `Profile: ${profile}` }).tap()
  await page.getByRole('menuitem', { name: 'Settings' }).tap()
}

/** Makes the smart playlist of the short songs, and leaves the list of playlists in view. */
async function createSignals(page: Page, whileEditing?: () => Promise<void>) {
  await showPlaylists(page)
  await page.getByRole('button', { name: 'New smart playlist' }).tap()
  const editor = page.getByRole('dialog', { name: 'New smart playlist' })
  await editor.getByRole('textbox', { name: 'Name' }).fill('Signals')
  const add = editor.getByRole('button', { name: 'Add rule' })
  if ((await editor.getByRole('combobox', { name: 'Field of rule 1' }).count()) === 0) await add.tap()
  await editor.getByRole('combobox', { name: 'Field of rule 1' }).selectOption({ label: 'Genre' })
  await editor.getByRole('textbox', { name: 'Value' }).fill('Signal')
  await expect(editor).toContainText('20 tracks')
  await whileEditing?.()
  await editor.getByRole('button', { name: 'Save', exact: true }).tap()
  await expect(editor).toHaveCount(0)
}

async function playEndlessly(page: Page) {
  await page.getByRole('button', { name: 'Actions for Signals' }).tap()
  await page.getByRole('menuitem', { name: 'Play endlessly' }).tap()
  await expect(player(page)).toContainText(/Walk \d\d, Robin Reed/)
}

/** The number of rows, and the number of the row that plays, as the list shows them. */
async function counts(page: Page) {
  const footer = await page.locator('.fig-playlist-footer').innerText()
  const mark = current(page).locator('.fig-playlist-mark')
  return {
    rows: Number(/(\d+) tracks?/.exec(footer)?.[1]),
    playing: Number(await mark.innerText({ timeout: 1000 })),
  }
}

async function appendAlbum(page: Page) {
  await show(page, 'Collection')
  const tree = page.getByRole('list', { name: 'Collection tree' })
  // The first scan may still be running, and the tree shows what it finds by itself.
  await expect(tree.getByRole('button', { name: /^Jordan Vale/ })).toBeVisible({ timeout: 30_000 })
  for (const name of [/^Jordan Vale/, /^Low Tide/]) {
    const node = tree.getByRole('button', { name })
    if ((await node.getAttribute('aria-expanded')) === 'false') await node.tap()
  }
  await expect(tree).toContainText('Lantern')
  await tree.getByRole('button', { name: 'Append Low Tide' }).tap()
  await expectToastInTheClear(page, 'Appended 3 tracks')
  await show(page, 'Playlist')
  await expect(page.locator('.fig-playlist-footer')).toBeVisible()
  await expectToastInTheClear(page, 'Appended 3 tracks')
  await expect(rows(page)).toHaveText([/Harbor/, /Lantern/, /Meadow/])
}

/** Taps the short song in the playlist, and pauses it before it ends. */
async function playLantern(page: Page) {
  await rows(page).nth(1).getByText('Lantern').tap()
  await expectSong(page, 'Lantern')
  await press(page, 'Pause')
}

test('listen as two people', async ({ page, streams }) => {
  await test.step('create a profile', async () => {
    await page.goto('/')
    await createProfile(page, 'Alex')
    await page.getByRole('button', { name: /^Just me/ }).tap()
  })

  await test.step('wait for the scan, open an album, and append it', async () => {
    await appendAlbum(page)
  })

  await test.step('play, and see the position move', async () => {
    await press(page, 'Play')
    await expectSong(page, 'Harbor')
    await expectToMove(page)
    await expect(current(page)).toContainText('Harbor')
    // As it is, because every browser here can play an MP3.
    expect(streams[0]).toMatch(/\/original$/)
  })

  await test.step('go to the next song, which has never been played', async () => {
    await press(page, 'Next')
    await expectSong(page, 'Lantern')
    await press(page, 'Pause')
    await show(page, 'Context')
    await expect(nowPlaying(page)).toContainText('Lantern')
    await expect(nowPlaying(page)).toContainText('Not played yet')
    // Converted, because no browser is asked about AIFF.
    expect(streams.some((path) => path.endsWith('/aac-160'))).toBe(true)
  })

  await test.step('it ends, the next one follows, and the play is counted', async () => {
    await press(page, 'Play')
    await expectSong(page, 'Meadow')
    await expectToMove(page)
    await press(page, 'Pause')
    await show(page, 'Playlist')
    await playLantern(page)
    await show(page, 'Context')
    await expect(nowPlaying(page)).toContainText('Lantern')
    await expect(nowPlaying(page)).toContainText('Played 1 time')
  })

  await test.step('rate from the menu of a row, and by its stars where it shows them', async () => {
    await show(page, 'Playlist')
    const list = page.getByRole('region', { name: 'Playlist' })
    await list.getByRole('button', { name: 'Actions for Harbor' }).tap()
    // Large stars, 160 px in all: this is the first half of the fourth.
    const inMenu = page.getByRole('menu').getByRole('slider', { name: 'Rate' })
    await inMenu.tap({ position: { x: 104, y: 20 } })
    await expect(page.getByRole('menu')).toHaveCount(0)
    await list.getByRole('button', { name: 'Actions for Harbor' }).tap()
    await expect(inMenu).toHaveAttribute('aria-valuetext', '3.5 of 5 stars')
    await page.keyboard.press('Escape')
    const inRow = page.getByRole('slider', { name: 'Rating of Harbor' })
    if (await inRow.isVisible()) {
      await inRow.tap({ position: { x: 68, y: 20 } })
      await expect(inRow).toHaveAttribute('aria-valuetext', '5 of 5 stars')
    }
    await expectSong(page, 'Lantern')
  })

  await test.step('a reload brings the playlist back, paused', async () => {
    await page.reload()
    await expectSong(page, 'Lantern')
    await expect(player(page).getByRole('button', { name: 'Play', exact: true })).toBeVisible()
    await show(page, 'Playlist')
    await expect(rows(page)).toHaveText([/Harbor/, /Lantern/, /Meadow/])
    await expect(current(page)).toContainText('Lantern')
  })

  await test.step('a second person has an empty playlist and no plays', async () => {
    await switchProfile(page, 'Alex')
    await page.getByRole('button', { name: 'New profile' }).tap()
    await createProfile(page, 'Sam')
    await show(page, 'Playlist')
    await expect(page.getByText('The playlist is empty.')).toBeVisible()
    await show(page, 'Context')
    await expect(page.getByRole('heading', { name: 'Newest albums' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Recently played' })).toHaveCount(0)
    await appendAlbum(page)
    await playLantern(page)
    await show(page, 'Context')
    await expect(nowPlaying(page)).toContainText('Lantern')
    await expect(nowPlaying(page)).toContainText('Not played yet')
  })

  await test.step('the first person finds everything as it was', async () => {
    await switchProfile(page, 'Sam')
    await page.getByRole('button', { name: /^Alex/ }).tap()
    await expect(nowPlaying(page)).toContainText('Lantern')
    await expect(nowPlaying(page)).toContainText('Played 1 time')
    await show(page, 'Playlist')
    await expect(rows(page)).toHaveText([/Harbor/, /Lantern/, /Meadow/])
    await press(page, 'Play')
    await expectToMove(page)
  })
})

test('an endless playlist is topped up, and gives back the one before', async ({ page }) => {
  await arrive(page, 'Endless')
  await appendAlbum(page)
  await playLantern(page)
  await createSignals(page)
  await playEndlessly(page)
  await show(page, 'Playlist')
  const bar = page.getByRole('group', { name: 'Endless playlist' })
  await expect(bar).toContainText('Signals, endless')
  const footer = page.locator('.fig-playlist-footer')
  // The one playing and 15 that follow.
  await expect(footer).toContainText('16 tracks')

  // The songs end by themselves. Each one that follows adds a song, and the played ones stay, up
  // to five: 19 rows are three changes. A slow machine may look late, when there are 21.
  await expect(footer).toContainText(/(19|20|21) tracks/, { timeout: 60_000 })
  await press(page, 'Pause')
  // The fourth song or a later one plays, and 15 follow it once more.
  await expect(async () => {
    const { rows, playing } = await counts(page)
    expect(playing).toBeGreaterThanOrEqual(4)
    expect(rows).toBe(playing + 15)
  }).toPass()

  await bar.getByRole('button', { name: 'More for the endless playlist' }).tap()
  await page.getByRole('menuitem', { name: 'Go back' }).tap()
  await expect(bar).toHaveCount(0)
  await expect(rows(page)).toHaveText([/Harbor/, /Lantern/, /Meadow/])
  await expect(current(page)).toContainText('Lantern')
  await expectSong(page, 'Lantern')
})

/** A plain orange square, as a photo of a record sleeve would come from the device. */
async function orangeImage(page: Page) {
  const url = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 400
    const paint = canvas.getContext('2d')!
    paint.fillStyle = 'rgb(240, 130, 20)'
    paint.fillRect(0, 0, 400, 400)
    return canvas.toDataURL('image/png')
  })
  return { name: 'sleeve.png', mimeType: 'image/png', buffer: Buffer.from(url.split(',')[1]!, 'base64') }
}

/** The cover beside the song that plays is the orange one. */
async function expectOrangeCover(page: Page) {
  await show(page, 'Context')
  const image = nowPlaying(page).getByRole('button', { name: 'Show a larger cover' }).locator('img')
  const near = async () =>
    image.evaluate((element: HTMLImageElement) => {
      if (!element.complete || element.naturalWidth === 0) return 'not loaded'
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 1
      const paint = canvas.getContext('2d')!
      paint.drawImage(element, 0, 0, 1, 1)
      const [r, g, b] = paint.getImageData(0, 0, 1, 1).data
      // The server may save it in a format that shifts colors a little.
      const off = Math.abs(r! - 240) + Math.abs(g! - 130) + Math.abs(b! - 20)
      return off < 30 ? 'orange' : `rgb(${r}, ${g}, ${b})`
    })
  await expect.poll(near).toBe('orange')
}

test('an uploaded cover shows in the player, also after a reload', async ({ page }) => {
  await arrive(page, 'Covers')
  await createSignals(page)
  await playEndlessly(page)
  await press(page, 'Pause')
  // A normal playlist with one song of the album without a cover, so that it stays the one shown.
  await show(page, 'Playlist')
  await page.getByRole('button', { name: 'Stop adding' }).tap()
  await show(page, 'Context')
  await expect(nowPlaying(page)).toContainText('Short Walks')
  await expect(nowPlaying(page).getByRole('button', { name: 'Show a larger cover' })).toHaveCount(0)

  await nowPlaying(page).getByRole('button', { name: 'Actions for the song playing' }).tap()
  await page.getByRole('menuitem', { name: 'Change cover' }).tap()
  const covers = page.getByRole('dialog', { name: 'Covers' })
  await expect(covers).toContainText('No cover yet')
  await covers.getByLabel('Image to upload').setInputFiles(await orangeImage(page))
  await expect(covers).toContainText('Chosen by hand')
  await covers.getByRole('button', { name: 'Close covers' }).tap()
  await expectOrangeCover(page)

  await page.reload()
  await expect(player(page)).toContainText('Robin Reed')
  await expectOrangeCover(page)
})

/** Waits for the end of the first scan, so that every song can be picked. */
async function waitForScan(page: Page) {
  const done = async () => {
    const answer = await page.request.get('/api/library/status')
    const status = (await answer.json()) as { state: string; lastScan: { finishedAt: number } | null }
    return status.state === 'idle' && Boolean(status.lastScan?.finishedAt)
  }
  await expect.poll(done, { timeout: 30_000 }).toBe(true)
}

/** The playlist to start from: the three songs of one album, of the kind that is all Skiffle. */
async function appendTinCups(page: Page) {
  await show(page, 'Collection')
  const tree = page.getByRole('list', { name: 'Collection tree' })
  const artist = tree.getByRole('button', { name: /^Casey Lark/ })
  await expect(artist).toBeVisible()
  if ((await artist.getAttribute('aria-expanded')) === 'false') await artist.tap()
  await tree.getByRole('button', { name: 'Append Tin Cups' }).tap()
  await show(page, 'Playlist')
  await expect(rows(page)).toHaveText([/Cup 01/, /Cup 02/, /Cup 03/])
}

async function choosePlaylistAction(page: Page, name: string) {
  await page.getByRole('button', { name: 'More for the playlist' }).tap()
  await page.getByRole('menuitem', { name }).tap()
}

/** No part of the app suggests the switch that cannot be used on this server. */
async function expectNoArtistsLine(page: Page) {
  await expect(page.getByText(/For better picks/)).toHaveCount(0)
}

test('similar songs are added, explained, and followed endlessly', async ({ page }) => {
  await arrive(page, 'Similar')
  await waitForScan(page)
  await appendTinCups(page)
  const footer = page.locator('.fig-playlist-footer')
  const toast = page.locator('.fig-toast > div')

  await test.step('add similar songs, and undo', async () => {
    await choosePlaylistAction(page, 'Add similar songs')
    await expect(footer).toContainText('18 tracks')
    await expect(page.getByRole('toolbar', { name: 'Selected rows' })).toContainText('15 selected')
    await expectNoArtistsLine(page)
    await toast.filter({ hasText: 'Added 15 similar songs' }).getByRole('button', { name: 'Undo' }).tap()
    await expect(footer).toContainText('3 tracks')
    await expect(rows(page)).toHaveText([/Cup 01/, /Cup 02/, /Cup 03/])
    await expect(page.getByRole('toolbar', { name: 'Selected rows' })).toHaveCount(0)
  })

  const bar = page.getByRole('group', { name: 'Endless playlist' })
  await test.step('keep playing similar songs, all of the same kind', async () => {
    await choosePlaylistAction(page, 'Keep playing similar songs')
    await expect(bar).toContainText('Similar songs, endless')
    // Nothing plays yet, so all 15 are still to come: the three and 12 more.
    await expect(footer).toContainText('15 tracks')
    await expectNoArtistsLine(page)
    // The filter also matches the genre, and counts the rows that are out of view.
    const filter = page.getByRole('searchbox', { name: 'Filter the playlist' })
    await filter.fill('Skiffle')
    await expect(page.getByText('15 of 15 tracks shown.')).toBeVisible()
    await filter.fill('')
  })

  await test.step('keep playing through three song changes', async () => {
    // The message stays clear of the player, and has gone by the time the songs have.
    await press(page, 'Play')
    // One song is added as soon as the first plays, and one at each change: 19 rows are three
    // changes. A slow machine may look late, when there are 21.
    await expect(footer).toContainText(/(19|20|21) tracks/, { timeout: 60_000 })
    await press(page, 'Pause')
    // A picked song plays by now, and 15 follow it.
    await expect(current(page)).toContainText(/Rag \d\d/)
    await expect(async () => {
      const { rows, playing } = await counts(page)
      expect(playing).toBeGreaterThanOrEqual(4)
      expect(rows).toBe(playing + 15)
    }).toPass()
  })

  await test.step('read why a song was picked', async () => {
    // A message would lie over the menu on the phone.
    await expect(toast).toHaveCount(0)
    const why = page.getByRole('menuitem', { name: 'Why this song?' })
    await rows(page).getByRole('button', { name: 'Actions for Cup 03' }).tap()
    await expect(page.getByRole('menuitem', { name: 'Remove' })).toBeVisible()
    await expect(why).toHaveCount(0) // It was not picked.
    await page.keyboard.press('Escape')
    const playing = rows(page).filter({ has: page.locator('[aria-current="true"]') })
    await playing.getByRole('button', { name: /^Actions for Rag/ }).tap()
    await why.tap()
    const sheet = page.getByRole('dialog', { name: 'Why this song?' })
    await expect(sheet.getByRole('listitem')).toHaveText([
      'Another song by Casey Lark.',
      'From the same years.',
    ])
    await expectReadable(page, 'why this song', sheet)
    await sheet.getByRole('button', { name: 'Close' }).tap()
    await expect(sheet).toHaveCount(0)
  })

  await test.step('go back to the three songs', async () => {
    await bar.getByRole('button', { name: 'More for the endless playlist' }).tap()
    await page.getByRole('menuitem', { name: 'Go back' }).tap()
    await expect(bar).toHaveCount(0)
    await expect(rows(page)).toHaveText([/Cup 01/, /Cup 02/, /Cup 03/])
  })

  await test.step('the switch for similar artists says why it is off', async () => {
    await openSettings(page, 'Similar')
    const settings = page.getByRole('dialog', { name: 'Settings' })
    const group = settings.getByRole('group', { name: 'Similar songs' })
    const box = group.getByRole('checkbox', { name: 'Use similar artists from ListenBrainz' })
    await expect(box).toBeDisabled()
    await expect(box).not.toBeChecked()
    await expect(box).toHaveAccessibleDescription(/Online lookups are turned off on this server/)
    await expectReadable(page, 'the switch for similar artists', group)
  })
})

test('text is readable in both themes', async ({ page }) => {
  await page.goto('/')
  const gate = page.getByRole('dialog')
  const field = page.getByRole('textbox', { name: 'Name' })
  await expect(field.or(page.getByRole('button', { name: 'New profile' }))).toBeVisible()
  await expectReadable(page, 'who is listening', gate)
  await arrive(page, 'Colors')

  await appendAlbum(page)
  await expectReadable(page, 'playlist, with a message')
  await playLantern(page)
  await expectReadable(page, 'playlist, with a current row')
  await show(page, 'Collection')
  await expectReadable(page, 'collection')

  await show(page, 'Context')
  await expect(nowPlaying(page)).toContainText('Lantern')
  await expectReadable(page, 'context, music')
  for (const name of ['Lyrics', 'Wiki']) {
    await page.getByRole('tab', { name, exact: true }).tap()
    const panel = page.getByRole('tabpanel', { name, exact: true })
    await expect(panel).toContainText(/\w{4}/)
    await expect(panel.getByText(/^Loading/)).toHaveCount(0)
    await expectReadable(page, `context, ${name}`)
  }

  await createSignals(page, () =>
    expectReadable(page, 'smart playlist editor', page.getByRole('dialog')),
  )
  await expectReadable(page, 'playlists')
  await page.getByRole('button', { name: 'Actions for Signals' }).tap()
  await expectReadable(page, 'open menu', page.getByRole('menu'))
  await page.keyboard.press('Escape')

  await playEndlessly(page)
  await show(page, 'Playlist')
  await press(page, 'Next')
  await expect(page.locator('.fig-dynamic-played')).not.toHaveCount(0)
  await press(page, 'Pause')
  await expectReadable(page, 'endless playlist, with a played row')

  await openSettings(page, 'Colors')
  const settings = page.getByRole('dialog', { name: 'Settings' })
  await expect(settings).toContainText('Streaming quality')
  await expect(settings.getByText(/^Loading/)).toHaveCount(0)
  await expectReadable(page, 'settings', settings)
  await settings.getByRole('button', { name: 'Close settings' }).tap()

  await show(page, 'Context')
  await page.getByRole('tab', { name: 'Music', exact: true }).tap()
  await nowPlaying(page).getByRole('button', { name: 'Actions for the song playing' }).tap()
  await page.getByRole('menuitem', { name: 'Change cover' }).tap()
  const covers = page.getByRole('dialog', { name: 'Covers' })
  await expect(covers.getByRole('button', { name: 'Upload', exact: true })).toBeVisible()
  await expect(covers.getByText(/^(Loading|Searching…)/)).toHaveCount(0)
  await expectReadable(page, 'covers, an album', covers)
  const back = covers.getByRole('button', { name: 'Back to albums' })
  if (await back.isVisible()) await back.tap()
  await covers.getByRole('checkbox', { name: 'Show all albums' }).check()
  await expect(covers.getByRole('list', { name: 'Albums' })).toContainText('Low Tide')
  await expectReadable(page, 'covers, the list', covers)
})

// The whole app in a real browser, against the real server and generated songs (see SMOKE in
// scripts/make_fixtures.py). It does not replace the test on a real iPad.
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { fileURLToPath } from 'node:url'
import { expect, test as base, type ConsoleMessage, type Page } from '@playwright/test'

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
 * The one console error that is allowed. A song without a cover is answered with 404, by design,
 * and the page then shows an empty square. Browsers log each 404, and no page can prevent it.
 */
const isMissingCover = (message: ConsoleMessage) =>
  /^Failed to load resource:.* 404 /.test(message.text()) &&
  /\/api\/covers\/\d+\?size=\d+$/.test(message.location().url)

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
        if (message.type() !== 'error' || isMissingCover(message)) return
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

async function createProfile(page: Page, name: string) {
  await page.getByRole('textbox', { name: 'Name' }).fill(name)
  await page.getByRole('button', { name: 'Create profile' }).tap()
}

async function switchProfile(page: Page, from: string) {
  await page.getByRole('button', { name: `Profile: ${from}` }).tap()
  await page.getByRole('menuitem', { name: 'Switch profile' }).tap()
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

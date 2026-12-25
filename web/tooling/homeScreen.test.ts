// @vitest-environment node
import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { build, type Rolldown } from 'vite'
import { expect, test } from 'vitest'

const path = (name: string) => fileURLToPath(new URL(`../${name}`, import.meta.url))

test('the built page names files that exist', { timeout: 60_000 }, async () => {
  const result = (await build({
    root: path('.'),
    configFile: path('vite.config.ts'),
    logLevel: 'silent',
    build: { write: false },
  })) as Rolldown.RolldownOutput
  const files = new Set(result.output.map((file) => file.fileName))
  const page = result.output.find((file) => file.fileName === 'index.html')
  const html = String(page?.type === 'asset' ? page.source : '')
  const named = [...html.matchAll(/(?:href|src)="\/([^"]+)"/g)].map((match) => match[1]!)
  expect(named).toEqual(
    expect.arrayContaining(['manifest.webmanifest', 'icon.svg', 'apple-touch-icon.png']),
  )
  for (const name of named) expect(files.has(name) || existsSync(path(`public/${name}`))).toBe(true)
  const manifest = JSON.parse(readFileSync(path('public/manifest.webmanifest'), 'utf8')) as {
    icons: { src: string }[]
  }
  for (const icon of manifest.icons) expect(existsSync(path(`public/${icon.src}`))).toBe(true)
})

// A screen that covers the whole window keeps clear of a notch and of rounded corners.
test.each([
  ['theme.css', '.fig-app', ['top', 'right', 'left']],
  ['theme.css', '.fig-nav', ['bottom']],
  ['theme.css', '.fig-toast', ['bottom']],
  ['profiles/profiles.css', '.fig-profiles-gate', ['top', 'right', 'bottom', 'left']],
  ['settings/settings.css', '.fig-settings-screen', ['top', 'right', 'bottom', 'left']],
  ['covers/covers.css', '.fig-covers-screen', ['top', 'right', 'bottom', 'left']],
  ['playlists/playlists.css', '.fig-playlists-editor-full', ['top', 'right', 'bottom', 'left']],
  ['context/music/MusicTab.css', '.fig-music-overlay', ['top', 'right', 'bottom', 'left']],
  ['playlist/similar.css', '.fig-similar-behind', ['top', 'right', 'bottom', 'left']],
])('%s %s keeps clear of the screen edges', (file, selector, sides) => {
  const css = readFileSync(path(`src/${file}`), 'utf8')
  const rules = [...css.matchAll(/(?:^|\n)[ \t]*([^\n{}]+) \{([^{}]*)\}/g)]
    .filter((rule) => rule[1] === selector)
    .map((rule) => rule[2])
    .join()
  for (const side of sides) expect(rules).toContain(`env(safe-area-inset-${side}, 0px)`)
})

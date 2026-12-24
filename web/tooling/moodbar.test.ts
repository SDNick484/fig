// @vitest-environment node
import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'

const css = readFileSync(new URL('../src/moodbar/moodbar.css', import.meta.url), 'utf8')
const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^}]*)\}/g)].map(
  (match) => ({ selector: match[1]!.trim(), body: match[2]! }),
)

test('the seek bar is a large target, and only it stops the page from scrolling', () => {
  const noScroll = rules.filter((rule) => rule.body.includes('touch-action: none'))
  expect(noScroll.map((rule) => rule.selector)).toEqual(['.fig-moodbar-seek'])
  const height = /\n {2}height: (\d+)px;/.exec(noScroll[0]!.body)?.[1]
  expect(Number(height)).toBeGreaterThanOrEqual(40)
})

test('the bar is plain blue until the colors are painted over it', () => {
  const canvas = rules.find((rule) => rule.selector === '.fig-moodbar-seek canvas')
  expect(canvas?.body).toContain('background: var(--bar);')
})

// The contrast of text as it is drawn: the computed color of each visible text against what is
// really behind it, with transparency, in both themes (spec 3).
import { expect, type Locator, type Page } from '@playwright/test'

/** WCAG AA for text of any size. */
const LEAST = 4.5

/** Runs in the page. It can use nothing from outside itself. */
function measure(root: Element, least: number) {
  type Color = [number, number, number, number]

  const colors = (css: string): Color[] => {
    // Only rgb() is understood. Another notation must not pass as "nothing there".
    if (/\b(color|color-mix|lab|lch|oklab|oklch)\(/.test(css)) throw new Error(`cannot read ${css}`)
    return [...css.matchAll(/rgba?\(([^)]*)\)/g)].map((found) => {
      const [r, g, b, a = 1] = found[1]!.split(/[\s,/]+/).map(Number)
      return [r!, g!, b!, a]
    })
  }
  const over = (top: Color, bottom: Color): Color => {
    const a = top[3] + bottom[3] * (1 - top[3])
    const mix = (i: 0 | 1 | 2) =>
      a === 0 ? 0 : (top[i] * top[3] + bottom[i] * bottom[3] * (1 - top[3])) / a
    return [mix(0), mix(1), mix(2), a]
  }
  const luminance = ([r, g, b]: Color) => {
    const [x, y, z] = [r, g, b].map((part) => {
      const value = part / 255
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * x! + 0.7152 * y! + 0.0722 * z!
  }

  /** The lowest contrast of a text in this color, in this element. */
  const ratio = (element: Element, color: Color) => {
    // The text and what is around it, painted from the element outwards. A gradient gives one
    // of each for each of its colors.
    let drawn: { text: Color; behind: Color }[] = [{ text: color, behind: [0, 0, 0, 0] }]
    for (let node: Element | null = element; node; node = node.parentElement) {
      const style = getComputedStyle(node)
      const fill = colors(style.backgroundColor)[0]!
      const stops = colors(style.backgroundImage).map((stop) => over(stop, fill))
      const opacity = Number(style.opacity)
      const faded = ([r, g, b, a]: Color): Color => [r, g, b, a * opacity]
      drawn = drawn.flatMap(({ text, behind }) =>
        (stops.length > 0 ? stops : [fill]).map((back) => ({
          text: faded(over(text, back)),
          behind: faded(over(behind, back)),
        })),
      )
    }
    const white: Color = [255, 255, 255, 1]
    return Math.min(
      ...drawn.map(({ text, behind }) => {
        const [high, low] = [over(text, white), over(behind, white)]
          .map(luminance)
          .sort((a, b) => b - a)
        return (high! + 0.05) / (low! + 0.05)
      }),
    )
  }

  const texts: { element: Element; text: string; pseudo?: string }[] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const element = node.parentElement!
    const text = node.textContent!.trim()
    // An option is drawn as part of its select, below.
    if (!text || element.closest('option, select, textarea, style, script')) continue
    const range = document.createRange()
    range.selectNodeContents(node)
    const box = range.getBoundingClientRect()
    if (box.width > 1 && box.height > 1) texts.push({ element, text })
  }
  for (const element of root.querySelectorAll('input, select, textarea')) {
    if (element instanceof HTMLSelectElement) {
      texts.push({ element, text: element.selectedOptions[0]?.label ?? '' })
    } else {
      const field = element as HTMLInputElement
      if (['checkbox', 'radio', 'range', 'file', 'hidden'].includes(field.type)) continue
      if (field.value) texts.push({ element, text: field.value })
      else if (field.placeholder) {
        texts.push({ element, text: field.placeholder, pseudo: '::placeholder' })
      }
    }
  }

  const failures: string[] = []
  let checked = 0
  for (const { element, text, pseudo } of texts) {
    if (element.closest(':disabled, [aria-disabled="true"], .fig-visually-hidden')) continue
    if (!element.checkVisibility({ visibilityProperty: true })) continue
    checked++
    const color = colors(getComputedStyle(element, pseudo).color)[0]!
    const found = ratio(element, color)
    if (found < least) {
      const where = `${element.tagName.toLowerCase()}.${element.getAttribute('class') ?? ''}`
      failures.push(`${found.toFixed(2)} to 1: "${text.slice(0, 40)}" in ${where}`)
    }
  }
  return { checked, failures }
}

/**
 * Checks every visible text under `root`, in both themes, and leaves the page light. A failure
 * is kept and the test goes on, so that one run names them all.
 */
export async function expectReadable(page: Page, what: string, root?: Locator) {
  for (const theme of ['dark', 'light'] as const) {
    await page.emulateMedia({ colorScheme: theme })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const { checked, failures } = await (root ?? page.locator('body')).evaluate(measure, LEAST)
    expect.soft(checked, `${what}, ${theme}: texts found`).toBeGreaterThan(0)
    expect.soft(failures, `${what}, ${theme}`).toEqual([])
  }
}

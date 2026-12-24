import type { ComponentType } from 'preact'
import { describe, expect, test } from 'vitest'
import { contextTabs } from './context/registry'
import { inOrder, type PaneTab } from './paneTab'
import { sidebarTabs } from './sidebar/registry'

const component: ComponentType = () => null

describe.each([
  ['sidebar', sidebarTabs],
  ['context', contextTabs],
])('the %s registry', (_name, tabs) => {
  test('has tabs with distinct ids and orders', () => {
    const all = tabs()
    expect(new Set(all.map((tab) => tab.id)).size).toBe(all.length)
    expect(new Set(all.map((tab) => tab.order)).size).toBe(all.length)
  })
})

test('tabs are ordered by number, not by the order of the lines', () => {
  const tab = (id: string, order: number): PaneTab => ({ id, label: id, order, component })
  expect(inOrder([tab('b', 20), tab('a', 10)]).map((t) => t.id)).toEqual(['a', 'b'])
})

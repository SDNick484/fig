import type { ComponentType } from 'preact'

/** One tab of the sidebar or of the context pane. Tabs are shown from the lowest order up. */
export interface PaneTab {
  id: string
  label: string
  order: number
  component: ComponentType
  /** While this answers true, the tab is left out. It may read signals. */
  hidden?: () => boolean
}

export function inOrder(tabs: readonly PaneTab[]): PaneTab[] {
  return tabs.filter((tab) => !tab.hidden?.()).sort((a, b) => a.order - b.order)
}

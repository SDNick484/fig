import type { ComponentType } from 'preact'

/** One tab of the sidebar or of the context pane. Tabs are shown from the lowest order up. */
export interface PaneTab {
  id: string
  label: string
  order: number
  component: ComponentType
}

export function inOrder(tabs: readonly PaneTab[]): PaneTab[] {
  return [...tabs].sort((a, b) => a.order - b.order)
}

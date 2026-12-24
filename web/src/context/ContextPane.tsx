import { signal } from '@preact/signals'
import type { PaneTab } from '../paneTab'
import { TabPanels, TabStrip } from '../ui/TabStrip'
import { contextTabs } from './registry'

/** The chosen sub-tab, or null for the first. It outlives the pane. */
export const contextSubtab = signal<string | null>(null)

/**
 * The Context tab of the sidebar, with the tabs of the context registry inside.
 *
 * Only the chosen sub-tab is mounted. It stays mounted when the song changes (it
 * reads nowPlaying itself), so what it holds then survives. What has to survive a
 * change of sub-tab belongs in a signal of its own module.
 */
export function ContextPane() {
  const tabs = contextTabs()
  const selected = (tabs.find((tab) => tab.id === contextSubtab.value) ?? tabs[0])?.id
  if (selected === undefined) {
    return (
      <div class="fig-pane fig-context">
        <p class="fig-empty">Nothing here yet.</p>
      </div>
    )
  }
  return (
    <div class="fig-pane fig-context">
      <TabStrip
        label="Context"
        idBase="context"
        tabs={tabs}
        selected={selected}
        onSelect={(id) => (contextSubtab.value = id)}
      />
      <TabPanels
        idBase="context"
        ids={tabs.map((tab) => tab.id)}
        selected={selected}
        render={(id) => {
          const Shown = tabs.find((tab) => tab.id === id)!.component
          return <Shown />
        }}
      />
    </div>
  )
}

export const contextTab: PaneTab = { id: 'context', label: 'Context', order: 10, component: ContextPane }

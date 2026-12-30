import { useEffect } from 'preact/hooks'
import { watchStations } from '../radio/watch'
import { sidebarTabs } from '../sidebar/registry'
import { PlaylistPane } from '../slots/PlaylistPane'
import { persistedSignal } from '../storage'
import { TabPanels, TabStrip } from '../ui/TabStrip'
import { layoutKind, showPane, visiblePane, type PaneId } from './panes'
import { Splitter } from './Splitter'

const MIN = 280
const MAX = 560
const MEDIUM = 300

/** The dragged width, which only the wide layout uses. */
export const sidebarWidth = persistedSignal('fig.sidebarWidth', 370, (value) =>
  typeof value === 'number' && value >= MIN && value <= MAX ? value : undefined,
)

/** 600 px and wider: the tab strip, the sidebar, and the playlist. */
export function Wide() {
  const tabs = sidebarTabs()
  const selected = tabs.find((tab) => tab.id === visiblePane.value)?.id ?? tabs[0]?.id ?? ''
  const wide = layoutKind.value === 'wide'
  useEffect(watchStations, [])
  return (
    <div class="fig-work">
      <TabStrip
        class="fig-rail"
        label="Sidebar"
        idBase="side"
        orientation="vertical"
        tabs={tabs}
        selected={selected}
        onSelect={(id) => showPane(id as PaneId)}
      />
      <div
        class="fig-sidebar"
        data-testid="sidebar"
        style={{ width: `${wide ? sidebarWidth.value : MEDIUM}px` }}
      >
        <TabPanels
          idBase="side"
          ids={tabs.map((tab) => tab.id)}
          selected={selected}
          keepMounted
          render={(id) => {
            const Shown = tabs.find((tab) => tab.id === id)!.component
            return <Shown />
          }}
        />
      </div>
      {wide && (
        <Splitter
          label="Sidebar width"
          width={sidebarWidth.value}
          min={MIN}
          max={MAX}
          onResize={(width) => (sidebarWidth.value = width)}
        />
      )}
      <main class="fig-main">
        <PlaylistPane />
      </main>
    </div>
  )
}

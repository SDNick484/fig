import { useEffect, useRef } from 'preact/hooks'
import { watchStations } from '../radio/watch'
import { sidebarTabs } from '../sidebar/registry'
import { PlaylistPane } from '../slots/PlaylistPane'
import { ProfileSwitch } from '../slots/ProfileSwitch'
import { TabPanels, TabStrip } from '../ui/TabStrip'
import { showPane, visiblePane, type PaneId } from './panes'

const BAR: { id: PaneId; label: string }[] = [
  { id: 'context', label: 'Context' },
  { id: 'collection', label: 'Collection' },
  { id: 'playlist', label: 'Playlist' },
]

// The saved playlists and the radio are opened from the Collection pane, so they count as part of it.
const UNDER_COLLECTION = { playlists: 'Playlists', radio: 'Radio' } as const
type Under = keyof typeof UNDER_COLLECTION
const under = (id: PaneId): id is Under => id in UNDER_COLLECTION
const selected = (): PaneId => (under(visiblePane.value) ? 'collection' : visiblePane.value)

function SidebarPane({ id }: { id: PaneId }) {
  const Shown = sidebarTabs().find((tab) => tab.id === id)?.component
  return Shown ? <Shown /> : <p class="fig-empty">Nothing here yet.</p>
}

// Each stays mounted once it was opened, so that going there and back loses nothing.
function CollectionPanes() {
  const shown = visiblePane.value
  const opened = useRef(new Set<Under>())
  if (under(shown)) opened.current.add(shown)
  return (
    <>
      <div class="fig-panel" hidden={under(shown)}>
        <SidebarPane id="collection" />
      </div>
      {(Object.keys(UNDER_COLLECTION) as Under[])
        .filter((id) => opened.current.has(id))
        .map((id) => (
          <div key={id} class="fig-panel" hidden={shown !== id}>
            <SidebarPane id={id} />
          </div>
        ))}
    </>
  )
}

function Pane({ id }: { id: PaneId }) {
  if (id === 'playlist') return <PlaylistPane />
  if (id === 'collection') return <CollectionPanes />
  return <SidebarPane id={id} />
}

/** Under 600 px: one pane at a time. PhoneBar goes below the player. */
export function Phone() {
  const shown = visiblePane.value
  const title = under(shown) ? UNDER_COLLECTION[shown] : BAR.find((pane) => pane.id === shown)!.label
  useEffect(watchStations, [])
  return (
    <div class="fig-pane" style={{ flex: 1 }}>
      <header class="fig-pane-header">
        <h2>{title}</h2>
        <ProfileSwitch />
      </header>
      <main class="fig-scroll">
        <TabPanels
          idBase="pane"
          ids={BAR.map((pane) => pane.id)}
          selected={selected()}
          keepMounted
          render={(id) => <Pane id={id as PaneId} />}
        />
      </main>
    </div>
  )
}

export function PhoneBar() {
  return (
    <TabStrip
      class="fig-nav"
      label="Panes"
      idBase="pane"
      tabs={BAR}
      selected={selected()}
      onSelect={(id) => showPane(id as PaneId)}
    />
  )
}

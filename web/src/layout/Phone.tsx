import { useRef } from 'preact/hooks'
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

// The saved playlists are opened from the Collection pane, so they count as part of it.
const selected = (): PaneId =>
  visiblePane.value === 'playlists' ? 'collection' : visiblePane.value

function SidebarPane({ id }: { id: PaneId }) {
  const Shown = sidebarTabs().find((tab) => tab.id === id)?.component
  return Shown ? <Shown /> : <p class="fig-empty">Nothing here yet.</p>
}

// Both stay mounted, so that going to the playlists and back loses nothing.
function CollectionPanes() {
  const playlists = visiblePane.value === 'playlists'
  const opened = useRef(false)
  opened.current ||= playlists
  return (
    <>
      <div class="fig-panel" hidden={playlists}>
        <SidebarPane id="collection" />
      </div>
      {opened.current && (
        <div class="fig-panel" hidden={!playlists}>
          <SidebarPane id="playlists" />
        </div>
      )}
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
  const title = shown === 'playlists' ? 'Playlists' : BAR.find((pane) => pane.id === shown)!.label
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

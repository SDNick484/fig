// One line per tab, appended at the end: import { x } from '../y'; tabs.push(x). Orders: 10, 20, 30, 40.
// The layouts know these ids: 'context', 'collection', 'playlists', and 'radio' (see layout/panes.ts).
import { inOrder, type PaneTab } from '../paneTab'

const tabs: PaneTab[] = []
export const sidebarTabs = (): PaneTab[] => inOrder(tabs)
import { contextTab } from '../context/ContextPane'; tabs.push(contextTab)
import { collectionTab } from '../collection/CollectionPane'; tabs.push(collectionTab)
import { playlistsTab } from '../playlists/PlaylistsPane'; tabs.push(playlistsTab)
import { radioTab } from '../radio/RadioPane'; tabs.push(radioTab)

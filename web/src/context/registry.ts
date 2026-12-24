// One line per tab, appended at the end: import { x } from '../y'; tabs.push(x). Orders: 10, 20, 30.
import { inOrder, type PaneTab } from '../paneTab'

const tabs: PaneTab[] = []
export const contextTabs = (): PaneTab[] => inOrder(tabs)
import { musicTab } from './music/MusicTab'; tabs.push(musicTab)

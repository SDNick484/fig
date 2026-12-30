import { signal } from '@preact/signals'

/** 'playlist' is the working playlist, which is a pane of its own on the phone only. */
export type PaneId = 'context' | 'collection' | 'playlists' | 'radio' | 'playlist'

/**
 * The pane in view. On the phone it is the whole screen; wider, it is the tab of
 * the sidebar. So showPane('playlists') opens the saved playlists in both, which
 * is what the button in the Collection pane's header does.
 */
export const visiblePane = signal<PaneId>('context')

export function showPane(id: PaneId): void {
  visiblePane.value = id
}

/** 'phone' is under 600 px, 'wide' is 1000 px and more, and 'medium' is between. */
export type LayoutKind = 'phone' | 'medium' | 'wide'

export function layoutFor(width: number): LayoutKind {
  if (width < 600) return 'phone'
  return width < 1000 ? 'medium' : 'wide'
}

/** Follows the window. App keeps it current. */
export const layoutKind = signal<LayoutKind>(layoutFor(window.innerWidth))

/** Whether the settings screen is open. */
export const settingsOpen = signal(false)

/** The Covers screen: open while not null, at the album of `trackId` when it has one. */
export const coversOpen = signal<{ trackId?: number } | null>(null)

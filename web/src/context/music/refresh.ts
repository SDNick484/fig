import { signal } from '@preact/signals'

/**
 * Bumped when the server's statistics have changed, such as after a play is
 * accepted. The Music tab then fetches its numbers again.
 */
export const statsChanged = signal(0)

export function bumpStats(): void {
  statsChanged.value = statsChanged.peek() + 1
}

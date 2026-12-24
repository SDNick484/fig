import { profileId, ApiError } from '../../api/client'
import { commands } from '../../player/commands'
import { AddActions, type Action } from '../../ui/AddActions'
import type { MenuItem } from '../../ui/Menu'
import { showToast } from '../../ui/Toast'

export type Ids = () => number[] | Promise<number[]>

export async function run(command: Action, ids: Ids): Promise<void> {
  const profile = profileId.value
  try {
    let found = ids()
    // Ids already at hand are sent within the tap, which browsers want for playing.
    if (!Array.isArray(found)) found = await found
    if (profileId.value !== profile) return
    if (found.length) commands.current[command](found)
    else showToast('There are no songs to add')
  } catch (error) {
    showToast(error instanceof ApiError ? error.message : 'Something went wrong')
  }
}

/** The plus button and the menu that every track and album has. */
export function Actions({ name, ids, more }: { name: string; ids: Ids; more?: readonly MenuItem[] }) {
  return (
    <span class="fig-music-actions">
      <AddActions
        name={name}
        menuLabel={`Actions for ${name}`}
        onAction={(action) => void run(action, ids)}
        more={more}
      />
    </span>
  )
}

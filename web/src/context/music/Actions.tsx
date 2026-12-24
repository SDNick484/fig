import { profileId, ApiError } from '../../api/client'
import { commands } from '../../player/commands'
import { PlusIcon } from '../../ui/icons'
import { Menu } from '../../ui/Menu'
import { showToast } from '../../ui/Toast'

type Command = 'append' | 'queue' | 'playNow' | 'replace'

const ACTIONS: [string, Command][] = [
  ['Append', 'append'],
  ['Queue', 'queue'],
  ['Play now', 'playNow'],
  ['Replace playlist', 'replace'],
]

export type Ids = () => number[] | Promise<number[]>

export async function run(command: Command, ids: Ids): Promise<void> {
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
export function Actions({ name, ids }: { name: string; ids: Ids }) {
  return (
    <span class="fig-music-actions">
      <button
        type="button"
        class="fig-icon-button"
        aria-label={`Append ${name}`}
        onClick={() => void run('append', ids)}
        onDblClick={(event) => event.stopPropagation()}
      >
        <PlusIcon />
      </button>
      <Menu
        label={`Actions for ${name}`}
        items={ACTIONS.map(([label, command]) => ({
          label,
          onSelect: () => void run(command, ids),
        }))}
      />
    </span>
  )
}

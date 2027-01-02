// The plus button and the menu that add music to the working playlist.
import { PlusIcon } from './icons'
import { Menu, type MenuItem } from './Menu'

export type Action = 'append' | 'playNext' | 'queue' | 'playNow' | 'replace'

const ACTIONS: readonly [Action, string][] = [
  ['append', 'Append'],
  ['playNext', 'Play next'],
  ['queue', 'Queue'],
  ['playNow', 'Play now'],
  ['replace', 'Replace playlist'],
]

export interface AddActionsProps {
  /** What is added, as the plus button names it. */
  name: string
  /** The accessible name of the menu. */
  menuLabel: string
  onAction: (action: Action) => void
  /** Of the plus button, for rows that keep one tab stop. */
  tabIndex?: number
  /** Further entries of the menu, after the five. */
  more?: readonly MenuItem[]
}

export function AddActions({ name, menuLabel, onAction, tabIndex, more = [] }: AddActionsProps) {
  return (
    <>
      <button
        type="button"
        class="fig-icon-button"
        aria-label={`Append ${name}`}
        tabIndex={tabIndex}
        onClick={() => onAction('append')}
        // Two quick taps add twice, and do not also count as a double-click on the row.
        onDblClick={(event) => event.stopPropagation()}
      >
        <PlusIcon />
      </button>
      <Menu
        label={menuLabel}
        items={[
          ...ACTIONS.map(([action, label]) => ({ label, onSelect: () => onAction(action) })),
          ...more,
        ]}
      />
    </>
  )
}

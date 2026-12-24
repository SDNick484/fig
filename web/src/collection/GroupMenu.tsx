import { useState } from 'preact/hooks'
import { Menu } from '../ui/Menu'
import { grouping, GROUPS, setGrouping, type Group } from './store'

const PRESETS: readonly (readonly Group[])[] = [
  ['artist', 'album'],
  ['albumArtist', 'album'],
  ['genre', 'artist', 'album'],
  ['year', 'album'],
]

const name = (group: readonly Group[]) => group.map((one) => GROUPS[one]).join(' / ')

const names = Object.keys(GROUPS) as Group[]

/** The grouping with level `at` changed. A level chosen twice stays only where it was chosen last. */
function change(group: readonly Group[], at: number, to: Group | ''): Group[] {
  if (to === '') return group.filter((_, index) => index !== at)
  const next = [...group]
  next[at] = to
  return next.filter((one, index) => index === at || one !== to)
}

export function GroupMenu() {
  const [custom, setCustom] = useState(false)
  const group = grouping.value
  const levels = Math.min(3, group.length + 1)

  return (
    <>
      <Menu
        label="Group by"
        class="fig-button fig-collection-group"
        items={[
          ...PRESETS.map((preset) => ({
            label: name(preset),
            onSelect: () => {
              setCustom(false)
              setGrouping(preset)
            },
          })),
          { label: 'Custom…', onSelect: () => setCustom(true) },
        ]}
      >
        <span class="fig-collection-label">Group by {name(group)}</span>
      </Menu>
      {custom && (
        <fieldset class="fig-collection-custom">
          <legend>Custom grouping</legend>
          {Array.from({ length: levels }, (_, at) => (
            <select
              key={at}
              aria-label={`Level ${at + 1}`}
              value={group[at] ?? ''}
              onChange={(event) =>
                setGrouping(change(group, at, event.currentTarget.value as Group | ''))
              }
            >
              {at > 0 && <option value="">None</option>}
              {names.map((one) => (
                <option key={one} value={one}>
                  {GROUPS[one]}
                </option>
              ))}
            </select>
          ))}
          <button type="button" class="fig-button" onClick={() => setCustom(false)}>
            Done
          </button>
        </fieldset>
      )}
    </>
  )
}

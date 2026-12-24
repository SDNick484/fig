import { useEffect, useRef, useState } from 'preact/hooks'
import { CloseIcon } from '../ui/icons'
import { clearFilter, filterText, setFilter } from './store'

const EXAMPLES = [
  ['river night', 'both words'],
  ['"long way home"', 'the words in this order'],
  ['artist:sam OR artist:jordan', 'either of the two'],
  ['rock -live', 'rock, but nothing with live'],
  ['year:>=1990 rating:>3', 'from 1990 on, above three stars'],
] as const

export function FilterBar() {
  const [help, setHelp] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const popover = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (help) popover.current?.focus()
  }, [help])

  const closeHelp = () => {
    setHelp(false)
    button.current?.focus()
  }

  return (
    <div class="fig-collection-filter">
      <input
        ref={input}
        type="text"
        inputMode="search"
        enterKeyHint="search"
        autocapitalize="off"
        autocomplete="off"
        autocorrect="off"
        spellcheck={false}
        aria-label="Filter collection"
        placeholder="Filter"
        value={filterText.value}
        onInput={(event) => setFilter(event.currentTarget.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') clearFilter()
        }}
      />
      {filterText.value && (
        <button
          type="button"
          class="fig-icon-button"
          aria-label="Clear filter"
          onClick={() => {
            clearFilter()
            input.current?.focus()
          }}
        >
          <CloseIcon />
        </button>
      )}
      <button
        ref={button}
        type="button"
        class="fig-icon-button"
        aria-label="Filter help"
        aria-expanded={help}
        onClick={() => setHelp(!help)}
      >
        ?
      </button>
      {help && (
        <>
          <div class="fig-menu-backdrop" onClick={closeHelp} />
          <div
            ref={popover}
            class="fig-collection-help"
            role="dialog"
            aria-label="Filter examples"
            tabIndex={-1}
            onKeyDown={(event) => {
              if (event.key === 'Escape') closeHelp()
            }}
          >
            <dl>
              {EXAMPLES.map(([example, meaning]) => (
                <div key={example}>
                  <dt>
                    <code>{example}</code>
                  </dt>
                  <dd>{meaning}</dd>
                </div>
              ))}
            </dl>
          </div>
        </>
      )}
    </div>
  )
}

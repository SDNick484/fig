import type { ComponentChildren } from 'preact'
import { useRef } from 'preact/hooks'

export interface TabStripProps {
  /** The accessible name of the tab list. */
  label: string
  /** Ties the tabs to the panels of a TabPanels with the same idBase. */
  idBase: string
  tabs: readonly { id: string; label: string }[]
  selected: string
  onSelect: (id: string) => void
  orientation?: 'horizontal' | 'vertical'
  class?: string
}

const tabId = (base: string, id: string) => `${base}-tab-${id}`
const panelId = (base: string, id: string) => `${base}-panel-${id}`

/** A tab list. All four arrow keys, Home, and End move and select. */
export function TabStrip(props: TabStripProps) {
  const list = useRef<HTMLDivElement>(null)
  const { tabs, selected } = props

  const onKeyDown = (event: KeyboardEvent) => {
    const at = tabs.findIndex((tab) => tab.id === selected)
    const before = (at - 1 + tabs.length) % tabs.length
    const after = (at + 1) % tabs.length
    const to: Record<string, number> = {
      ArrowLeft: before,
      ArrowUp: before,
      ArrowRight: after,
      ArrowDown: after,
      Home: 0,
      End: tabs.length - 1,
    }
    const next = to[event.key]
    const tab = next === undefined ? undefined : tabs[next]
    if (!tab) return
    event.preventDefault()
    props.onSelect(tab.id)
    list.current?.querySelectorAll<HTMLElement>('[role="tab"]')[next!]?.focus()
  }

  return (
    <div
      ref={list}
      class={props.class ?? 'fig-tabs'}
      role="tablist"
      aria-label={props.label}
      aria-orientation={props.orientation ?? 'horizontal'}
      onKeyDown={onKeyDown}
    >
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          id={tabId(props.idBase, tab.id)}
          aria-controls={panelId(props.idBase, tab.id)}
          aria-selected={tab.id === selected}
          tabIndex={tab.id === selected ? 0 : -1}
          onClick={() => props.onSelect(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}

export interface TabPanelsProps {
  idBase: string
  ids: readonly string[]
  selected: string
  render: (id: string) => ComponentChildren
  /** Keep a panel mounted, hidden, once it has been shown. */
  keepMounted?: boolean
}

export function TabPanels(props: TabPanelsProps) {
  const visited = useRef(new Set<string>())
  visited.current.add(props.selected)
  return (
    <>
      {props.ids.map((id) => (
        <div
          key={id}
          class="fig-panel"
          role="tabpanel"
          id={panelId(props.idBase, id)}
          aria-labelledby={tabId(props.idBase, id)}
          hidden={id !== props.selected}
        >
          {(id === props.selected || (props.keepMounted && visited.current.has(id))) &&
            props.render(id)}
        </div>
      ))}
    </>
  )
}

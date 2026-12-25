import type { ComponentChildren, JSX } from 'preact'
import { useLayoutEffect, useRef, useState } from 'preact/hooks'
import { MoreIcon } from './icons'
import { Stars } from './Stars'

export interface MenuAction {
  label: string
  onSelect: () => void
  disabled?: boolean
}

/** Stars in the menu itself. A tap on them closes it, and the left and right keys do not. */
export interface MenuRating {
  label: string
  rating: number | null
  onRate: (rating: number | null) => void
}

export type MenuItem = MenuAction | MenuRating

const FOCUSABLE = '[role="menuitem"]:not(:disabled), [role="slider"]'

export interface MenuProps {
  /** The accessible name of the button and of its menu. */
  label: string
  items: readonly MenuItem[]
  /** What the button shows. Three dots by default. */
  children?: ComponentChildren
  /** The button's class. A 40 px icon button by default. */
  class?: string
}

/** The least room between a menu and the side of the screen. */
const EDGE_PX = 4

/** Where to put the menu: below the button, or above it when there is no room. */
function place(button: DOMRect, items: number): JSX.CSSProperties {
  const right = `${Math.max(EDGE_PX, window.innerWidth - button.right)}px`
  const below = window.innerHeight - button.bottom
  if (below < items * 40 + 16 && button.top > below) {
    return { right, bottom: `${window.innerHeight - button.top}px`, maxHeight: `${button.top - 4}px` }
  }
  return { right, top: `${button.bottom}px`, maxHeight: `${below - 4}px` }
}

/**
 * A button that opens a menu. Nothing it does reaches the elements around it, so
 * it can sit in a row that reacts to taps.
 */
export function Menu(props: MenuProps) {
  const [position, setPosition] = useState<JSX.CSSProperties | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const open = position !== null

  const enabled = () =>
    Array.from(menu.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])

  useLayoutEffect(() => {
    if (!open) return
    enabled()[0]?.focus()
    // It ends where the button ends, and is wider than the room left of a button on the left.
    if (menu.current!.getBoundingClientRect().left < EDGE_PX) {
      setPosition((at) => at && { ...at, left: `${EDGE_PX}px`, right: 'auto' })
    }
  }, [open])

  const close = () => {
    setPosition(null)
    button.current?.focus()
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (!open) return
    event.stopPropagation()
    if (event.key === 'Escape') {
      event.preventDefault()
      close()
      return
    }
    if (event.key === 'Tab') {
      close() // The browser then moves on from the button.
      return
    }
    const items = enabled()
    const at = items.indexOf(document.activeElement as HTMLElement)
    if (event.key === 'Enter' && items[at]?.getAttribute('role') === 'slider') {
      event.preventDefault()
      close()
      return
    }
    const to: Record<string, number> = {
      ArrowDown: (at + 1) % items.length,
      ArrowUp: (at <= 0 ? items.length : at) - 1,
      Home: 0,
      End: items.length - 1,
    }
    const next = to[event.key]
    if (next === undefined) return
    event.preventDefault()
    items[next]?.focus()
  }

  return (
    <span
      class="fig-menu-anchor"
      onKeyDown={onKeyDown}
      onClick={(event) => event.stopPropagation()}
      onDblClick={(event) => event.stopPropagation()}
    >
      <button
        ref={button}
        type="button"
        class={props.class ?? 'fig-icon-button'}
        aria-label={props.label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => {
          if (open) close()
          else setPosition(place(button.current!.getBoundingClientRect(), props.items.length))
        }}
      >
        {props.children ?? <MoreIcon />}
      </button>
      {open && (
        <>
          {/* Takes the outside tap, so that it closes the menu and does nothing else. */}
          <div class="fig-menu-backdrop" data-testid="menu-backdrop" onClick={close} />
          <div ref={menu} class="fig-menu" role="menu" aria-label={props.label} style={position}>
            {props.items.map((item) =>
              'onRate' in item ? (
                <div key={item.label} class="fig-menu-rating" role="none">
                  <span aria-hidden="true">{item.label}</span>
                  <Stars
                    inline
                    tabIndex={-1}
                    label={item.label}
                    value={item.rating}
                    onChange={(rating, by) => {
                      if (by === 'tap') close()
                      item.onRate(rating)
                    }}
                  />
                </div>
              ) : (
                <button
                  key={item.label}
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  disabled={item.disabled}
                  onClick={() => {
                    // Close first, so that whatever the item opens can take the focus.
                    close()
                    item.onSelect()
                  }}
                >
                  {item.label}
                </button>
              ),
            )}
          </div>
        </>
      )}
    </span>
  )
}

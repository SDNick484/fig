import type { ComponentChildren, RefObject, TargetedEvent, TargetedKeyboardEvent } from 'preact'
import { useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks'
import { useElementSize } from './useElementSize'

export interface VirtualListProps<T> {
  items: readonly T[]
  /** Every row has this height, in CSS pixels. */
  rowHeight: number
  /** The accessible name of the list. */
  label: string
  /** Must differ between items, also between two rows of the same track. */
  rowKey: (item: T, index: number) => string | number
  renderRow: (item: T, index: number) => ComponentChildren
  /** Enter on a focused row. Taps and double-clicks are the row content's business. */
  onActivate?: (item: T, index: number) => void
  /** Rows kept ready above and below the screen. */
  overscan?: number
  /** The scrolling element, for callers that scroll it themselves. */
  containerRef?: RefObject<HTMLDivElement>
}

// Keys that belong to what has the focus, not to the list.
const OWN_KEYS = 'input, select, textarea, [role="slider"], [role="menu"]'

/**
 * A list that renders only the rows near the screen. It fills its parent's height.
 * One row is in the tab order, and the arrow, page, Home, and End keys move it.
 */
export function VirtualList<T>(props: VirtualListProps<T>) {
  const { items, rowHeight, rowKey, renderRow, overscan = 5 } = props
  const own = useRef<HTMLDivElement>(null)
  const container = props.containerRef ?? own
  const size = useElementSize(container)
  const height = size && size.height > 0 ? size.height : 600
  const [scrollTop, setScrollTop] = useState(0)
  const [active, setActive] = useState<{ key: string | number | null; index: number }>({
    key: null,
    index: 0,
  })
  const focusActive = useRef(false)

  // The active row follows its item when the list is sorted or grows.
  const activeIndex = useMemo(() => {
    const at = items[active.index]
    if (active.key === null || (at !== undefined && rowKey(at, active.index) === active.key)) {
      return Math.max(0, Math.min(active.index, items.length - 1))
    }
    const found = items.findIndex((item, index) => rowKey(item, index) === active.key)
    return found >= 0 ? found : Math.max(0, Math.min(active.index, items.length - 1))
  }, [items, active, rowKey])

  const select = (index: number) => {
    const item = items[index]
    if (item !== undefined) setActive({ key: rowKey(item, index), index })
  }

  const hidden = size?.height === 0
  useLayoutEffect(() => {
    // A browser may forget the scroll position of an element that was not shown.
    const element = container.current
    if (!hidden && element && element.scrollTop !== scrollTop) element.scrollTop = scrollTop
    // Only showing it again restores; scrolling itself must not come back here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hidden])

  // After a key moved the active row, it takes the focus once it is in the page.
  useLayoutEffect(() => {
    if (!focusActive.current) return
    focusActive.current = false
    const row = container.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
    row?.focus({ preventScroll: true })
  })

  const reveal = (index: number) => {
    const element = container.current
    if (!element) return
    const top = index * rowHeight
    let next = element.scrollTop
    if (top < next) next = top
    else if (top + rowHeight > next + height) next = top + rowHeight - height
    element.scrollTop = next
    setScrollTop(next)
  }

  const total = items.length * rowHeight
  const top = Math.max(0, Math.min(scrollTop, total - height))
  const first = Math.max(0, Math.floor(top / rowHeight) - overscan)
  const last = Math.min(items.length, Math.ceil((top + height) / rowHeight) + overscan)
  const shown: number[] = []
  for (let index = first; index < last; index++) shown.push(index)
  // The active row stays in the page when scrolled away, so it keeps the focus.
  if (items.length > 0 && activeIndex < first) shown.unshift(activeIndex)
  if (activeIndex >= last && activeIndex < items.length) shown.push(activeIndex)

  const onKeyDown = (event: TargetedKeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
    if (target.closest(OWN_KEYS)) return
    if (event.key === 'Enter') {
      const item = items[activeIndex]
      if (target.dataset.index !== undefined && item !== undefined) {
        event.preventDefault()
        props.onActivate?.(item, activeIndex)
      }
      return
    }
    const page = Math.max(1, Math.floor(height / rowHeight))
    const moves: Record<string, number> = {
      ArrowUp: activeIndex - 1,
      ArrowDown: activeIndex + 1,
      PageUp: activeIndex - page,
      PageDown: activeIndex + page,
      Home: 0,
      End: items.length - 1,
    }
    const to = moves[event.key]
    if (to === undefined) return
    event.preventDefault()
    const next = Math.max(0, Math.min(to, items.length - 1))
    focusActive.current = true
    reveal(next)
    select(next)
  }

  const onFocusIn = (event: TargetedEvent<HTMLDivElement>) => {
    const row = (event.target as HTMLElement).closest<HTMLElement>('[data-index]')
    if (row) select(Number(row.dataset.index))
  }

  return (
    <div
      ref={container}
      class="fig-virtual"
      role="list"
      aria-label={props.label}
      onScroll={(event) => {
        if (!hidden) setScrollTop(event.currentTarget.scrollTop)
      }}
      onKeyDown={onKeyDown}
      onFocusIn={onFocusIn}
    >
      <div class="fig-virtual-space" role="presentation" style={{ height: `${total}px` }}>
        {shown.map((index) => {
          const item = items[index] as T
          return (
            <div
              key={rowKey(item, index)}
              class={index % 2 ? 'fig-virtual-row fig-stripe' : 'fig-virtual-row'}
              role="listitem"
              aria-posinset={index + 1}
              aria-setsize={items.length}
              data-index={index}
              tabIndex={index === activeIndex ? 0 : -1}
              style={{ top: `${index * rowHeight}px`, height: `${rowHeight}px` }}
            >
              {renderRow(item, index)}
            </div>
          )
        })}
      </div>
    </div>
  )
}

// The column headings: tap one to sort by it, and again to reverse.
import { Menu } from '../ui/Menu'
import { chosenColumns, COLUMNS, toggleColumn, type Column } from './columns'
import type { SortColumn } from './working'

export interface Sorted {
  by: SortColumn
  descending: boolean
}

const arrow = (sorted: Sorted | null, by: SortColumn | undefined) =>
  sorted && sorted.by === by ? (sorted.descending ? ' ▼' : ' ▲') : ''

interface HeaderProps {
  columns: readonly Column[]
  template: string
  /** The rows have drag handles, which need room here too. */
  handles: boolean
  sorted: Sorted | null
  onSort: (by: SortColumn) => void
}

export function Header({ columns, template, handles, sorted, onSort }: HeaderProps) {
  const chosen = chosenColumns.value
  return (
    <div class="fig-playlist-head" role="group" aria-label="Columns">
      <div class="fig-playlist-grid" style={{ gridTemplateColumns: template }}>
        {handles && <span />}
        {columns.map((column) =>
          column.sort ? (
            <button
              key={column.id}
              type="button"
              class={column.numeric ? 'fig-playlist-numeric' : undefined}
              aria-label={`Sort by ${column.label}`}
              onClick={() => onSort(column.sort!)}
            >
              {column.label}
              {arrow(sorted, column.sort)}
            </button>
          ) : (
            <span key={column.id}>{column.label}</span>
          ),
        )}
        <Menu
          label="Choose columns"
          items={COLUMNS.filter((column) => !column.fixed).map((column) => ({
            label: chosen.includes(column.id) ? `${column.label} ✓` : column.label,
            onSelect: () => toggleColumn(column.id),
          }))}
        />
      </div>
    </div>
  )
}

/** Sorting where there is no room for headings. */
export function SortMenu({ sorted, onSort }: Pick<HeaderProps, 'sorted' | 'onSort'>) {
  return (
    <Menu
      label="Sort"
      class="fig-button"
      items={COLUMNS.filter((column) => column.sort).map((column) => ({
        label: `${column.label}${arrow(sorted, column.sort)}`,
        onSelect: () => onSort(column.sort!),
      }))}
    >
      Sort
    </Menu>
  )
}

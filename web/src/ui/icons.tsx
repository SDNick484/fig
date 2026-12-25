import type { ComponentChildren } from 'preact'

// fig's own icons, drawn on a 24 by 24 grid. They are decoration: the button or
// text around an icon gives it its name.

type Props = { class?: string }

function Icon({ class: extra, line, children }: Props & { line?: boolean; children: ComponentChildren }) {
  return (
    <svg
      class={extra ? `fig-icon ${extra}` : 'fig-icon'}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
      fill={line ? 'none' : 'currentColor'}
      stroke={line ? 'currentColor' : 'none'}
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
    >
      {children}
    </svg>
  )
}

const filled = (d: string) => (props: Props) => (
  <Icon {...props}>
    <path d={d} />
  </Icon>
)
const lined = (d: string) => (props: Props) => (
  <Icon {...props} line>
    <path d={d} />
  </Icon>
)

export const PlayIcon = filled('M7 4v16l13-8z')
export const PauseIcon = filled('M6 4h4v16H6zM14 4h4v16h-4z')
export const PreviousIcon = filled('M5 5h3v14H5zM20 5v14L9 12z')
export const NextIcon = filled('M16 5h3v14h-3zM4 5v14l11-7z')
export const ShuffleIcon = lined(
  'M3 7h4l10 10h4M3 17h4l3-3M14 10l3-3h4M18 4l3 3-3 3M18 14l3 3-3 3',
)
const REPEAT = 'M4 11V9a3 3 0 0 1 3-3h13M17 3l3 3-3 3M20 13v2a3 3 0 0 1-3 3H4M7 21l-3-3 3-3'
export const RepeatIcon = lined(REPEAT)
export const RepeatOneIcon = lined(`${REPEAT}M11 10.5l1.5-1v5`)
export const VolumeIcon = lined('M4 9v6h4l5 4V5L8 9zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11')
export const MoreIcon = filled(
  'M10 5a2 2 0 1 0 4 0a2 2 0 1 0-4 0M10 12a2 2 0 1 0 4 0a2 2 0 1 0-4 0M10 19a2 2 0 1 0 4 0a2 2 0 1 0-4 0',
)
export const PlusIcon = lined('M12 5v14M5 12h14')
export const CloseIcon = lined('M6 6l12 12M18 6L6 18')
export const SearchIcon = lined('M4 10.500a6.500 6.500 0 1 0 13 0a6.500 6.500 0 1 0-13 0M15.500 15.500L20 20')
/** Points right. Turn it with CSS for the other directions. */
export const ChevronIcon = lined('M9 5l7 7-7 7')
export const StarIcon = filled(
  'M12 3l2.700 5.700 6.300.8-4.600 4.300 1.200 6.200-5.600-3.100-5.600 3.100 1.200-6.200L3 9.500l6.300-.8z',
)
export const StopAfterIcon = filled('M6 6h12v12H6z')
export const DragHandleIcon = lined('M5 8h14M5 12h14M5 16h14')
export const SettingsIcon = lined(
  'M4 7h9M17 7h3M4 17h3M11 17h9M13 7a2 2 0 1 0 4 0a2 2 0 1 0-4 0M7 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0',
)
export const PersonIcon = lined('M8 8a4 4 0 1 0 8 0a4 4 0 1 0-8 0M4 21c0-4.500 3.500-7 8-7s8 2.500 8 7')
export const UndoIcon = lined('M9 5L4 10l5 5M4 10h10a6 6 0 0 1 0 12h-2')
export const RefreshIcon = lined('M20 11a8 8 0 1 0-2.300 6.700M20 4v7h-7')
export const MoonIcon = lined('M20 14.500A8.500 8.500 0 1 1 9.500 4a7 7 0 0 0 10.500 10.500z')

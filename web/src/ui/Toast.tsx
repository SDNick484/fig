import { signal } from '@preact/signals'
import { useEffect, useLayoutEffect, useState } from 'preact/hooks'
import { layoutKind, visiblePane } from '../layout/panes'

export interface ToastAction {
  label: string
  run: () => void
}

const toast = signal<{ message: string; action?: ToastAction } | null>(null)

/** One message at a time, at the bottom of the screen. A newer one replaces it. */
export function showToast(message: string, action?: ToastAction): void {
  toast.value = { message, action }
}

export function dismissToast(): void {
  toast.value = null
}

/** Between a message and what is below it. */
const GAP = 8

/**
 * Where a message ends on the phone, whose screen has controls across its whole bottom: above
 * everything marked `data-below-toast` that is in view. Null where the style sheet decides.
 */
function usePhoneTop(shown: object | null): number | null {
  const [top, setTop] = useState<number | null>(null)
  const pane = visiblePane.value
  const active = shown !== null && layoutKind.value === 'phone'

  useLayoutEffect(() => {
    if (!active) return
    const place = () => {
      const tops = Array.from(document.querySelectorAll('[data-below-toast]'))
        .map((element) => element.getBoundingClientRect())
        .filter((box) => box.height > 0)
        .map((box) => box.top)
      setTop(tops.length > 0 ? Math.min(...tops) - GAP : null)
    }
    place()
    // The pane that was just chosen may be drawn after this.
    const frame = requestAnimationFrame(place)
    window.addEventListener('resize', place)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', place)
    }
    // A new message may come together with something new below it.
  }, [active, pane, shown])

  return active ? top : null
}

/** Rendered once, by App. */
export function Toaster() {
  const shown = toast.value
  const top = usePhoneTop(shown)
  useEffect(() => {
    if (!shown) return
    // Longer when there is something to reach for.
    const timer = setTimeout(dismissToast, shown.action ? 10_000 : 6_000)
    return () => clearTimeout(timer)
  }, [shown])

  // The live region is always there, or screen readers miss the first message.
  return (
    <div
      class="fig-toast"
      role="status"
      style={top === null ? undefined : { top: `${top}px`, bottom: 'auto', translate: '-50% -100%' }}
    >
      {shown && (
        <div>
          <span>{shown.message}</span>
          {shown.action && (
            <button
              type="button"
              class="fig-button"
              onClick={() => {
                dismissToast()
                shown.action?.run()
              }}
            >
              {shown.action.label}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

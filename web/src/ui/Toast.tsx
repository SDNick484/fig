import { signal } from '@preact/signals'
import { useEffect } from 'preact/hooks'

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

/** Rendered once, by App. */
export function Toaster() {
  const shown = toast.value
  useEffect(() => {
    if (!shown) return
    // Longer when there is something to reach for.
    const timer = setTimeout(dismissToast, shown.action ? 10_000 : 6_000)
    return () => clearTimeout(timer)
  }, [shown])

  // The live region is always there, or screen readers miss the first message.
  return (
    <div class="fig-toast" role="status">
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

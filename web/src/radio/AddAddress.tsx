// Adding a station by the address of its stream. The server tries it first.
import { useLayoutEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import type { Station } from '../api/types'
import { showToast } from '../ui/Toast'

/** The server's sentences may come without a full stop. */
export const sentence = (message: string) => message.replace(/[.!?…]?$/, (end) => end || '.')

export function AddAddress({ onAdded }: { onAdded: () => void }) {
  const [open, setOpen] = useState(false)
  const [address, setAddress] = useState('')
  const [trying, setTrying] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const was = useRef(open)
  /** Which form an answer belongs to. */
  const form = useRef(0)

  // Focus goes into the form, and back to the button after it.
  useLayoutEffect(() => {
    if (open) field.current?.focus()
    else if (was.current) button.current?.focus()
    was.current = open
  }, [open])

  const close = () => {
    form.current++
    setOpen(false)
    setAddress('')
    setTrying(false)
    setProblem(null)
  }

  const add = async (event: Event) => {
    event.preventDefault()
    const to = address.trim()
    if (to === '' || trying) return
    const mine = form.current
    setTrying(true)
    setProblem(null)
    try {
      const station = await api<Station>('/api/radio/stations', {
        method: 'POST',
        body: { address: to },
      })
      // Also after Cancel: the station is there now.
      onAdded()
      showToast(`Added ${station.name}`)
      if (mine === form.current) close()
    } catch (error) {
      if (mine !== form.current) return
      setProblem(sentence((error as ApiError).message))
      setTrying(false)
    }
  }

  return (
    <>
      <button ref={button} type="button" class="fig-button" aria-expanded={open} onClick={() => (open ? close() : setOpen(true))}>
        Add address
      </button>
      {open && (
        <form
          class="fig-radio-form"
          onSubmit={(event) => void add(event)}
          onKeyDown={(event) => event.key === 'Escape' && close()}
        >
          <input
            ref={field}
            type="text"
            inputMode="url"
            autoCapitalize="off"
            autoComplete="off"
            spellcheck={false}
            maxLength={2000}
            aria-label="Address of a stream"
            placeholder="Address of a stream, .pls, or .m3u"
            // Not `disabled`, which would take the focus away.
            readOnly={trying}
            value={address}
            onInput={(event) => setAddress(event.currentTarget.value)}
          />
          <button type="submit" class="fig-button" disabled={trying}>
            Add
          </button>
          <button type="button" class="fig-button" onClick={close}>
            Cancel
          </button>
          <p class="fig-radio-trying" role="status">
            {trying && 'Trying the station…'}
          </p>
          {problem && (
            <p class="fig-radio-problem" role="alert">
              {problem}
            </p>
          )}
        </form>
      )}
    </>
  )
}

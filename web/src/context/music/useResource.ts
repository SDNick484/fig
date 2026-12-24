import { useEffect, useRef, useState } from 'preact/hooks'
import { ApiError } from '../../api/client'

export interface Resource<T> {
  /** The last answer. It stays in view while the next one is on its way. */
  data: T | undefined
  error: string | undefined
  /** True once a new key has been waiting for 200 ms. */
  slow: boolean
  retry: () => void
}

/**
 * Fetch whatever `key` names, and again when `version` changes. Only the latest
 * request changes what is shown, and a fetch for the same key is quiet.
 */
export function useResource<T>(key: string, version: number, load: () => Promise<T>): Resource<T> {
  const [state, setState] = useState<{ key?: string; data?: T; error?: string }>({})
  const [slow, setSlow] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const loader = useRef(load)
  loader.current = load
  const answered = useRef<string>()

  useEffect(() => {
    let latest = true
    const timer =
      answered.current === key ? undefined : setTimeout(() => latest && setSlow(true), 200)
    const done = () => {
      clearTimeout(timer)
      setSlow(false)
    }
    loader.current().then(
      (data) => {
        if (!latest) return
        done()
        answered.current = key
        setState({ key, data })
      },
      (error: unknown) => {
        if (!latest) return
        done()
        const message = error instanceof ApiError ? error.message : 'Something went wrong'
        // What was shown for another key must not stay under this error.
        setState((old) => ({ key, data: old.key === key ? old.data : undefined, error: message }))
      },
    )
    return () => {
      latest = false
      clearTimeout(timer)
    }
  }, [key, version, attempt])

  return {
    data: state.data,
    error: state.key === key ? state.error : undefined,
    slow: slow && answered.current !== key,
    retry: () => {
      setState((old) => ({ ...old, error: undefined }))
      setAttempt((n) => n + 1)
    },
  }
}

import { useEffect } from 'preact/hooks'
import { api, loginNeeded } from '../api/client'

/** Shown while Access wants a new login. What is playing carries on. */
export function LoginBanner() {
  const needed = loginNeeded.value
  useEffect(() => {
    if (!needed) return
    // Coming back from the other tab: a good answer takes the banner away.
    const check = () => {
      if (document.visibilityState === 'visible') api('/api/health').catch(() => {})
    }
    document.addEventListener('visibilitychange', check)
    return () => document.removeEventListener('visibilitychange', check)
  }, [needed])

  if (!needed) return null
  return (
    <div class="fig-banner" role="alert">
      <p>Your sign-in has expired. Please sign in again, then come back here.</p>
      {/* A new tab: leaving this page would stop the music. */}
      <a class="fig-button" href="/" target="_blank" rel="noopener">
        Sign in
      </a>
    </div>
  )
}

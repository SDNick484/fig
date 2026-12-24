import type { Resource } from './useResource'

/** The loading line, or the error with its Retry button. */
export function Status({ of }: { of: Resource<unknown> }) {
  if (of.error !== undefined) {
    return (
      <div class="fig-music-status" role="alert">
        <span>{of.error}</span>
        <button type="button" class="fig-button" onClick={of.retry}>
          Retry
        </button>
      </div>
    )
  }
  return of.slow ? <p class="fig-music-status">Loading</p> : null
}

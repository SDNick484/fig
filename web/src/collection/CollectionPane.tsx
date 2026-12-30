import { useEffect } from 'preact/hooks'
import { showPane } from '../layout/panes'
import type { PaneTab } from '../paneTab'
import { stations } from '../radio/stations'
import { FilterBar } from './FilterBar'
import { GroupMenu } from './GroupMenu'
import { clearFilter, failure, loading, reload, start, status, view, watchLibrary } from './store'
import { Tree } from './Tree'
import './collection.css'

const EMPTY = {
  scanning: 'The library is being scanned. Music appears here when it is found.',
  unavailable: 'The library is unavailable. Check that the music folder is there.',
  empty: 'The collection is empty.',
} as const

function Body() {
  const shown = view.value
  if (!shown) return null
  if (shown.root.length > 0) return <Tree view={shown} />
  if (shown.query.filter) {
    return (
      <div class="fig-empty">
        <p>Nothing matches the filter.</p>
        <button type="button" class="fig-button" onClick={clearFilter}>
          Clear filter
        </button>
      </div>
    )
  }
  return status.value ? <p class="fig-empty">{EMPTY[status.value]}</p> : null
}

export function CollectionPane() {
  useEffect(() => {
    const stop = watchLibrary()
    start()
    return stop
  }, [])
  return (
    <section class="fig-pane" aria-label="Collection">
      <header class="fig-collection-header">
        <FilterBar />
        <div class="fig-collection-controls">
          <GroupMenu />
          <button type="button" class="fig-button" onClick={() => showPane('playlists')}>
            Playlists
          </button>
          {stations.value && (
            <button type="button" class="fig-button" onClick={() => showPane('radio')}>
              Radio
            </button>
          )}
        </div>
      </header>
      {failure.value && (
        <div class="fig-collection-note" role="alert">
          <span class="fig-collection-label">{failure.value}</span>
          <button type="button" class="fig-button" onClick={() => void reload()}>
            Retry
          </button>
        </div>
      )}
      <p class="fig-collection-loading" role="status">
        {loading.value && 'Loading…'}
      </p>
      <div class="fig-collection-body">
        <Body />
      </div>
    </section>
  )
}

export const collectionTab: PaneTab = {
  id: 'collection',
  label: 'Collection',
  order: 20,
  component: CollectionPane,
}

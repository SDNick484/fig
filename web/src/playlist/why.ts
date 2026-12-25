// Why fig picked a song, in words. The names come from tags and from ListenBrainz: show them as text.
import type { Reason } from './working'

function words(reason: Reason, artist: string | undefined): string {
  switch (reason.kind) {
    case 'similarArtist':
      return `Listeners of ${reason.name} also play ${artist || 'this artist'}.`
    case 'sameArtist':
      return `Another song by ${reason.name}.`
    case 'genre':
      return `The same genre: ${reason.name}.`
    case 'years':
      return 'From the same years.'
    case 'playlist':
      return 'You saved it in a playlist together with songs from this one.'
    case 'sitting':
      return 'You have played it along with songs from this one.'
  }
}

/** One sentence. `artist` is who the song is by, if that is known. */
export function whySentence(reason: Reason, artist?: string): string {
  // A name can bring its own end: "Another song by The Example Co.."
  return words(reason, artist).replace(/([.!?])\.$/, '$1')
}

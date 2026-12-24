// MIME types to ask about, by the codec names the server uses (src/fig/library/tags.py).
//
// The second entry is for browsers that know the format but not the codec string. It is there
// only where the MIME type implies the codec. `audio/mp4` and `audio/ogg` do not.
const MIME_TYPES: [codec: string, types: string[]][] = [
  ['mp3', ['audio/mpeg; codecs="mp3"', 'audio/mpeg']],
  ['aac', ['audio/mp4; codecs="mp4a.40.2"']],
  ['alac', ['audio/mp4; codecs="alac"']],
  ['flac', ['audio/flac']],
  ['vorbis', ['audio/ogg; codecs="vorbis"']],
  ['opus', ['audio/ogg; codecs="opus"']],
  // Safari answers "" to the codec string and "maybe" to the type alone.
  ['wav', ['audio/wav; codecs="1"', 'audio/wav']],
]

/** The codecs this browser says it can play. The server converts everything else. */
export function playableCodecs(
  audio: Pick<HTMLMediaElement, 'canPlayType'> = document.createElement('audio'),
): string[] {
  return MIME_TYPES.filter(([, types]) =>
    types.some((type) => ['probably', 'maybe'].includes(audio.canPlayType(type))),
  ).map(([codec]) => codec)
}

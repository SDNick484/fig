import { describe, expect, test } from 'vitest'
import { FakeAudio } from './fakeAudio'
import { playableCodecs } from './playable'

const ALL: Record<string, CanPlayTypeResult> = {
  'audio/mpeg; codecs="mp3"': 'probably',
  'audio/mp4; codecs="mp4a.40.2"': 'probably',
  'audio/mp4; codecs="alac"': 'probably',
  'audio/flac': 'probably',
  'audio/ogg; codecs="vorbis"': 'probably',
  'audio/ogg; codecs="opus"': 'probably',
  'audio/wav; codecs="1"': 'probably',
}

function codecsOf(playable: Record<string, CanPlayTypeResult>): string[] {
  const audio = new FakeAudio()
  audio.playable = playable
  return playableCodecs(audio.element)
}

describe('playableCodecs', () => {
  test('uses the codec names of the tag reader', () => {
    expect(codecsOf(ALL)).toEqual(['mp3', 'aac', 'alac', 'flac', 'vorbis', 'opus', 'wav'])
  })

  test('leaves out what the browser answers with an empty string', () => {
    expect(codecsOf({})).toEqual([])
    expect(codecsOf({ ...ALL, 'audio/mp4; codecs="alac"': '' })).not.toContain('alac')
  })

  test('counts "maybe" as playable, and nothing but the two answers', () => {
    expect(codecsOf({ 'audio/flac': 'maybe' })).toEqual(['flac'])
    // Old browsers answered "no".
    expect(codecsOf({ 'audio/flac': 'no' as CanPlayTypeResult })).toEqual([])
  })

  test('asks without codecs where a browser does not know the codec string', () => {
    expect(codecsOf({ 'audio/wav': 'maybe', 'audio/mpeg': 'maybe' })).toEqual(['mp3', 'wav'])
  })

  test('does not take a container for one of its codecs', () => {
    expect(codecsOf({ 'audio/mp4': 'maybe', 'audio/ogg': 'maybe' })).toEqual([])
  })

  test('works without an argument', () => {
    expect(playableCodecs()).toEqual([])
  })
})

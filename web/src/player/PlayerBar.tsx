import { useState } from 'preact/hooks'
import { length } from '../context/music/format'
import { layoutKind } from '../layout/panes'
import { SeekBar } from '../moodbar/SeekBar'
import { currentProfile } from '../profiles/current'
import { useLate } from '../profiles/parts'
import { ProfileSwitch } from '../slots/ProfileSwitch'
import { NextIcon, PauseIcon, PlayIcon, PreviousIcon, RefreshIcon, VolumeIcon } from '../ui/icons'
import { PlayModes } from './PlayModes'
import { SleepLeft } from './SleepTimer'
import { player } from './store'
import { canSetVolume, volume } from './volume'
import './PlayerBar.css'

function PlayButton() {
  const playing = player.playing.value
  const failed = player.shown.value?.status === 'failed'
  const label = failed ? 'Retry' : playing ? 'Pause' : 'Play'
  return (
    <button
      type="button"
      class="fig-player-play"
      aria-label={label}
      onClick={() => (playing ? player.pause() : player.play())}
    >
      {failed ? <RefreshIcon /> : playing ? <PauseIcon /> : <PlayIcon />}
    </button>
  )
}

/** The position, or what stands in the way of it. */
function Progress() {
  const shown = player.shown.value
  const waiting = shown?.status === 'loading' || shown?.status === 'stalled'
  const late = useLate(waiting)
  if (!shown) return null
  if (shown.message) return <span role="status">{shown.message}</span>
  if (late) {
    return <span role="status">{shown.status === 'stalled' ? 'Waiting for the server…' : 'Loading…'}</span>
  }
  const { positionMs, lengthMs } = player.position.value
  const at = length(Math.floor(positionMs / 1000) * 1000)
  return <span class="fig-player-time">{lengthMs > 0 ? `${at} of ${length(lengthMs)}` : at}</span>
}

function Song() {
  const shown = player.shown.value
  const track = shown && player.tracks.get(shown.trackId)
  if (!shown) return <strong>Nothing is playing</strong>
  if (!track) return <strong />
  return (
    <strong dir="auto">{[track.title || 'Unknown', track.artist].filter(Boolean).join(', ')}</strong>
  )
}

function Seek() {
  const { positionMs, lengthMs } = player.position.value
  return (
    <SeekBar
      trackId={player.shown.value?.trackId ?? null}
      lengthMs={lengthMs}
      positionMs={positionMs}
      onSeek={player.seek}
      style={currentProfile.value?.settings.moodbarStyle}
    />
  )
}

function Volume() {
  const [works] = useState(() => canSetVolume())
  if (!works) return null
  return (
    <label class="fig-player-volume">
      <VolumeIcon />
      <input
        type="range"
        aria-label="Volume"
        min={0}
        max={100}
        value={Math.round(volume.value * 100)}
        onInput={(event) => (volume.value = Number(event.currentTarget.value) / 100)}
      />
    </label>
  )
}

export function PlayerBar() {
  const phone = layoutKind.value === 'phone'
  return (
    <section
      class={phone ? 'fig-player fig-player-phone' : 'fig-player'}
      aria-label="Player"
      data-below-toast
    >
      <div class="fig-player-keys">
        <button type="button" aria-label="Previous" onClick={() => player.previous()}>
          <PreviousIcon />
        </button>
        <PlayButton />
        <button type="button" aria-label="Next" onClick={() => player.next()}>
          <NextIcon />
        </button>
      </div>
      <div class="fig-player-seek">
        <div class="fig-player-about">
          <Song />
          {phone ? (
            <span class="fig-sleep-line">
              <Progress />
              <SleepLeft />
            </span>
          ) : (
            <>
              <SleepLeft />
              <Progress />
            </>
          )}
        </div>
        <Seek />
      </div>
      {!phone && (
        <div class="fig-player-right">
          {layoutKind.value === 'wide' && <Volume />}
          <PlayModes />
          <ProfileSwitch />
        </div>
      )}
    </section>
  )
}

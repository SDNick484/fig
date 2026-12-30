import type { ComponentChildren } from 'preact'
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { profileId } from '../api/client'
import { LoginBanner } from '../layout/LoginBanner'
import { nowPlaying } from '../player/commands'
import { inUse } from '../player/inUse'
import { SWATCHES } from './colors'
import {
  createProfile,
  messageOf,
  profileList,
  profilesError,
  refreshProfiles,
  type ProfileList,
} from './current'
import {
  afterBreak,
  breakIsOver,
  DEVICE_KINDS,
  kindAsked,
  lastChosenAt,
  nowSeconds,
  setShared,
  switching,
} from './device'
import { ProfileChip, SwatchPicker, useLate } from './parts'

function pick(id: number): void {
  lastChosenAt.value = nowSeconds()
  profileId.value = id
  switching.value = false
  afterBreak.value = false
}

function NewProfile({ list, onBack }: { list: ProfileList; onBack?: () => void }) {
  const unused = SWATCHES.find((s) => !list.profiles.some((profile) => profile.color === s.color))
  const [name, setName] = useState('')
  const [color, setColor] = useState<string>((unused ?? SWATCHES[0]).color)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const create = async (event: Event) => {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      pick((await createProfile(name.trim(), color)).id)
    } catch (failure) {
      setError(messageOf(failure))
      setSaving(false)
    }
  }

  return (
    <form class="fig-profiles-form" onSubmit={(event) => void create(event)}>
      <label class="fig-profiles-field">
        Name
        <input
          type="text"
          value={name}
          maxLength={40}
          autocomplete="off"
          onInput={(event) => setName(event.currentTarget.value)}
        />
      </label>
      <SwatchPicker name="fig-new-color" value={color} onPick={setColor} />
      {error && <p role="alert">{error}</p>}
      <div class="fig-profiles-actions">
        <button type="submit" class="fig-button" disabled={saving || name.trim() === ''}>
          Create profile
        </button>
        {onBack && (
          <button type="button" class="fig-button" onClick={onBack}>
            Back
          </button>
        )}
      </div>
    </form>
  )
}

function Who({ onCancel }: { onCancel?: () => void }) {
  const list = profileList.value
  const error = profilesError.value
  const late = useLate(!list && !error)
  const [creating, setCreating] = useState(false)
  const cancel = onCancel && (
    <button type="button" class="fig-button" onClick={onCancel}>
      Cancel
    </button>
  )

  if (!list) {
    return (
      <>
        {late && <p role="status">Loading the profiles…</p>}
        {error && (
          <>
            <p role="alert">The profiles could not be loaded. {error}</p>
            <button type="button" class="fig-button" onClick={() => void refreshProfiles()}>
              Retry
            </button>
          </>
        )}
        {cancel}
      </>
    )
  }
  if (creating || list.profiles.length === 0) {
    const back = list.profiles.length > 0 ? () => setCreating(false) : undefined
    return <NewProfile list={list} onBack={back} />
  }

  // The one who is listening, or else the one the server suggests, comes first.
  const first = profileId.value ?? list.suggestedId
  const note = profileId.value === null ? 'Suggested' : 'Last used'
  const profiles = [...list.profiles].sort((a, b) => Number(b.id === first) - Number(a.id === first))
  return (
    <>
      <ul class="fig-profiles-list" aria-label="Profiles">
        {profiles.map((profile) => (
          <li key={profile.id}>
            <button type="button" class="fig-button" onClick={() => pick(profile.id)}>
              <ProfileChip name={profile.name} color={profile.color} />
              <span class="fig-profiles-name">{profile.name}</span>
              {profile.id === first && <small>{note}</small>}
            </button>
          </li>
        ))}
      </ul>
      <div class="fig-profiles-actions">
        <button type="button" class="fig-button" onClick={() => setCreating(true)}>
          New profile
        </button>
        {cancel}
      </div>
    </>
  )
}

function DeviceKind() {
  return (
    <div class="fig-profiles-kinds">
      {DEVICE_KINDS.map((kind) => (
        <button
          key={kind.label}
          type="button"
          class="fig-button"
          onClick={() => setShared(kind.shared)}
        >
          {kind.label}
        </button>
      ))}
    </div>
  )
}

/** Stands around the whole app, and asks who is listening when that is not known. */
export function ProfileGate({ children }: { children: ComponentChildren }) {
  const id = profileId.value
  const who = id === null || switching.value || afterBreak.value
  const question = who ? 'who' : kindAsked.value ? null : 'device'
  const cancellable = id !== null && switching.value && !afterBreak.value
  const playing = nowPlaying.value?.playing === true || inUse.value?.radio.playing.value === true
  const box = useRef<HTMLDivElement>(null)
  const open = useRef(false)
  const before = useRef<Element | null>(null)

  // Noted before the app turns inert and drops the focus.
  if (question && !open.current) before.current = document.activeElement
  open.current = question !== null

  // Opened, or back in view.
  useLayoutEffect(() => {
    const look = () => {
      if (document.visibilityState !== 'visible' || !breakIsOver()) return
      afterBreak.value = true
      void refreshProfiles()
    }
    look()
    document.addEventListener('visibilitychange', look)
    return () => document.removeEventListener('visibilitychange', look)
  }, [])

  useEffect(() => void refreshProfiles(), [id])

  // Never while music plays.
  useLayoutEffect(() => {
    if (playing) afterBreak.value = false
  }, [playing])

  useLayoutEffect(() => {
    if (!question) {
      if (before.current instanceof HTMLElement && before.current.isConnected) before.current.focus()
      before.current = null
    } else if (!box.current?.contains(document.activeElement)) {
      box.current?.querySelector<HTMLElement>('input[type="text"], button')?.focus()
    }
  })

  return (
    <>
      <div class="fig-profiles-behind" inert={question !== null}>
        {children}
      </div>
      {question && (
        <div
          ref={box}
          class="fig-profiles-gate"
          role="dialog"
          aria-modal="true"
          aria-labelledby="fig-profiles-title"
          onKeyDown={(event) => {
            if (event.key === 'Escape' && cancellable) switching.value = false
          }}
        >
          <LoginBanner />
          <div class="fig-profiles-card">
            <h2 id="fig-profiles-title">
              {question === 'who' ? 'Who is listening?' : 'Who uses this device?'}
            </h2>
            {question === 'who' ? (
              <Who onCancel={cancellable ? () => (switching.value = false) : undefined} />
            ) : (
              <DeviceKind />
            )}
          </div>
        </div>
      )}
    </>
  )
}

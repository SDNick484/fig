import { useState } from 'preact/hooks'
import { settingsOpen } from '../layout/panes'
import type { Profile } from '../api/types'
import { deleteProfile, messageOf, updateProfile } from '../profiles/current'
import { SwatchPicker } from '../profiles/parts'
import { MoodbarPreview, type MoodbarStyle } from './MoodbarPreview'

const STYLES: { style: MoodbarStyle; label: string }[] = [
  { style: 'normal', label: 'Normal' },
  { style: 'angry', label: 'Angry' },
  { style: 'frozen', label: 'Frozen' },
  { style: 'happy', label: 'Happy' },
  { style: 'system', label: 'System' },
]

function Moodbar({ profile }: { profile: Profile }) {
  const [wanted, setWanted] = useState<MoodbarStyle | null>(null)
  const [failed, setFailed] = useState<{ style: MoodbarStyle; message: string } | null>(null)
  const shown = wanted ?? profile.settings?.moodbarStyle ?? 'normal'

  const choose = async (style: MoodbarStyle) => {
    setWanted(style)
    setFailed(null)
    try {
      await updateProfile(profile.id, { settings: { ...profile.settings, moodbarStyle: style } })
      setWanted((now) => (now === style ? null : now))
    } catch (failure) {
      setWanted((now) => (now === style ? null : now))
      setFailed({ style, message: messageOf(failure) })
    }
  }

  return (
    <fieldset class="fig-settings-group">
      <legend>Moodbar style</legend>
      {STYLES.map(({ style, label }) => (
        <label key={style} class="fig-settings-choice">
          <input
            type="radio"
            name="fig-settings-mood"
            checked={shown === style}
            onChange={() => void choose(style)}
          />
          <span class="fig-settings-choice-name">{label}</span>
          <MoodbarPreview style={style} />
        </label>
      ))}
      {failed && (
        <>
          <p role="alert">The style was not saved. {failed.message}</p>
          <button type="button" class="fig-button" onClick={() => void choose(failed.style)}>
            Retry
          </button>
        </>
      )}
    </fieldset>
  )
}

/** A save with its outcome: `error` is the server's sentence. */
function useSave() {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const run = async (work: () => Promise<void>) => {
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      await work()
      setSaved(true)
    } catch (failure) {
      setError(messageOf(failure))
    }
    setSaving(false)
  }
  return { saving, error, saved, run, edited: () => setSaved(false) }
}

function NameAndColor({ profile }: { profile: Profile }) {
  // Null while untouched, so that the fields follow the server.
  const [name, setName] = useState<string | null>(null)
  const [color, setColor] = useState<string | null>(null)
  const save = useSave()
  const newName = name !== null && name.trim() !== profile.name ? name.trim() : undefined
  const newColor = color !== null && color !== profile.color ? color : undefined
  const changed = newName !== undefined || newColor !== undefined

  const submit = (event: Event) => {
    event.preventDefault()
    void save.run(async () => {
      await updateProfile(profile.id, { name: newName, color: newColor })
      setName(null)
      setColor(null)
    })
  }

  return (
    <form class="fig-profiles-form" onSubmit={submit}>
      <label class="fig-profiles-field">
        Name
        <input
          type="text"
          value={name ?? profile.name}
          maxLength={40}
          autocomplete="off"
          onInput={(event) => {
            save.edited()
            setName(event.currentTarget.value)
          }}
        />
      </label>
      <SwatchPicker name="fig-settings-color" value={color ?? profile.color} onPick={setColor} />
      {save.error && <p role="alert">{save.error}</p>}
      <p role="status">{save.saved && !changed ? 'Profile saved.' : ''}</p>
      <button type="submit" class="fig-button" disabled={save.saving || !changed || newName === ''}>
        Save profile
      </button>
    </form>
  )
}

function Email({ profile }: { profile: Profile }) {
  const [email, setEmail] = useState('')
  // What the last save did. The address itself is never known here.
  const [done, setDone] = useState('')
  const save = useSave()
  const send = (address: string | null, then: string) =>
    void save.run(async () => {
      await updateProfile(profile.id, { email: address })
      setDone(then)
    })
  const submit = (event: Event) => {
    event.preventDefault()
    send(email.trim(), 'Email saved.')
  }
  return (
    <form class="fig-profiles-form" onSubmit={submit}>
      <label class="fig-profiles-field">
        Email for remote sign-in
        {/* type="text" keeps the server the judge of what is an address. */}
        <input
          type="text"
          inputMode="email"
          autocapitalize="off"
          autocomplete="off"
          spellcheck={false}
          value={email}
          aria-describedby="fig-settings-email-note"
          onInput={(event) => {
            save.edited()
            setEmail(event.currentTarget.value)
          }}
        />
      </label>
      <p id="fig-settings-email-note" class="fig-settings-note">
        This field starts empty because fig never shows a saved address. It can only be changed at
        home.
      </p>
      {save.error && <p role="alert">{save.error}</p>}
      <p role="status">{save.saved ? done : ''}</p>
      <div class="fig-profiles-actions">
        <button type="submit" class="fig-button" disabled={save.saving || email.trim() === ''}>
          Save email
        </button>
        <button
          type="button"
          class="fig-button"
          disabled={save.saving}
          onClick={() => send(null, 'No email is saved now.')}
        >
          Remove saved email
        </button>
      </div>
    </form>
  )
}

function Delete({ profile }: { profile: Profile }) {
  const [asking, setAsking] = useState(false)
  const [typed, setTyped] = useState('')
  const save = useSave()

  if (!asking) {
    return (
      <button type="button" class="fig-button" onClick={() => setAsking(true)}>
        Delete profile
      </button>
    )
  }
  const submit = (event: Event) => {
    event.preventDefault()
    if (typed !== profile.name) return
    void save.run(async () => {
      await deleteProfile(profile.id, profile.name)
      // The gate asks who is listening next.
      settingsOpen.value = false
    })
  }
  return (
    <form class="fig-profiles-form fig-settings-delete" onSubmit={submit}>
      <p>
        Deleting {profile.name} also deletes their plays, ratings, and playlists. This cannot be
        undone.
      </p>
      <label class="fig-profiles-field">
        Type {profile.name} to confirm
        <input
          type="text"
          value={typed}
          autocomplete="off"
          onInput={(event) => setTyped(event.currentTarget.value)}
        />
      </label>
      {save.error && <p role="alert">{save.error}</p>}
      <div class="fig-profiles-actions">
        <button type="submit" class="fig-button" disabled={save.saving || typed !== profile.name}>
          Delete {profile.name}
        </button>
        <button
          type="button"
          class="fig-button"
          onClick={() => {
            setAsking(false)
            setTyped('')
          }}
        >
          Cancel
        </button>
      </div>
    </form>
  )
}

/** What belongs to the profile. Give it the profile's id as its key. */
export function ProfileSections({ profile }: { profile: Profile }) {
  return (
    <>
      <section class="fig-box" aria-labelledby="fig-settings-profile">
        <h3 class="fig-box-head" id="fig-settings-profile">
          Profile
        </h3>
        <div class="fig-box-body">
          <NameAndColor profile={profile} />
          <Email profile={profile} />
          <Delete profile={profile} />
        </div>
      </section>
      <section class="fig-box" aria-labelledby="fig-settings-look">
        <h3 class="fig-box-head" id="fig-settings-look">
          Moodbar
        </h3>
        <div class="fig-box-body">
          <Moodbar profile={profile} />
        </div>
      </section>
    </>
  )
}

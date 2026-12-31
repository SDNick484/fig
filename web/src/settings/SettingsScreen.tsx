import { useLayoutEffect, useRef } from 'preact/hooks'
import { settingsOpen } from '../layout/panes'
import { LoginBanner } from '../layout/LoginBanner'
import { deviceSettings, type DeviceSettings } from '../player/commands'
import { currentProfile, profilesError, refreshProfiles } from '../profiles/current'
import { DEVICE_KINDS, setShared } from '../profiles/device'
import { useLate } from '../profiles/parts'
import { CloseIcon } from '../ui/icons'
import { InstallSection } from './InstallSection'
import { LibrarySection } from './LibrarySection'
import { ListenBrainzSection } from './ListenBrainzSection'
import { ProfileSections } from './ProfileSections'
import './settings.css'

const QUALITIES: { quality: DeviceSettings['quality']; label: string }[] = [
  { quality: 'auto', label: 'Automatic: original at home, smaller away' },
  { quality: 'original', label: 'Original' },
  { quality: 'smaller', label: 'Smaller' },
]

const THEMES: { theme: DeviceSettings['theme']; label: string }[] = [
  { theme: 'auto', label: 'Automatic (follows this device)' },
  { theme: 'light', label: 'Light' },
  { theme: 'dark', label: 'Dark' },
]

function ThisDevice() {
  const { quality, shared, theme } = deviceSettings.value
  return (
    <section class="fig-box" aria-labelledby="fig-settings-device">
      <h3 class="fig-box-head" id="fig-settings-device">
        This device
      </h3>
      <div class="fig-box-body">
        <fieldset class="fig-settings-group">
          <legend>Streaming quality</legend>
          {QUALITIES.map((one) => (
            <label key={one.quality} class="fig-settings-choice">
              <input
                type="radio"
                name="fig-settings-quality"
                checked={quality === one.quality}
                onChange={() =>
                  (deviceSettings.value = { ...deviceSettings.value, quality: one.quality })
                }
              />
              {one.label}
            </label>
          ))}
        </fieldset>
        <fieldset class="fig-settings-group">
          <legend>Theme</legend>
          {THEMES.map((one) => (
            <label key={one.theme} class="fig-settings-choice">
              <input
                type="radio"
                name="fig-settings-theme"
                checked={theme === one.theme}
                onChange={() =>
                  (deviceSettings.value = { ...deviceSettings.value, theme: one.theme })
                }
              />
              {one.label}
            </label>
          ))}
        </fieldset>
        <fieldset class="fig-settings-group">
          <legend>Who uses this device</legend>
          {DEVICE_KINDS.map((kind) => (
            <label key={kind.label} class="fig-settings-choice">
              <input
                type="radio"
                name="fig-settings-kind"
                checked={shared === kind.shared}
                onChange={() => setShared(kind.shared)}
              />
              {kind.label}
            </label>
          ))}
        </fieldset>
      </div>
    </section>
  )
}

function ProfileMissing() {
  const error = profilesError.value
  const late = useLate(!error)
  if (!error) return late ? <p role="status">Loading your profile…</p> : null
  return (
    <div>
      <p role="alert">Your profile could not be loaded. {error}</p>
      <button type="button" class="fig-button" onClick={() => void refreshProfiles()}>
        Retry
      </button>
    </div>
  )
}

function Screen() {
  const profile = currentProfile.value
  const root = useRef<HTMLDivElement>(null)
  const close = useRef<HTMLButtonElement>(null)

  // Everything beside the screen is out of reach while it is open.
  useLayoutEffect(() => {
    const before = document.activeElement
    const self = root.current!
    const others = Array.from(self.parentElement?.children ?? []).filter(
      (other) => other !== self && !other.hasAttribute('inert'),
    )
    others.forEach((other) => other.setAttribute('inert', ''))
    close.current?.focus()
    return () => {
      others.forEach((other) => other.removeAttribute('inert'))
      if (before instanceof HTMLElement && before.isConnected) before.focus()
    }
  }, [])

  return (
    <div
      ref={root}
      class="fig-settings-screen"
      role="dialog"
      aria-modal="true"
      aria-labelledby="fig-settings-title"
      onKeyDown={(event) => {
        if (event.key === 'Escape') settingsOpen.value = false
      }}
    >
      <header class="fig-pane-header">
        <h2 id="fig-settings-title">Settings</h2>
        <button
          ref={close}
          type="button"
          class="fig-icon-button"
          aria-label="Close settings"
          onClick={() => (settingsOpen.value = false)}
        >
          <CloseIcon />
        </button>
      </header>
      <LoginBanner />
      <div class="fig-scroll">
        <div class="fig-settings-column">
          <ThisDevice />
          <InstallSection />
          {profile ? <ProfileSections key={profile.id} profile={profile} /> : <ProfileMissing />}
          {profile && (
            <ListenBrainzSection key={`listenbrainz-${profile.id}`} profile={profile} />
          )}
          <LibrarySection />
        </div>
      </div>
    </div>
  )
}

export function SettingsScreen() {
  return settingsOpen.value ? <Screen /> : null
}

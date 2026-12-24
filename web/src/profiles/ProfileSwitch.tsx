import { settingsOpen } from '../layout/panes'
import { Menu } from '../ui/Menu'
import { PersonIcon } from '../ui/icons'
import { currentProfile, refreshProfiles } from './current'
import { switching } from './device'
import { ProfileChip } from './parts'

/** Who is listening, with the way to switch and to the settings. */
export function ProfileSwitch() {
  const profile = currentProfile.value
  return (
    <Menu
      label={profile ? `Profile: ${profile.name}` : 'Profile'}
      class="fig-button fig-profiles-switch"
      items={[
        {
          label: 'Switch profile',
          onSelect: () => {
            switching.value = true
            void refreshProfiles()
          },
        },
        { label: 'Settings', onSelect: () => (settingsOpen.value = true) },
      ]}
    >
      {profile ? (
        <>
          <ProfileChip name={profile.name} color={profile.color} />
          <span class="fig-profiles-name">{profile.name}</span>
        </>
      ) : (
        <PersonIcon />
      )}
    </Menu>
  )
}

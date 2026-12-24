import { useLayoutEffect } from 'preact/hooks'
import { layoutFor, layoutKind } from './layout/panes'
import { LoginBanner } from './layout/LoginBanner'
import { Phone, PhoneBar } from './layout/Phone'
import { Wide } from './layout/Wide'
// Each slot is one file in slots/. A feature fills its file and leaves this one alone.
import { CoversScreen } from './slots/CoversScreen'
import { PlayerBar } from './slots/PlayerBar'
import { ProfileGate } from './slots/ProfileGate'
import { SettingsScreen } from './slots/SettingsScreen'
import { Toaster } from './ui/Toast'

export function App() {
  useLayoutEffect(() => {
    const follow = () => {
      layoutKind.value = layoutFor(window.innerWidth)
    }
    follow()
    window.addEventListener('resize', follow)
    return () => window.removeEventListener('resize', follow)
  }, [])
  const phone = layoutKind.value === 'phone'

  return (
    <>
      <ProfileGate>
        <div class="fig-app">
          <h1 class="fig-visually-hidden">fig</h1>
          <LoginBanner />
          {phone ? <Phone /> : <Wide />}
          <PlayerBar />
          {phone && <PhoneBar />}
        </div>
        <SettingsScreen />
        <CoversScreen />
      </ProfileGate>
      <Toaster />
    </>
  )
}

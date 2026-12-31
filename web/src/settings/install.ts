// Installing fig as an app of its own. Chrome and Edge offer it with an event, and only from an
// https address (docs/home-screen.md). Elsewhere the listener has to use the browser's menu.
import { signal } from '@preact/signals'

/** Not in TypeScript's list of events, as only Chromium has it. */
export interface InstallPrompt extends Event {
  prompt(): Promise<unknown>
}

/** What the browser has offered. It is good for one use. */
export const installPrompt = signal<InstallPrompt | null>(null)
/** Installed from this page, just now. */
export const justInstalled = signal(false)

/** The offer comes once, soon after the page has loaded, so this must listen from the start. */
export function listenForInstall(target: EventTarget = window): void {
  target.addEventListener('beforeinstallprompt', (event) => {
    // Without this, Chrome may show a bar of its own over the player.
    event.preventDefault()
    installPrompt.value = event as InstallPrompt
  })
  target.addEventListener('appinstalled', () => {
    installPrompt.value = null
    justInstalled.value = true
  })
}

/** Shows the browser's own question. It needs a tap or a click. */
export async function install(): Promise<void> {
  const offer = installPrompt.value
  installPrompt.value = null
  try {
    await offer?.prompt()
  } catch {
    // Refused by the browser. The section then says where else to look.
  }
}

export type InstallWay = 'open' | 'installed' | 'button' | 'share' | 'https' | 'menu'

export interface InstallFacts {
  offered: boolean
  installed: boolean
  /** The page runs in a window of its own already. */
  standalone: boolean
  secure: boolean
  userAgent: string
  maxTouchPoints: number
}

export function installWay(facts: InstallFacts): InstallWay {
  if (facts.standalone) return 'open'
  if (facts.installed) return 'installed'
  if (facts.offered) return 'button'
  // An iPad says that it is a Mac, but no Mac has a touch screen.
  if (
    /iPhone|iPad|iPod/.test(facts.userAgent) ||
    (facts.userAgent.includes('Macintosh') && facts.maxTouchPoints > 1)
  )
    return 'share'
  return facts.secure ? 'menu' : 'https'
}

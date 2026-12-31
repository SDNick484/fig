import { install, installPrompt, installWay, justInstalled, type InstallWay } from './install'

const HELP: Record<Exclude<InstallWay, 'open' | 'button'>, string> = {
  installed: 'fig is installed. Open it from your home screen or your apps.',
  share:
    'In Safari, open the Share menu and tap Add to Home Screen. Then turn on Open as Web App, and tap Add.',
  https:
    'This browser installs fig only from an address that starts with https://. If you have one for fig, open it there and come back to this page.',
  menu: 'Look for Install in the menu of your browser. If fig is installed already, open it from your home screen or your apps.',
}

/** Not shown in the installed app itself. */
export function InstallSection() {
  const way = installWay({
    offered: installPrompt.value !== null,
    installed: justInstalled.value,
    standalone: window.matchMedia?.('(display-mode: standalone)').matches ?? false,
    secure: window.isSecureContext,
    userAgent: navigator.userAgent,
    maxTouchPoints: navigator.maxTouchPoints,
  })
  if (way === 'open') return null
  return (
    <section class="fig-box" aria-labelledby="fig-settings-install">
      <h3 class="fig-box-head" id="fig-settings-install">
        Install fig
      </h3>
      <div class="fig-box-body">
        {way === 'button' ? (
          <>
            <p>fig gets an icon of its own, and opens without the bars of the browser.</p>
            <button type="button" class="fig-button" onClick={() => void install()}>
              Install
            </button>
          </>
        ) : (
          <p role={way === 'installed' ? 'status' : undefined}>{HELP[way]}</p>
        )}
      </div>
    </section>
  )
}

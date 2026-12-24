import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import type { Profile } from '../api/types'
import { messageOf } from '../profiles/current'
import { useLate } from '../profiles/parts'

const POLL_MS = 10_000
const PATH = '/api/listenbrainz'
const TOKEN_PAGE = 'https://listenbrainz.org/settings/'

export interface Account {
  status: 'none' | 'on' | 'refused' | 'disabled' // disabled: providers are off
  userName: string | null
  waiting: number
  pastPlays: number // not sent, and not asked for
  lastSentAt: number | null
  problem: string | null
}

const plays = (count: number) => `${count.toLocaleString('en-US')} ${count === 1 ? 'play' : 'plays'}`

/**
 * A text field drawn as dots is not taken for a password, so nothing offers to save the
 * token as a login. Where a browser cannot draw that, it gets a real password field.
 */
const tokenType = () =>
  globalThis.CSS?.supports?.('-webkit-text-security', 'disc') ? 'text' : 'password'

/** The token is read from the field and dropped: it is never kept in state or storage. */
function TokenForm({ busy, onToken }: { busy: boolean; onToken: (token: string) => void }) {
  const [filled, setFilled] = useState(false)
  const submit = (event: Event) => {
    event.preventDefault()
    const input = (event.currentTarget as HTMLFormElement).querySelector('input')!
    const token = input.value.trim()
    input.value = ''
    setFilled(false)
    if (token) onToken(token)
  }
  return (
    <form class="fig-profiles-form" onSubmit={submit}>
      <label class="fig-profiles-field">
        User token
        <input
          class="fig-listenbrainz-token"
          type={tokenType()}
          autocomplete="off"
          autocapitalize="off"
          autocorrect="off"
          spellcheck={false}
          data-1p-ignore
          data-lpignore="true"
          data-bwignore
          onInput={(event) => setFilled(event.currentTarget.value.trim() !== '')}
        />
      </label>
      <p class="fig-settings-note">
        A token is a secret code that lets fig add to your history. Copy yours from your{' '}
        <a href={TOKEN_PAGE} target="_blank" rel="noreferrer">
          ListenBrainz settings page
        </a>
        .
      </p>
      <button type="submit" class="fig-button" disabled={busy || !filled}>
        Connect
      </button>
    </form>
  )
}

function Question(props: { busy: boolean; count: number; onNo: () => void; onYes: () => void }) {
  const no = useRef<HTMLButtonElement>(null)
  useEffect(() => no.current?.focus(), [])
  return (
    <div>
      <p>
        Also send {props.count.toLocaleString('en-US')} past{' '}
        {props.count === 1 ? 'play' : 'plays'} to ListenBrainz? These are from before you
        connected.
      </p>
      <div class="fig-profiles-actions">
        <button ref={no} type="button" class="fig-button" onClick={props.onNo}>
          Do not send
        </button>
        <button type="button" class="fig-button" disabled={props.busy} onClick={props.onYes}>
          Send past plays
        </button>
      </div>
    </div>
  )
}

function Disconnect(props: { busy: boolean; onNo: () => void; onYes: () => void }) {
  const no = useRef<HTMLButtonElement>(null)
  useEffect(() => no.current?.focus(), [])
  return (
    <div>
      <p>
        Disconnect from ListenBrainz? fig forgets the token and stops sending. Plays already sent
        stay on ListenBrainz.
      </p>
      <div class="fig-profiles-actions">
        <button type="button" class="fig-button" disabled={props.busy} onClick={props.onYes}>
          Disconnect
        </button>
        <button ref={no} type="button" class="fig-button" onClick={props.onNo}>
          Cancel
        </button>
      </div>
    </div>
  )
}

/** The profile's ListenBrainz account. Give it a key made from the profile's id. */
export function ListenBrainzSection({ profile }: { profile: Profile }) {
  const [account, setAccount] = useState<Account | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState<'checking' | 'saving' | null>(null)
  const [asking, setAsking] = useState<'past' | 'disconnect' | null>(null)
  const [done, setDone] = useState('')
  // Only the answer to the latest request may change the box.
  const latest = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  const known = useRef<Account | null>(null)
  const late = useLate(!account && !loadError)
  const lateCheck = useLate(busy === 'checking')

  const request = useCallback(
    async (path: string, method = 'GET', body?: unknown) => {
      const answer = await api<Account>(path, { method, body, profile: profile.id })
      if (typeof answer?.status !== 'string') {
        throw new ApiError('bad_response', 200, 'The server sent an answer that cannot be read')
      }
      return answer
    },
    [profile.id],
  )

  const keep = useCallback((next: Account) => {
    known.current = next
    setAccount(next)
    setLoadError(null)
  }, [])

  // Looks now, and again in a while if plays wait. `schedule` does only the second part.
  const [look, schedule] = useMemo(() => {
    const schedule = () => {
      clearTimeout(timer.current)
      if (known.current && known.current.waiting > 0) {
        timer.current = window.setTimeout(() => void look(), POLL_MS)
      }
    }
    const look = async () => {
      const mine = ++latest.current
      clearTimeout(timer.current)
      try {
        const next = await request(PATH)
        if (mine !== latest.current) return
        keep(next)
      } catch (error) {
        if (mine !== latest.current) return
        setLoadError(messageOf(error))
      }
      schedule()
    }
    return [look, schedule] as const
  }, [request, keep])

  useEffect(() => {
    void look()
    return () => {
      latest.current += 1
      clearTimeout(timer.current)
    }
  }, [look])

  /** A change. Looking pauses while it runs, so that an older answer cannot undo it. */
  const change = async (
    kind: 'checking' | 'saving',
    work: () => Promise<Account>,
    then: (next: Account) => void,
  ) => {
    const mine = ++latest.current
    clearTimeout(timer.current)
    setBusy(kind)
    setFailure(null)
    setLoadError(null) // no Retry while a change runs: it would overtake the change
    setDone('')
    try {
      const next = await work()
      if (mine !== latest.current) return
      keep(next)
      then(next)
      schedule()
    } catch (error) {
      if (mine !== latest.current) return
      // The token is gone by now, so another try starts with pasting it.
      const again =
        kind === 'checking' && error instanceof ApiError && error.code !== 'bad_token'
          ? ' To try again, paste the token again.'
          : ''
      setFailure(`${messageOf(error).replace(/\.?$/, '.')}${again}`)
      // The answer may have been lost after the change was made.
      void look()
    }
    setBusy(null)
  }

  const connect = (token: string) => {
    setAsking(null)
    void change(
      'checking',
      () => request(PATH, 'PUT', { token }),
      (next) => setAsking(next.status === 'on' && next.pastPlays > 0 ? 'past' : null),
    )
  }
  const sendPast = () =>
    void change(
      'saving',
      () => request(`${PATH}/past`, 'POST'),
      () => setAsking(null),
    )
  const disconnect = () =>
    void change(
      'saving',
      () => request(PATH, 'DELETE'),
      () => {
        setAsking(null)
        setDone('Disconnected. Plays already sent stay on ListenBrainz.')
      },
    )

  const connected = !!account?.userName
  return (
    <section class="fig-box" aria-labelledby="fig-settings-listenbrainz">
      <h3 class="fig-box-head" id="fig-settings-listenbrainz">
        ListenBrainz
      </h3>
      <div class="fig-box-body fig-listenbrainz-body">
        <p>
          ListenBrainz is a free website that keeps a history of the music you listen to. When it
          is connected, fig sends it each song you play: the title, artist, album, length, music
          database IDs, and when it started.
        </p>
        <p class="fig-settings-note">This connection is for {profile.name}’s profile only.</p>
        {late && <p role="status">Loading ListenBrainz…</p>}
        {loadError && (
          <div>
            <p role="alert">ListenBrainz settings could not be loaded. {loadError}</p>
            <button type="button" class="fig-button" onClick={() => void look()}>
              Retry
            </button>
          </div>
        )}
        {account?.problem && <p role="alert">{account.problem}</p>}
        {account && connected && (
          <div>
            <p>
              Connected as <strong>{account.userName}</strong>
            </p>
            <p>
              {account.lastSentAt === null
                ? 'Nothing has been sent yet.'
                : `Last sent: ${new Date(account.lastSentAt * 1000).toLocaleString()}`}
            </p>
            <p>
              {account.waiting === 0
                ? 'No plays wait to be sent.'
                : `${plays(account.waiting)} ${account.waiting === 1 ? 'waits' : 'wait'} to be sent.`}
            </p>
          </div>
        )}
        {failure && <p role="alert">{failure}</p>}
        <p role="status">{lateCheck ? 'Checking the token…' : done}</p>
        {(account?.status === 'none' || account?.status === 'refused') && (
          <TokenForm busy={busy !== null} onToken={connect} />
        )}
        {account?.status === 'on' &&
          account.pastPlays > 0 &&
          (asking === 'past' ? (
            <Question
              busy={busy !== null}
              count={account.pastPlays}
              onNo={() => setAsking(null)}
              onYes={sendPast}
            />
          ) : (
            <button type="button" class="fig-button" onClick={() => setAsking('past')}>
              Send past plays…
            </button>
          ))}
        {connected &&
          (asking === 'disconnect' ? (
            <Disconnect busy={busy !== null} onNo={() => setAsking(null)} onYes={disconnect} />
          ) : (
            <button type="button" class="fig-button" onClick={() => setAsking('disconnect')}>
              Disconnect
            </button>
          ))}
      </div>
    </section>
  )
}

import { signal } from '@preact/signals'
import { persistedSignal } from '../storage'

/** The chosen profile, kept in browser storage. */
export const profileId = persistedSignal<number | null>('fig.profileId', null, (value) =>
  typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : undefined,
)

/** Access wants a new login. LoginBanner shows it, and the next good answer clears it. */
export const loginNeeded = signal(false)

/**
 * `code` is the server's, or one of 'network' (status 0), 'login_needed',
 * 'bad_response', and 'http_error' (an error without the usual body).
 */
export class ApiError extends Error {
  readonly code: string
  readonly status: number
  /** What the error body holds beside `error`, such as the `revision` of a 409. */
  readonly details?: Record<string, unknown>

  constructor(code: string, status: number, message: string, details?: Record<string, unknown>) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.details = details
  }
}

function needLogin(status: number): ApiError {
  loginNeeded.value = true
  return new ApiError('login_needed', status, 'Sign in again')
}

async function serverError(response: Response): Promise<ApiError> {
  try {
    const { error, ...rest } = (await response.json()) as {
      error: { code: string; message: string }
    } & Record<string, unknown>
    if (typeof error.code === 'string') {
      const details = Object.keys(rest).length > 0 ? rest : undefined
      return new ApiError(error.code, response.status, error.message, details)
    }
  } catch {
    // Not the server's error body.
  }
  return new ApiError('http_error', response.status, `The request failed (${response.status})`)
}

interface ApiInit {
  method?: string
  body?: unknown
  /** A body that is sent as it is, such as an image. */
  raw?: Blob
  /** The profile to act for, when it is not the one chosen now. */
  profile?: number
  /** Lets the request outlive the page. */
  keepalive?: boolean
  /** Ends the request, which then fails like one with no network. */
  signal?: AbortSignal
}

/** One request with the login handling every call shares. Gives a 2xx answer or throws ApiError. */
async function send(path: string, init: ApiInit): Promise<Response> {
  // With this header, Access answers 401 in place of a redirect, where that is enabled.
  const headers: Record<string, string> = { 'X-Requested-With': 'XMLHttpRequest' }
  const profile = init.profile ?? profileId.value
  if (profile !== null) headers['X-Fig-Profile'] = String(profile)
  if (init.body !== undefined) headers['Content-Type'] = 'application/json'
  if (init.raw) headers['Content-Type'] = init.raw.type || 'application/octet-stream'

  let response: Response
  try {
    response = await fetch(path, {
      method: init.method ?? 'GET',
      headers,
      body: init.raw ?? (init.body === undefined ? undefined : JSON.stringify(init.body)),
      redirect: 'manual',
      ...(init.keepalive && { keepalive: true }),
      ...(init.signal && { signal: init.signal }),
    })
  } catch {
    throw new ApiError('network', 0, 'The server cannot be reached')
  }

  // The API never redirects, so a redirect is a login page. It cannot be read.
  if (response.type === 'opaqueredirect') throw needLogin(response.status)

  // A page where JSON belongs is a login page too, unless a proxy is reporting a fault.
  const page = response.headers.get('Content-Type')?.startsWith('text/html') ?? false
  if (page && response.status < 500) throw needLogin(response.status)
  if (response.status === 401) {
    const error = await serverError(response)
    if (error.code === 'http_error') throw needLogin(401)
    loginNeeded.value = true
    throw error
  }

  if (!response.ok) throw await serverError(response)
  loginNeeded.value = false
  return response
}

/** Call the API. `path` starts with /api/. A 204 gives undefined. Throws ApiError. */
export async function api<T>(path: string, init: ApiInit = {}): Promise<T> {
  const response = await send(path, init)
  if (response.status === 204) return undefined as T
  try {
    return (await response.json()) as T
  } catch {
    throw new ApiError('bad_response', response.status, 'The server sent an answer that cannot be read')
  }
}

/** GET an answer that is not JSON, with the same login handling as api(). Throws ApiError. */
export async function apiBytes(
  path: string,
): Promise<{ status: number; retryAfter: string | null; bytes: Uint8Array }> {
  const response = await send(path, {})
  let buffer: ArrayBuffer
  try {
    buffer = await response.arrayBuffer()
  } catch {
    throw new ApiError('network', 0, 'The server cannot be reached')
  }
  return {
    status: response.status,
    retryAfter: response.headers.get('Retry-After'),
    bytes: new Uint8Array(buffer),
  }
}

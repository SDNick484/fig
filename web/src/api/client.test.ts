import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { api, ApiError, loginNeeded, profileId } from './client'

const fetchMock = vi.fn<typeof fetch>()

function answer(body: string | null, status = 200, type = 'application/json'): Response {
  return new Response(body, { status, headers: body === null ? {} : { 'Content-Type': type } })
}

function sent(): { path: unknown; init: RequestInit; headers: Headers } {
  const [path, init = {}] = fetchMock.mock.calls[0]!
  return { path, init, headers: new Headers(init.headers) }
}

async function failure(request: Promise<unknown>): Promise<ApiError> {
  const error = await request.then(
    () => undefined,
    (e: unknown) => e,
  )
  expect(error).toBeInstanceOf(ApiError)
  return error as ApiError
}

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  profileId.value = null
  loginNeeded.value = false
})

afterEach(() => {
  fetchMock.mockReset()
  vi.unstubAllGlobals()
})

describe('the request', () => {
  test('asks for no redirect and says it is a script, so that Access answers 401', async () => {
    fetchMock.mockResolvedValue(answer('{"a":1}'))
    await expect(api('/api/tracks')).resolves.toEqual({ a: 1 })
    expect(sent().path).toBe('/api/tracks')
    expect(sent().init.method).toBe('GET')
    expect(sent().init.redirect).toBe('manual')
    expect(sent().headers.get('X-Requested-With')).toBe('XMLHttpRequest')
  })

  test('names the profile only when one is chosen', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(answer('{}')))
    await api('/api/profiles')
    expect(sent().headers.has('X-Fig-Profile')).toBe(false)
    fetchMock.mockClear()
    profileId.value = 3
    await api('/api/profiles')
    expect(sent().headers.get('X-Fig-Profile')).toBe('3')
  })

  test('can act for another profile, and outlive the page', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(answer('{}')))
    profileId.value = 3
    await api('/api/device/state', { method: 'PUT', body: {}, profile: 2, keepalive: true })
    expect(sent().headers.get('X-Fig-Profile')).toBe('2')
    expect(sent().init.keepalive).toBe(true)
    fetchMock.mockClear()
    await api('/api/device/state')
    expect(sent().init).not.toHaveProperty('keepalive')
  })

  test('sends the body as JSON', async () => {
    fetchMock.mockResolvedValue(answer('{}'))
    await api('/api/playlists', { method: 'POST', body: { name: 'Morning' } })
    expect(sent().init.method).toBe('POST')
    expect(sent().init.body).toBe('{"name":"Morning"}')
    expect(sent().headers.get('Content-Type')).toBe('application/json')
  })
})

describe('the answer', () => {
  test('204 gives nothing', async () => {
    fetchMock.mockResolvedValue(answer(null, 204))
    await expect(api('/api/playlists/1', { method: 'DELETE' })).resolves.toBeUndefined()
  })

  test('an error carries the code and the status', async () => {
    fetchMock.mockResolvedValue(
      answer('{"error":{"code":"conflict","message":"Changed elsewhere"}}', 409),
    )
    const error = await failure(api('/api/playlists/1'))
    expect([error.code, error.status, error.message]).toEqual(['conflict', 409, 'Changed elsewhere'])
    expect(loginNeeded.value).toBe(false)
  })

  test('an error without the usual body still has a code', async () => {
    fetchMock.mockResolvedValue(answer('oops', 500, 'text/plain'))
    const error = await failure(api('/api/tracks'))
    expect([error.code, error.status]).toEqual(['http_error', 500])
  })

  test('a success that is not JSON is an error', async () => {
    fetchMock.mockResolvedValue(answer('{broken'))
    expect((await failure(api('/api/tracks'))).code).toBe('bad_response')
  })

  test('401 asks for a new login', async () => {
    fetchMock.mockResolvedValue(answer('', 401, 'text/plain'))
    const error = await failure(api('/api/tracks'))
    expect([error.code, error.status]).toEqual(['login_needed', 401])
    expect(loginNeeded.value).toBe(true)
  })

  test('a redirect to a login page on another origin asks for a new login', async () => {
    // What fetch gives with redirect: "manual": no status, no headers, no body.
    fetchMock.mockResolvedValue({
      type: 'opaqueredirect',
      status: 0,
      ok: false,
      headers: new Headers(),
    } as Response)
    const error = await failure(api('/api/tracks'))
    expect([error.code, error.status]).toEqual(['login_needed', 0])
    expect(loginNeeded.value).toBe(true)
  })

  test('an HTML page where JSON belongs asks for a new login', async () => {
    fetchMock.mockResolvedValue(answer('<!doctype html>', 200, 'text/html; charset=utf-8'))
    expect((await failure(api('/api/tracks'))).code).toBe('login_needed')
    expect(loginNeeded.value).toBe(true)
  })

  test('an HTML page from a broken proxy does not', async () => {
    fetchMock.mockResolvedValue(answer('<h1>Bad gateway</h1>', 502, 'text/html'))
    expect((await failure(api('/api/tracks'))).code).toBe('http_error')
    expect(loginNeeded.value).toBe(false)
  })

  test('no network is an error with status 0, and no login is asked for', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const error = await failure(api('/api/tracks'))
    expect([error.code, error.status]).toEqual(['network', 0])
    expect(loginNeeded.value).toBe(false)
  })

  test('a good answer after a new login clears the flag', async () => {
    loginNeeded.value = true
    fetchMock.mockResolvedValue(answer('{}'))
    await api('/api/health')
    expect(loginNeeded.value).toBe(false)
  })
})

describe('what an error carries beside `error`', () => {
  test('is kept as details', async () => {
    fetchMock.mockResolvedValue(
      answer('{"error":{"code":"bad_rule","message":"No"},"term":null,"revision":4}', 400),
    )
    const error = await failure(api('/api/smart'))
    expect(error.details).toEqual({ term: null, revision: 4 })
  })

  test('is undefined when there is nothing', async () => {
    fetchMock.mockResolvedValue(answer('{"error":{"code":"gone","message":"No"}}', 404))
    expect((await failure(api('/api/x'))).details).toBeUndefined()
  })
})

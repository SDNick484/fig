import { computed, signal } from '@preact/signals'
import { api, ApiError, profileId } from '../api/client'
import type { Profile, ProfileSettings } from '../api/types'

// The profiles, as the server last told them. Everything that shows who is
// listening reads `currentProfile`; the gate keeps the list fresh.

export interface ProfileList {
  profiles: Profile[]
  suggestedId: number | null
}

export interface ProfileChanges {
  name?: string
  color?: string
  settings?: ProfileSettings
  /** null removes the saved address. */
  email?: string | null
}

export const profileList = signal<ProfileList | null>(null)

/** Why the list could not be loaded, or null. */
export const profilesError = signal<string | null>(null)

/** The chosen profile, or null while there is none or the list is not there yet. */
export const currentProfile = computed(
  () => profileList.value?.profiles.find((profile) => profile.id === profileId.value) ?? null,
)

export const messageOf = (error: unknown): string =>
  error instanceof ApiError ? error.message : 'Something went wrong'

// Only the latest request may change the list. A change made here counts as newer
// than any list still on its way.
let latest = 0

export async function refreshProfiles(): Promise<void> {
  const mine = ++latest
  profilesError.value = null
  try {
    const answer = await api<Partial<ProfileList>>('/api/profiles')
    if (mine !== latest) return
    // An answer without a list says nothing about who exists.
    if (!Array.isArray(answer.profiles)) throw new ApiError('bad_response', 200, 'The list is missing')
    profileList.value = { profiles: answer.profiles, suggestedId: answer.suggestedId ?? null }
    if (profileId.value !== null && currentProfile.value === null) profileId.value = null
  } catch (error) {
    if (mine === latest) profilesError.value = messageOf(error)
  }
}

function keep(change: (profiles: Profile[]) => Profile[]): void {
  latest += 1
  const list = profileList.value
  if (list) profileList.value = { ...list, profiles: change(list.profiles) }
}

export async function createProfile(name: string, color: string): Promise<Profile> {
  const made = await api<Profile>('/api/profiles', { method: 'POST', body: { name, color } })
  keep((profiles) => [...profiles.filter((profile) => profile.id !== made.id), made])
  return made
}

// One change at a time, so that the answers arrive in the order they were made.
let queue: Promise<unknown> = Promise.resolve()

export function updateProfile(id: number, changes: ProfileChanges): Promise<void> {
  const send = async () => {
    const saved = await api<Profile>(`/api/profiles/${id}`, { method: 'PATCH', body: changes })
    keep((profiles) => profiles.map((profile) => (profile.id === id ? saved : profile)))
  }
  const done = queue.then(send)
  queue = done.catch(() => {})
  return done
}

export async function deleteProfile(id: number, name: string): Promise<void> {
  await api(`/api/profiles/${id}?confirm=${encodeURIComponent(name)}`, { method: 'DELETE' })
  keep((profiles) => profiles.filter((profile) => profile.id !== id))
  if (profileId.value === id) profileId.value = null
}

/** For tests. */
export function forgetProfiles(): void {
  latest += 1
  queue = Promise.resolve()
  profileList.value = null
  profilesError.value = null
}

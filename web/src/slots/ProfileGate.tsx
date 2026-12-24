import type { ComponentChildren } from 'preact'

// Stands around the whole app, to ask who is listening. Replace this with
// `export { ProfileGate } from '../profiles/ProfileGate'`. Keep the children
// mounted while asking, so that nothing is lost behind the question.
export function ProfileGate({ children }: { children: ComponentChildren }) {
  return <>{children}</>
}

import type { Working } from './working'

const STEPS = 20

/**
 * Call push() with the state before a sort, clear, remove, move, add, or replace.
 * To undo, dispatch { type: 'restore', snapshot } with what undo() returns.
 */
export class Undo {
  #snapshots: Working[] = []

  // apply() never changes a state in place, so keeping the reference is enough.
  push(w: Working): void {
    this.#snapshots.push(w)
    if (this.#snapshots.length > STEPS) this.#snapshots.shift()
  }

  undo(): Working | null {
    return this.#snapshots.pop() ?? null
  }
}

// jsdom has no ResizeObserver and lays nothing out. This one gives every observed
// element the size below, and resize() lets a test change the size of one element.

export const DEFAULT_SIZE = { width: 1024, height: 600 }

const observers = new Set<TestResizeObserver>()

export class TestResizeObserver implements ResizeObserver {
  private readonly elements = new Set<Element>()

  constructor(private readonly callback: ResizeObserverCallback) {
    observers.add(this)
  }

  observe(element: Element): void {
    this.elements.add(element)
    this.report(element, DEFAULT_SIZE.width, DEFAULT_SIZE.height)
  }

  unobserve(element: Element): void {
    this.elements.delete(element)
  }

  disconnect(): void {
    this.elements.clear()
    observers.delete(this)
  }

  watches(element: Element): boolean {
    return this.elements.has(element)
  }

  report(element: Element, width: number, height: number): void {
    const contentRect = { x: 0, y: 0, top: 0, left: 0, right: width, bottom: height, width, height }
    const entry = { target: element, contentRect } as unknown as ResizeObserverEntry
    this.callback([entry], this)
  }
}

/** Tell whoever observes this element that it now has this size. Wrap it in act(). */
export function resize(element: Element, width: number, height: number): void {
  for (const observer of observers) {
    if (observer.watches(element)) observer.report(element, width, height)
  }
}

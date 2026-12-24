import { vi } from 'vitest'

// Shared by the tests of this folder: canned answers, and a canvas that records.

export const fetchMock = vi.fn<typeof fetch>()

export function ready(...rgb: number[]): Response {
  return new Response(new Uint8Array(rgb.length ? rgb : [255, 0, 0, 0, 0, 255]), {
    headers: { 'Content-Type': 'application/octet-stream' },
  })
}

export function pending(seconds = '3'): Response {
  return new Response(null, { status: 202, headers: { 'Retry-After': seconds } })
}

export function failed(status: number, code: string): Response {
  return new Response(JSON.stringify({ error: { code, message: code } }), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function paths(): string[] {
  return fetchMock.mock.calls.map(([path]) => path as string)
}

/** jsdom has no canvas. Returns the images put on any canvas, with the size of each. */
export function recordCanvases() {
  const drawn: { canvas: HTMLCanvasElement; width: number; height: number }[] = []
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (
    this: HTMLCanvasElement,
  ) {
    return {
      createImageData: (width: number, height: number) => ({
        width,
        height,
        data: new Uint8ClampedArray(width * height * 4),
      }),
      putImageData: ({ width, height }: ImageData) => drawn.push({ canvas: this, width, height }),
      clearRect: () => {},
    } as unknown as CanvasRenderingContext2D
  } as never)
  return drawn
}

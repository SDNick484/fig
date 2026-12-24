// Ported from Strawberry, src/moodbar/moodbarrenderer.cpp at commit 2bc1a0c94.
// This file was part of Clementine.
// Copyright 2012, David Sansome <me@davidsansome.com>
// SPDX-License-Identifier: GPL-3.0-or-later

import { hsvToRgb, rgbToHsv, type Rgb } from './colors'

/**
 * One color for each of `width` columns: the average of the samples it covers.
 * With fewer samples than columns, each column takes the sample it starts on.
 * (The C++ leaves some columns near the end black there.)
 */
export function screenColors(colors: readonly Rgb[], width: number): Rgb[] {
  return Array.from({ length: width }, (_, x) => {
    const start = Math.floor((x * colors.length) / width)
    const end = Math.max(start + 1, Math.floor(((x + 1) * colors.length) / width))
    let r = 0
    let g = 0
    let b = 0
    for (let i = start; i < end; i++) {
      r += colors[i]![0]
      g += colors[i]![1]
      b += colors[i]![2]
    }
    const n = end - start
    return [Math.trunc(r / n), Math.trunc(g / n), Math.trunc(b / n)]
  })
}

/** RGBA pixels of the bar, mirrored from the top and bottom edges to a full color middle row. */
export function moodbarPixels(colors: readonly Rgb[], width: number, height: number): Uint8ClampedArray {
  const pixels = new Uint8ClampedArray(width * height * 4)
  const half = Math.floor(height / 2)
  const f32 = Math.fround

  // How much of the saturation each row keeps, and of the distance from white.
  const rows = Array.from({ length: half + 1 }, (_, y) => {
    const coeff = half > 0 ? f32(y / half) : 1
    const coeff2 = f32(1 - f32(f32(1 - coeff) * f32(1 - coeff)))
    return [f32(1 - f32(1 - coeff) / 2), f32(1 - f32(1 - coeff2) / 2)] as const
  })

  screenColors(colors, width).forEach((color, x) => {
    const [h, s, v] = rgbToHsv(color)
    rows.forEach(([saturation, brightness], y) => {
      const rgb = hsvToRgb(
        h,
        Math.trunc(f32(s * saturation)),
        Math.trunc(f32(255 - f32(f32(255 - v) * brightness))),
      )
      for (const row of [y, height - 1 - y]) {
        const at = (row * width + x) * 4
        pixels.set(rgb, at)
        pixels[at + 3] = 255
      }
    })
  })
  return pixels
}

/** Paint the whole canvas, at its own pixel size. No colors clears it. */
export function drawMoodbar(canvas: HTMLCanvasElement, colors: readonly Rgb[]): void {
  const context = canvas.getContext('2d')
  if (!context) return
  const { width, height } = canvas
  if (colors.length === 0 || width === 0 || height === 0) {
    context.clearRect(0, 0, width, height)
    return
  }
  const image = context.createImageData(width, height)
  image.data.set(moodbarPixels(colors, width, height))
  context.putImageData(image, 0, 0)
}

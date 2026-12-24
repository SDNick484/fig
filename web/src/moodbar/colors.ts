// Ported from Strawberry, src/moodbar/moodbarrenderer.cpp at commit 2bc1a0c94.
// This file was part of Clementine.
// Copyright 2012, David Sansome <me@davidsansome.com>
// SPDX-License-Identifier: GPL-3.0-or-later
//
// The color math follows Qt's qcolor.cpp: channels in 16 bits, single precision
// floats, and hue() cut to whole degrees.

import type { ProfileSettings } from '../api/types'

export type MoodbarStyle = ProfileSettings['moodbarStyle']
/** Red, green, and blue, 0 to 255. */
export type Rgb = readonly [number, number, number]

/** The highlight color of the system style: --bar in theme.css. */
export const SYSTEM_HIGHLIGHT: Rgb = [0x44, 0x70, 0xa8]

const MAX16 = 65535
const f32 = Math.fround
/** qRound for a float that is not negative. */
const round = (value: number) => Math.floor(f32(value + 0.5))
const to16 = (value: number) => f32((value * 257) / MAX16)
const to8 = (value: number) => (value - (value >> 8) + 128) >> 8
const channel = (value: number) => to8(round(f32(value * MAX16)))

/** QColor::getHsv. Gray has hue -1. */
export function rgbToHsv([red, green, blue]: Rgb): [number, number, number] {
  const max = Math.max(red, green, blue)
  const delta8 = max - Math.min(red, green, blue)
  if (delta8 === 0) return [-1, 0, max]
  const r = to16(red)
  const g = to16(green)
  const b = to16(blue)
  const delta = f32(to16(max) - to16(max - delta8))
  let hue: number
  if (red === max) hue = f32(f32(g - b) / delta)
  else if (green === max) hue = f32(2 + f32(f32(b - r) / delta))
  else hue = f32(4 + f32(f32(r - g) / delta))
  hue = f32(hue * 60)
  if (hue < 0) hue = f32(hue + 360)
  const saturation = to8(round(f32(f32(delta / to16(max)) * MAX16)))
  return [Math.floor(round(f32(hue * 100)) / 100), saturation, max]
}

/** QColor::fromHsv, read back as red, green, and blue. */
export function hsvToRgb(hue: number, saturation: number, value: number): Rgb {
  if (saturation === 0 || hue < 0) return [value, value, value]
  const h = f32((hue * 100) / 6000)
  const s = to16(saturation)
  const v = to16(value)
  const i = Math.floor(h)
  const f = f32(h - i)
  const high = channel(v)
  const low = channel(f32(v * f32(1 - s)))
  if (i % 2 === 1) {
    const falling = channel(f32(v * f32(1 - f32(s * f))))
    if (i === 1) return [falling, high, low]
    if (i === 3) return [low, falling, high]
    return [high, low, falling]
  }
  const rising = channel(f32(v * f32(1 - f32(s * f32(1 - f)))))
  if (i === 0) return [high, rising, low]
  if (i === 2) return [low, high, rising]
  return [rising, low, high]
}

interface StyleProperties {
  threshold: number
  start: number
  delta: number
  /** Percentages of each sample's saturation and value. */
  sat: number
  val: number
}

function properties(style: MoodbarStyle, samples: number, highlight: Rgb): StyleProperties {
  const unit = Math.trunc(samples / 360)
  switch (style) {
    case 'angry':
      return { threshold: unit * 9, start: 45, delta: -45, sat: 200, val: 100 }
    case 'frozen':
      return { threshold: unit, start: 140, delta: 160, sat: 50, val: 100 }
    case 'happy':
      return { threshold: unit * 2, start: 0, delta: 359, sat: 150, val: 250 }
    case 'normal':
      return { threshold: unit * 3, start: 0, delta: 359, sat: 100, val: 100 }
    case 'system': {
      const [hue, saturation, value] = rgbToHsv(highlight)
      return {
        threshold: unit * 3,
        start: (hue - 20 + 360) % 360,
        delta: 20,
        sat: saturation,
        val: Math.trunc(value / 2),
      }
    }
  }
}

const scale = (value: number, percent: number) => Math.min(255, Math.trunc((value * percent) / 100))

/** The color of each sample of a moodbar (three bytes each), in the given style. */
export function moodColors(data: Uint8Array, style: MoodbarStyle, highlight: Rgb): Rgb[] {
  const samples = Math.trunc(data.length / 3)
  const { threshold, start, delta, sat, val } = properties(style, samples, highlight)

  // Count the hues, and how many of them have more samples than the threshold.
  const counts = new Array<number>(360).fill(0)
  let total = 0
  const hsv = Array.from({ length: samples }, (_, i) => {
    const color = rgbToHsv([data[i * 3]!, data[i * 3 + 1]!, data[i * 3 + 2]!])
    const hue = Math.max(0, color[0])
    if (counts[hue] === threshold) total++
    counts[hue]!++
    return color
  })
  total = Math.max(total, 1)

  // Spread those hues evenly over the style's range.
  let step = 0
  const hues = counts.map((count) => {
    const used = count > threshold ? step++ : step
    return (Math.trunc((used * delta) / total) + start) % 360
  })

  return hsv.map(([hue, saturation, value]) =>
    hsvToRgb(
      Math.min(359, Math.max(0, hues[Math.max(0, hue)]!)),
      scale(saturation, sat),
      scale(value, val),
    ),
  )
}

import { describe, expect, test } from 'vitest'
import { hsvToRgb, moodColors, rgbToHsv, SYSTEM_HIGHLIGHT, type MoodbarStyle, type Rgb } from './colors'

// The expected values below are worked out by hand from Strawberry's
// moodbarrenderer.cpp and Qt's qcolor.cpp, not produced by this code.
//
// Qt keeps channels in 16 bits (x * 257) and reads one back as
// qt_div_257(x) = (x - (x >> 8) + 128) >> 8. hue() is a hundredth of a degree,
// rounded, then cut to whole degrees. Gray has hue -1.

const RED: Rgb = [255, 0, 0] // hue 0, saturation 255, value 255
const BLUE: Rgb = [0, 0, 255] // hue 240, saturation 255, value 255
// max 200, min 50: saturation .75 * 65535 = 49151 -> 191, value 200,
// hue (2 + (100 - 50) / 150) * 60 = 140
const GREEN: Rgb = [50, 200, 100]
const GRAY: Rgb = [128, 128, 128] // hue -1, saturation 0, value 128

function bytes(...runs: [Rgb, number][]): Uint8Array {
  return new Uint8Array(runs.flatMap(([color, count]) => Array.from({ length: count }, () => color).flat()))
}

// 720 samples, so n / 360 is 2.
const INPUT = bytes([RED, 360], [BLUE, 339], [GREEN, 18], [GRAY, 3])
// Where one of each color is in the output.
const AT = { red: 0, blue: 360, green: 699, gray: 717 }

function four(style: MoodbarStyle): Record<keyof typeof AT, Rgb> {
  const colors = moodColors(INPUT, style, SYSTEM_HIGHLIGHT)
  expect(colors).toHaveLength(720)
  return {
    red: colors[AT.red]!,
    blue: colors[AT.blue]!,
    green: colors[AT.green]!,
    gray: colors[AT.gray]!,
  }
}

// The histogram counts gray at hue 0, so it holds hue 0: 363, hue 140: 18,
// and hue 240: 339. A hue with more than `threshold` samples takes the next
// step, of `range * step / total` (cut toward zero), from the range's start.
describe('the five styles, for 720 samples', () => {
  test('normal: threshold 6, hues 0 to 359, saturation and value kept', () => {
    // All three hues are above 6: 0, 1 * 359 / 3 = 119, 2 * 359 / 3 = 239.
    expect(four('normal')).toEqual({
      red: [255, 0, 0],
      // h 239/60 = 3 + .98333: g = 65535 * .016667 = 1092 -> 4
      blue: [0, 4, 255],
      // h 119, s 191, v 200: p = 51400 * 64/255 = 12900 -> 50,
      // q = 51400 * (1 - .749020 * .983333) = 13542 -> 53
      green: [53, 200, 50],
      gray: [128, 128, 128],
    })
  })

  test('angry: threshold 18, hues 45 down to 0, saturation doubled', () => {
    // 18 samples are not more than 18, so two hues count. Hue 0 takes step 0:
    // 45. Hue 140 stays on step 1: 1 * -45 / 2 = -22 (toward zero), 23.
    // Hue 240 takes step 1: 23 too.
    expect(four('angry')).toEqual({
      // h 45: g = 65535 * .75 = 49151 -> 191
      red: [255, 191, 0],
      // h 23: g = 65535 * 23/60 = 25122 -> 98
      blue: [255, 98, 0],
      // s 191 * 200 / 100 = 382 -> 255, v 200: g = 51400 * 23/60 = 19703 -> 77
      green: [200, 77, 0],
      gray: [128, 128, 128],
    })
  })

  test('frozen: threshold 2, hues 140 to 300, saturation halved', () => {
    // Three hues: 140, 160 / 3 + 140 = 193, 320 / 3 + 140 = 246.
    expect(four('frozen')).toEqual({
      // h 140, s 127, v 255: r = 32896 -> 128, b = 43776 -> 170
      red: [128, 255, 170],
      // h 246: r = 65535 * (1 - 127/255 * .9) = 36160 -> 141
      blue: [141, 128, 255],
      // h 193, s 95, v 200: r = 51400 * 160/255 = 32251 -> 125,
      // g = 51400 * (1 - 95/255 * .216667) = 47251 -> 184
      green: [125, 184, 200],
      gray: [128, 128, 128],
    })
  })

  test('happy: threshold 4, hues 0 to 359, saturation 150%, value 250%', () => {
    // Hues 0, 119, 239. Gray's value 128 * 250 / 100 = 320 -> 255.
    expect(four('happy')).toEqual({
      red: [255, 0, 0],
      blue: [0, 4, 255],
      // h 119, s 255, v 255: r = 65535 * .016667 = 1092 -> 4
      green: [4, 255, 0],
      gray: [255, 255, 255],
    })
  })

  test('system: the bar color, #4470a8', () => {
    // #4470a8 has value 168, saturation 100/168 -> 152, and hue
    // (4 + (68 - 112) / 100) * 60 = 213.6 -> 213. So the range is 193 to 213,
    // saturation 152%, value 168 / 2 = 84%. Hues: 193, 20 / 3 + 193 = 199,
    // 40 / 3 + 193 = 206.
    expect(SYSTEM_HIGHLIGHT).toEqual([0x44, 0x70, 0xa8])
    expect(four('system')).toEqual({
      // h 193, v 255 * 84 / 100 = 214: g = 54998 * (1 - .216667) = 43082 -> 168
      red: [0, 168, 214],
      // h 206: g = 54998 * (1 - .433333) = 31166 -> 121
      blue: [0, 121, 214],
      // h 199, v 200 * 84 / 100 = 168: g = 43176 * (1 - .316667) = 29504 -> 115
      green: [0, 115, 168],
      // v 128 * 84 / 100 = 107
      gray: [107, 107, 107],
    })
  })
})

test('gray counts as hue 0', () => {
  // Threshold 6. 4 red and 4 gray make 8 at hue 0, so two hues count and blue
  // moves to 1 * 359 / 2 = 179. Without the gray, blue would be the only one
  // above the threshold and land on 0.
  const colors = moodColors(bytes([RED, 4], [GRAY, 4], [BLUE, 712]), 'normal', SYSTEM_HIGHLIGHT)
  // h 179 = 2 + .98333: b = 65535 * .98333 = 64443 -> 251
  expect(colors[8]).toEqual([0, 255, 251])
})

test('501 bytes, 167 samples, gives a threshold of 0', () => {
  // Every hue present counts: red 0, blue 1 * 359 / 2 = 179.
  const colors = moodColors(bytes([RED, 100], [BLUE, 67]), 'normal', SYSTEM_HIGHLIGHT)
  expect(colors).toHaveLength(167)
  expect(colors[0]).toEqual([255, 0, 0])
  expect(colors[166]).toEqual([0, 255, 251])
})

test('no data gives no colors, and a torn last sample is left out', () => {
  expect(moodColors(new Uint8Array(0), 'normal', SYSTEM_HIGHLIGHT)).toEqual([])
  expect(moodColors(new Uint8Array(5), 'normal', SYSTEM_HIGHLIGHT)).toHaveLength(1)
})

test('HSV the way Qt does it', () => {
  expect(rgbToHsv(GRAY)).toEqual([-1, 0, 128])
  expect(rgbToHsv(GREEN)).toEqual([140, 191, 200])
  expect(rgbToHsv([0x44, 0x70, 0xa8])).toEqual([213, 152, 168])
  expect(hsvToRgb(-1, 0, 7)).toEqual([7, 7, 7])
  // h 300 = 5 + 0: red is v, green is p, blue is q = v.
  expect(hsvToRgb(300, 255, 255)).toEqual([255, 0, 255])
})

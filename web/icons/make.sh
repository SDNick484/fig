#!/bin/sh
# Makes the PNG icons in web/public/ from web/public/icon.svg, the only source.
# Needs rsvg-convert (librsvg) and magick (ImageMagick 7). Run it after changing the SVG,
# and commit the PNG files. For another ground or size: GROUND='#ffffff' APPLE_SCALE=80 make.sh
set -eu

public=$(dirname "$0")/../public
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The "any" icons and the favicon are the SVG as it is, transparent where it is. The maskable
# and the Apple icon need an opaque ground to the corners, as those systems cut the corners
# themselves, so the drawing is laid on GROUND in the middle, at a percent of the width of
# its own for each.
#
# The farthest point of the drawing is 300 of the SVG's 512 units from the middle. The
# maskable safe zone is a circle with 40% of the width as its radius, so at most 68 percent
# keeps all of it inside (tests/test_home_screen.py checks it). The Apple icon only has its
# corners rounded, so it can be larger.
ground=${GROUND:-#d9e5f4}
maskable_scale=${MASKABLE_SCALE:-68}
apple_scale=${APPLE_SCALE:-84}

# save FILE NAME PNG_TYPE
save() {
  magick "$1" -strip -define png:exclude-chunks=date,time "$3:$public/$2"
}

# plain SIZE NAME
plain() {
  rsvg-convert -w "$1" -h "$1" -o "$work/$2" "$public/icon.svg"
  save "$work/$2" "$2" PNG32
}

# grounded SIZE NAME PNG_TYPE SCALE
grounded() {
  art=$(($1 * $4 / 100))
  rsvg-convert -w "$art" -h "$art" -o "$work/art.png" "$public/icon.svg"
  magick -size "$1x$1" "xc:$ground" "$work/art.png" -gravity center -composite -depth 8 "$work/$2"
  save "$work/$2" "$2" "$3"
}

plain 192 icon-192.png
plain 512 icon-512.png
grounded 512 icon-maskable-512.png PNG32 "$maskable_scale"
# No transparency: iOS paints transparent pixels black.
grounded 180 apple-touch-icon.png PNG24 "$apple_scale"

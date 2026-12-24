// Sets data-theme on <html> before the first paint, so that a dark page never flashes
// white. A plain script of its own, because the content security policy refuses inline
// ones, and written in old JavaScript that must not throw.
/* eslint-disable @typescript-eslint/no-unused-vars -- old JavaScript names what it catches */
;(function () {
  'use strict'
  var root = document.documentElement
  var media = null
  var choice = 'auto'

  // The browser's own bars take the color of the pane headers, once the styles are in.
  function color() {
    try {
      var meta = document.querySelector('meta[name="theme-color"]')
      var chrome = window.getComputedStyle(root).getPropertyValue('--chrome').trim()
      if (meta && chrome) meta.setAttribute('content', chrome)
    } catch (e) {
      // The bars keep the browser's color.
    }
  }

  function apply() {
    try {
      var dark = choice === 'dark' || (choice === 'auto' && media !== null && media.matches)
      var theme = dark ? 'dark' : 'light'
      root.setAttribute('data-theme', theme)
      // Also colors the empty page before the style sheet has arrived.
      root.style.colorScheme = theme
      color()
    } catch (e) {
      // The page stays light.
    }
  }

  try {
    var stored = JSON.parse(window.localStorage.getItem('fig.deviceSettings'))
    if (stored && (stored.theme === 'light' || stored.theme === 'dark')) choice = stored.theme
  } catch (e) {
    // No storage, or nothing readable in it: follow the device.
  }

  try {
    media = window.matchMedia('(prefers-color-scheme: dark)')
    if (media.addEventListener) media.addEventListener('change', apply)
    else media.addListener(apply)
  } catch (e) {
    // A browser that cannot say is light.
  }

  try {
    // The app says when the choice changes, also when it could not be stored.
    window.addEventListener('fig-theme', function (event) {
      choice = event.detail
      apply()
    })
    document.addEventListener('DOMContentLoaded', color)
    window.addEventListener('load', color)
  } catch (e) {
    // The theme is still set once.
  }

  apply()
})()

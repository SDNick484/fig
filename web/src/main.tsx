import { computed, effect } from '@preact/signals'
import { render } from 'preact'
import { App } from './App'
import { deviceSettings } from './player/commands'
import { listenForInstall } from './settings/install'
import './theme.css'

// theme.js set the theme before the first paint. It is told when the choice changes.
const theme = computed(() => deviceSettings.value.theme)
effect(() => void window.dispatchEvent(new CustomEvent('fig-theme', { detail: theme.value })))

listenForInstall()

const root = document.getElementById('app')
if (root) render(<App />, root)

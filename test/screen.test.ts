import assert from 'node:assert/strict'
import { test } from 'node:test'

const { watchesScreen, startProblem, problemAfter }: any = await import('../worker/screen.mjs')

test('only a Linux worker without DISPLAY watches the screen', () => {
  assert.equal(watchesScreen('win32', {}), false)
  assert.equal(watchesScreen('darwin', {}), false)
  assert.equal(watchesScreen('linux', { DISPLAY: ':0' }), false)
  assert.equal(watchesScreen('linux', { DISPLAY: '' }), true)
  assert.equal(watchesScreen('linux', {}), true)
})

test('the first Linux warning says which screen is missing', () => {
  assert.equal(startProblem('win32', {}), '')
  assert.equal(startProblem('darwin', { WAYLAND_DISPLAY: 'wayland-0' }), '')
  assert.equal(startProblem('linux', { DISPLAY: ':0', WAYLAND_DISPLAY: 'wayland-0' }), '')
  assert.equal(startProblem('linux', { WAYLAND_DISPLAY: 'wayland-0' }), 'xwayland')
  assert.equal(startProblem('linux', {}), 'display')
})

test('the warning follows how the last popup window went', () => {
  assert.equal(problemAfter('xwayland', 'ok', 0), '')
  assert.equal(problemAfter('display', 'xwayland', 0), 'xwayland')
  assert.equal(problemAfter('', 'display', 0), 'display')
  assert.equal(problemAfter('xwayland', '', 0), 'xwayland', 'no record yet keeps the first guess')
  assert.equal(problemAfter('display', 'something else', 0), 'display', 'an unknown record changes nothing')
})

test('an open popup clears the warning whatever the record says', () => {
  assert.equal(problemAfter('xwayland', 'xwayland', 1), '')
  assert.equal(problemAfter('display', '', 2), '')
})

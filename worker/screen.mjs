/**
 * Which Linux popup warning the panel shows. Kept apart from main.mjs so plain `node --test` can check it on CI,
 * where `orca/testing` (shipped inside the Orca app) is not available.
 */

/** The worker can't see a screen itself: Orca starts plugin workers without DISPLAY. */
export const watchesScreen = (platform = process.platform, env = process.env) => platform === 'linux' && !env.DISPLAY

/** Before any popup: under Wayland the window needs XWayland, with no screen at all it can't open (see ask_popup_gtk.py). */
export const startProblem = (platform = process.platform, env = process.env) =>
  watchesScreen(platform, env) ? (env.WAYLAND_DISPLAY ? 'xwayland' : 'display') : ''

/**
 * After reading how the last window went (ask_popup.py SCREEN_STATE: "ok" once a GTK page really showed,
 * "xwayland" or "display" when it refused) and how many popups are open now.
 * A popup on screen right now proves they can open, whatever an earlier or other window wrote
 * (the file is gone after a plugin start, and two popups can write it in either order).
 */
export function problemAfter(problem, screenState, openCount) {
  let next = problem
  if (screenState === 'ok') next = ''
  else if (screenState === 'xwayland' || screenState === 'display') next = screenState
  if (openCount) next = ''
  return next
}

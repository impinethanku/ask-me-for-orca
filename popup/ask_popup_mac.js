// The popup window on macOS: osascript -l JavaScript ask_popup_mac.js <spec.json> <out.json>
// Same job and same files as ask_popup_wv.ps1. The whole window is spec.page; this only holds it and passes the answer on.
// Exit code 3: the page could not be shown. An unsent answer is saved first.
ObjC.import('Cocoa')
ObjC.import('WebKit')
ObjC.import('CoreGraphics')
ObjC.bindFunction('flock', ['int', ['int', 'int']])
ObjC.bindFunction('open', ['int', ['char *', 'int']])
ObjC.bindFunction('close', ['int', ['int']])
ObjC.bindFunction('kill', ['int', ['int', 'int']])
ObjC.bindFunction('exit', ['void', ['int']])

const js = (value) => ObjC.deepUnwrap(value)
const files = $.NSFileManager.defaultManager
const exists = (path) => !!path && files.fileExistsAtPath(path)
const isDir = (path) => { const d = Ref(); return files.fileExistsAtPathIsDirectory(path, d) && !!d[0] }
const read = (path) => js($.NSString.stringWithContentsOfFileEncodingError(path, 4, null))
const write = (path, text) => {
  if (!$(text).writeToFileAtomicallyEncodingError(path, true, 4, null)) throw new Error(`cannot write ${path}`)
}
const remove = (path) => files.removeItemAtPathError(path, null)
const mkdir = (path) => files.createDirectoryAtPathWithIntermediateDirectoriesAttributesError(path, true, $(), null)
const join = (dir, name) => dir.replace(/\/+$/, '') + '/' + name
const TEMP = js($.NSTemporaryDirectory())
const PID = $.NSProcessInfo.processInfo.processIdentifier
const pad = (n, size = 2) => String(n).padStart(size, '0')
const stamp = (d = new Date()) => `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}_${pad(d.getMilliseconds(), 3)}`

function log(text) {
  try {
    const path = join(TEMP, 'claude_ask_popup.log')
    if (!exists(path)) files.createFileAtPathContentsAttributes(path, $(), $())
    const file = $.NSFileHandle.fileHandleForWritingAtPath(path), d = new Date()
    // log() in ask_popup.py moves the file to .1 at 256 KB; this window only appends, so it stops at twice that.
    if (file.seekToEndOfFile > 512 * 1024) { file.closeFile; return }
    file.writeData($(`${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())} mac ${text}\n`).dataUsingEncoding(4))
    file.closeFile
  } catch (e) {}
}

// ---- Where the popup goes. The records have the same shape as on Windows: distances from the top of the screen.

function popupTop(height, top, bottom, gap, taken) {
  let cursor = bottom
  for (const slot of [...taken].sort((a, b) => b.Top - a.Top)) {
    const lo = Math.max(top, slot.Top), hi = Math.min(bottom, slot.Bottom)
    if (hi <= top || lo >= bottom) continue
    if (cursor - height >= hi + gap) return cursor - height
    cursor = Math.min(cursor, lo - gap)
  }
  return cursor - height >= top ? cursor - height : null
}

/** Runs work(true) while no other popup touches the records, or work(false) when the lock stays busy for 10 seconds. */
function withPlaces(dir, work) {
  mkdir(dir)
  const path = join(dir, 'place.lock')
  if (!exists(path)) files.createFileAtPathContentsAttributes(path, $(), $())
  const fd = $.open(path, 2)
  let locked = false
  try {
    for (const until = Date.now() + 10000; fd >= 0 && !(locked = $.flock(fd, 6) === 0) && Date.now() < until;) delay(0.05)
    return work(locked)
  } finally {
    if (locked) $.flock(fd, 8)
    if (fd >= 0) $.close(fd)
  }
}

function reserve(path, { height, top, bottom, gap, columns = 1, resize, fold, force, test }) {
  const dir = path.replace(/\/[^/]*$/, '')
  return withPlaces(dir, (locked) => {
    const entry = (Top, Bottom, Column) => ({ Top, Bottom, Height: Bottom - Top, Pid: PID, Test: !!test, Folded: !!fold, Column })
    if (!locked) return entry(bottom - height, bottom, 0) // Show the question anyway, but leave every record alone.
    const taken = []
    let own = null
    for (const name of js(files.contentsOfDirectoryAtPathError(dir, null)) || []) {
      if (!name.endsWith('.place')) continue
      try {
        const file = join(dir, name), slot = JSON.parse(read(file))
        if (file === path) { own = slot; continue }
        if (!slot.Pid || $.kill(slot.Pid, 0) !== 0) continue
        if (!slot.Test) {
          const beat = js(files.attributesOfItemAtPathError(file.replace(/\.place$/, '.json'), null))
          if (!beat || Date.now() - beat.NSFileModificationDate.getTime() > 30000) continue
        }
        taken.push({ Top: +slot.Top, Bottom: +slot.Bottom, Column: +slot.Column || 0 })
      } catch (e) {} // An unfinished record is not occupied.
    }
    let slot = null
    if (resize && own && own.Pid === PID) {
      const column = +own.Column || 0
      const floor = Math.max(top, ...taken.filter((s) => s.Column === column && s.Bottom <= own.Top).map((s) => s.Bottom + gap))
      slot = entry(Math.max(floor, own.Bottom - height), own.Bottom, column)
    } else if (force) {
      slot = entry(bottom - height, bottom, 0)
    } else {
      for (let column = 0; column < columns && !slot; column++) {
        const y = popupTop(height, top, bottom, gap, taken.filter((s) => s.Column === column))
        if (y !== null) slot = entry(y, y + height, column)
      }
      if (!slot) return null
    }
    // A record that can't be written must not keep the question off the screen.
    try { write(path, JSON.stringify(slot)) } catch (e) {}
    return slot
  })
}

function release(path) {
  if (!exists(path)) return
  withPlaces(path.replace(/\/[^/]*$/, ''), (locked) => {
    try { if (locked && JSON.parse(read(path)).Pid === PID) remove(path) } catch (e) {}
  })
}

// ---- Answers and drafts

function saveImages(images, dir) {
  // All of them or none: throws after removing the ones already written.
  const paths = []
  try {
    if ((images || []).length) mkdir(dir)
    for (const image of images || []) {
      const m = /^data:image\/(png|jpeg|jpg|gif|bmp|webp);base64,(.+)$/.exec(String(image))
      if (!m) throw new Error('unsupported image format')
      const base = join(dir, stamp()), ext = m[1] === 'jpeg' ? 'jpg' : m[1]
      let path = `${base}.${ext}`
      for (let k = 1; exists(path); k++) path = `${base}_${k}.${ext}`
      const data = $.NSData.alloc.initWithBase64EncodedStringOptions(m[2], 0)
      if (!data.writeToFileAtomically(path, true)) throw new Error(`cannot write ${dir}`)
      paths.push(path)
    }
  } catch (e) {
    paths.forEach(remove)
    throw e
  }
  return paths
}

function run([specPath, outPath]) {
  const spec = JSON.parse(read(specPath)), L = spec.labels, test = spec._test
  if (!spec.page || spec.mode === 'settings') return $.exit(3)
  const PLACE = test ? test.place : spec.place, ATTACH = spec.attach_dir || join(TEMP, 'claude_ask_attachments')
  const GAP = 8, EDGE = 16, WIDTH = 600, ICON = 52
  let result = null, why = '', done = false, failed = false, shown = false, folded = false, moved = null, spot = null, openHeight = 360
  let keyLater = false // The keyboard was asked for while the window was still clear.
  let draft = { has: false }, draftImages = [], restored = null
  const finish = (reason, value) => { if (done) return; done = true; why = reason; if (value) result = value }

  const app = $.NSApplication.sharedApplication
  app.setActivationPolicy(1) // No Dock icon, and the app you are in stays the active one.
  // Copy, paste and undo reach a window without a menu bar only through a menu.
  const menu = $.NSMenu.alloc.init, item = $.NSMenuItem.alloc.init, edit = $.NSMenu.alloc.initWithTitle('Edit')
  for (const [title, action, key] of [['Undo', 'undo:', 'z'], ['Redo', 'redo:', 'Z'], ['Cut', 'cut:', 'x'], ['Copy', 'copy:', 'c'], ['Paste', 'paste:', 'v'], ['Select All', 'selectAll:', 'a']]) edit.addItemWithTitleActionKeyEquivalent(title, action, key)
  item.setSubmenu(edit)
  menu.addItem(item)
  app.setMainMenu(menu)

  // Titled, so that it can take the keyboard once you click it; non-activating, so that it never does by itself.
  const panel = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer($.NSMakeRect(-20000, -20000, WIDTH, openHeight), 1 | 128 | 32768, 2, false)
  panel.setTitle(spec.title || 'Ask Me')
  panel.titlebarAppearsTransparent = true
  panel.titleVisibility = 1
  panel.setBackgroundColor($.NSColor.colorWithSRGBRedGreenBlueAlpha(28 / 255, 28 / 255, 30 / 255, 1))
  panel.setAppearance($.NSAppearance.appearanceNamed('NSAppearanceNameDarkAqua'))
  panel.level = 3
  panel.hidesOnDeactivate = false
  panel.releasedWhenClosed = false
  panel.collectionBehavior = 1 | 256 // On every desktop, full-screen apps included.
  const web = $.WKWebView.alloc.initWithFrameConfiguration($.NSMakeRect(0, 0, WIDTH, openHeight), $.WKWebViewConfiguration.alloc.init)
  panel.setContentView(web)
  // macOS pulls a titled window placed off every screen back onto one, so it stays clear, and lets clicks through, until put() places it.
  panel.alphaValue = 0
  panel.ignoresMouseEvents = true

  // The page talks to the window as it does on Windows. Its messages wait in a list; the title says how many there were.
  const bridge = `<script>(function(){var q=[],n=0,on=[];window.chrome={webview:{postMessage:function(m){q.push(m);document.title="m"+(++n)},addEventListener:function(t,f){on.push(f)}}};
window.__take=function(){var all=JSON.stringify(q);q=[];return all};window.__tell=function(m){on.forEach(function(f){f({data:m})})};
document.addEventListener("keydown",function(e){if(e.key==="Enter"&&e.metaKey&&!e.isComposing&&!document.body.classList.contains("folded")){e.preventDefault();doSend()}})})()</script>`
  // Safari's engine leaves no room beside the scroll bar, and greys out the choices while another app is in front.
  const look = `<style>main{scrollbar-gutter:auto!important;padding-right:16px!important}
.opt input{appearance:none;-webkit-appearance:none;border:1.5px solid #8b8b92;background:var(--input)}.opt input[type=radio]{border-radius:50%}.opt input[type=checkbox]{border-radius:4px}
.opt input:checked{border-color:var(--acc);background:var(--acc)}.opt input[type=radio]:checked{box-shadow:inset 0 0 0 3px var(--bg)}
.opt input[type=checkbox]:checked{background:var(--acc) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.5 6.2l2.4 2.4 4.6-5' fill='none' stroke='%23141414' stroke-width='1.8'/%3E%3C/svg%3E")}</style>`
  const page = spec.page.replace(/Ctrl\+(Enter|V)/g, '⌘$1').replace('<head>', () => '<head>' + bridge).replace('</head>', () => look + '</head>')
  let asked = 0, answered = 0
  const evaluate = (code, then) => { asked++; web.evaluateJavaScriptCompletionHandler(code, (value) => { answered++; if (then) then(js(value)) }) }
  const tell = (message) => evaluate(`__tell(${JSON.stringify(JSON.stringify(message))})`)

  const area = () => {
    const screen = $.NSScreen.screens.objectAtIndex(0), full = screen.frame.size.height, v = screen.visibleFrame
    const top = full - v.origin.y - v.size.height, small = test && test.workh
    return { full, right: v.origin.x + v.size.width, height: small || v.size.height, top: small ? 0 : top + EDGE, bottom: small || top + v.size.height - EDGE }
  }
  const offscreen = test && !test.onscreen
  const put = (width, height, slot, a) => {
    const x = a.right - (slot.Column + 1) * (width + EDGE), y = a.full - slot.Top - height
    panel.setFrameDisplay(offscreen ? $.NSMakeRect(-20000, -20000, width, height) : $.NSMakeRect(x, y, width, height), true)
    spot = panel.frame.origin
    if (!offscreen) { panel.alphaValue = 1; panel.ignoresMouseEvents = false }
    // Once, now that it can be seen. An icon takes no typing: the next unfold asks for the keyboard again.
    if (keyLater) { keyLater = false; if (!folded) panel.makeKeyAndOrderFront($()) }
  }
  const draggedAway = () => spot && (Math.abs(panel.frame.origin.x - spot.x) > 1 || Math.abs(panel.frame.origin.y - spot.y) > 1)

  function setFold(on) {
    if (!spec.fold || folded === on) return
    const a = area(), common = { top: a.top, bottom: a.bottom, gap: GAP, test: !!test }
    folded = on
    if (on) {
      openHeight = panel.frame.size.height
      moved = draggedAway() ? panel.frame : null // Dragged by hand: it unfolds back there.
      const want = { ...common, height: ICON, fold: true }
      const slot = PLACE ? reserve(PLACE, want) || reserve(PLACE, { ...want, force: true }) : { Top: a.bottom - ICON, Column: 0 }
      put(ICON, ICON, slot, a) // First, so that a fold file that can't be written doesn't leave it clear.
      // A fold file that can't be written must not leave a small window that still shows the open page.
      try { write(spec.fold, String(Math.max(0, Math.floor((a.bottom - slot.Top - ICON) / (ICON + GAP))))) } catch (e) { log(`fold file: ${e}`) }
    } else {
      remove(spec.fold)
      const want = { ...common, height: openHeight }
      const slot = PLACE ? reserve(PLACE, want) || reserve(PLACE, { ...want, force: true }) : { Top: a.bottom - openHeight, Column: 0 }
      put(WIDTH, openHeight, slot, a)
      if (moved && !offscreen) panel.setFrameDisplay(moved, true)
    }
    panel.orderFrontRegardless
    tell({ type: 'folded', on })
    log(`folded=${on}`)
  }

  function resize(wanted) {
    if (folded) return
    const a = area(), height = Math.round(Math.max(160, Math.min(wanted, a.height * 0.85)))
    let slot = { Top: a.bottom - height, Height: height, Column: 0 }
    if (PLACE) {
      const want = { height, top: a.top, bottom: a.bottom, gap: GAP, test: !!test }
      slot = reserve(PLACE, { ...want, resize: shown })
      if (!slot && spec.fold) { // No room left: it starts as an icon.
        panel.setFrameDisplay($.NSMakeRect(panel.frame.origin.x, panel.frame.origin.y, WIDTH, height), false)
        spot = null
        shown = true
        return setFold(true)
      }
      slot = slot || reserve(PLACE, { ...want, force: true })
    }
    const at = shown && draggedAway() ? panel.frame : null
    put(WIDTH, slot.Height, slot, a)
    if (at && !offscreen) { // Moved by hand: it stays there and grows upwards.
      const keep = spot
      panel.setFrameDisplay($.NSMakeRect(at.origin.x, at.origin.y, WIDTH, slot.Height), true)
      spot = keep
    }
    if (!shown) panel.orderFrontRegardless
    shown = true
  }

  // Not while it is still clear: keys would go to a window you can't see. put() gives it the keyboard once it shows.
  const takeKeyboard = () => {
    if (!offscreen) { if (+panel.alphaValue > 0) panel.makeKeyAndOrderFront($()); else keyLater = true }
    panel.makeFirstResponder(web)
  }

  function openTarget(target) {
    const space = $.NSWorkspace.sharedWorkspace
    target = String(target || '').trim()
    if (/^https?:\/\//.test(target)) return void space.openURL($.NSURL.URLWithString(target))
    let path = /^file:\/\//.test(target) ? decodeURIComponent(target.replace(/^file:\/\/(localhost)?/, '')) : target
    if (!path.startsWith('/')) return
    if (!exists(path)) path = path.replace(/:\d+(:\d+)?$/, '') // path:line
    if (!exists(path)) return log('open: not found')
    const url = $.NSURL.fileURLWithPath(path), folder = isDir(path)
    // Only folders and files that are read, never run; anything else, apps included, is shown in the Finder.
    if (folder ? !/\.[a-z]+\/?$/i.test(path) : /\.(png|jpe?g|gif|webp|bmp|pdf|html?|txt|md|log|csv|json)$/i.test(path)) space.openURL(url)
    else space.activateFileViewerSelectingURLs($([url]))
  }

  function raise(name) {
    const apps = $.NSWorkspace.sharedWorkspace.runningApplications
    for (let i = 0; name && i < apps.count; i++) {
      const one = apps.objectAtIndex(i)
      if (String(js(one.localizedName)).toLowerCase() === name.toLowerCase() && +one.activationPolicy === 0) return void one.activateWithOptions(3)
    }
  }

  function saveDraft() {
    if (!draft.has) return ''
    const question = spec.mode === 'questions' ? spec.questions.map((q) => q.question).join('\n') : String(spec.text || '')
    for (const dir of [spec.draft_dir, TEMP].filter(Boolean)) {
      try {
        const images = restored || saveImages(draftImages, dir), path = join(dir, `draft_${stamp()}.txt`)
        mkdir(dir)
        write(path, `${spec.who}\n\n${question}\n\n---\n${draft.text || ''}\n` + (images.length ? `\n${L.attachment} ${images.join(', ')}\n` : ''))
        log('draft saved')
        return path
      } catch (e) { log(`draft save error: ${e}`) }
    }
    return ''
  }

  function send(message) {
    const paths = saveImages(message.images, ATTACH), list = paths.length ? `${L.attachment} ${paths.join(', ')}` : ''
    let value
    if (message.answers) {
      const answers = { ...message.answers }, first = Object.keys(answers)[0]
      if (list) answers[first] = `${answers[first]} (${list})`
      value = { answers, ...(message.picked ? { picked: message.picked } : {}) }
    } else value = { answer: [message.answer, list].filter(Boolean).join('\n\n') }
    try { write(outPath, JSON.stringify(value)) } catch (e) { paths.forEach(remove); throw e }
    return value
  }

  let press = null, dragging = false
  const pointer = () => { const p = $.NSEvent.mouseLocation; return { x: p.x, y: p.y } }
  const actions = {
    size: (m) => resize(Math.ceil(+m.h)),
    fold: () => setFold(true),
    unfold: () => { setFold(false); takeKeyboard() },
    focus: takeKeyboard,
    drag: () => { takeKeyboard(); dragging = !!press },
    open: (m) => openTarget(m.target),
    close: () => finish('close', { closed: true }),
    skip: () => { finish('skip-button', { skip: true }); panel.orderOut($()); raise(spec.focus_app) },
    draft: (m) => {
      draft = { has: !!m.has, text: m.text, fields: m.fields || [] }
      if (m.images) draftImages = m.images
      if (!spec.typing) return
      if (draft.has) write(spec.typing, '1')
      else if (exists(spec.typing)) remove(spec.typing)
    },
    send: (m) => {
      // If it can't be saved, the window stays with the answer and the images, so it can be sent again.
      try { finish('send', send(m)) } catch (e) { log(`send failed: ${e}`); tell({ type: 'save_error', why: e.message }) }
    },
    ready: () => {
      if (!test || !test.shot) return
      web.takeSnapshotWithConfigurationCompletionHandler($(), (image) => {
        const png = $.NSBitmapImageRep.imageRepWithData(image.TIFFRepresentation).representationUsingTypeProperties(4, $({}))
        png.writeToFileAtomically(test.shot, true)
        if (!test.send) finish('test-shot')
      })
    }
  }

  web.loadHTMLStringBaseURL(page, $())
  panel.orderFrontRegardless
  log(`shown mode=${spec.mode}`)

  let title = '', tick = 0, silent = 0
  const started = Date.now()
  while (!done) {
    const event = app.nextEventMatchingMaskUntilDateInModeDequeue(0xffffffff, $.NSDate.dateWithTimeIntervalSinceNow(0.05), $.NSDefaultRunLoopMode, true)
    if (event && !event.isNil()) {
      const type = +event.type // 64-bit numbers arrive as text.
      if (type === 1) {
        press = { at: pointer(), x: panel.frame.origin.x, y: panel.frame.origin.y }
        // Otherwise the first click would only wake the window, not press what is under it.
        if (!panel.isKeyWindow && !offscreen) panel.makeKeyWindow
      }
      if (dragging && press && (type === 6 || type === 2)) {
        const p = pointer()
        panel.setFrameOrigin($.NSMakePoint(press.x + p.x - press.at.x, press.y + p.y - press.at.y))
      }
      if (type === 2) { press = null; dragging = false }
      app.sendEvent(event)
    }
    const now = js(web.title)
    if (now && now !== title) {
      title = now
      evaluate('__take()', (all) => {
        for (const text of JSON.parse(all || '[]')) {
          const message = JSON.parse(text)
          try { if (!done && actions[message.type]) actions[message.type](message) } catch (e) { log(`${message.type} error: ${e}`) }
        }
      })
    }
    if (done) break
    if (spec.board_draft && exists(spec.board_draft)) { finish('board', { draft: saveDraft() }); break }
    if (Date.now() - tick < 300) continue
    const pause = tick ? Date.now() - tick : 0
    tick = Date.now()
    if (spec.unfold && exists(spec.unfold)) { remove(spec.unfold); setFold(false); panel.orderFrontRegardless; takeKeyboard() }
    if (spec.owner_pid && $.kill(spec.owner_pid, 0) !== 0) finish('hook-exited', { draft: saveDraft() })
    else if (tick - started > spec.wait_sec * 1000) finish('timeout', { timeout: true, draft: saveDraft() })
    else if (spec.away_sec && !draft.has && $.CGEventSourceSecondsSinceLastEventType(0, 0xffffffff) > spec.away_sec) finish('away', { away: true })
    // A page that never draws or stops answering is of no use. Time the computer spent asleep does not count.
    silent = asked > answered || !shown ? silent + Math.min(pause, 1000) : 0
    if (!done && silent > 8000) {
      failed = true
      if (draft.has && spec.restore) {
        try { restored = saveImages(draftImages, ATTACH) } catch (e) { restored = [] }
        try { write(spec.restore, JSON.stringify({ text: draft.text || '', fields: draft.fields, images: restored })) } catch (e) {}
      }
      saveDraft()
      finish('page-silent')
    }
  }
  log(`closing why=${why} result=${!!result}`)
  panel.orderOut($())
  if (PLACE) release(PLACE)
  if (result && why !== 'send') write(outPath, JSON.stringify(result))
  $.exit(failed ? 3 : 0)
}

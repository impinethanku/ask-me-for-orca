// The panel ↔ worker contract.
export type Popup = {
  id: string
  who: string
  text: string
  created: number
  chat: boolean
  draft: string
}
/** The manifest's settings. Seconds are text while they are being typed. */
export type Settings = {
  language: string
  paused: boolean
  skipApps: string
  orcaOtherChats: boolean
  updateNotice: boolean
  skipFolders: string
  skipWordsOn: boolean
  skipWords: string
  focusApp: string
  popupSeconds: number | string
  awaySkipSeconds: number | string
  awayCloseSeconds: number | string
  imageFolder: string
}
export type Hooks = {
  count: number
  total: number
  others: string[]
  error: string
  settings: string
  canRestore: boolean
  lastCall: number | null
  paused?: boolean
  /** OpenCode on this computer, and whether Ask Me's file is in its plugins folder. */
  opencode?: { found: boolean; on: boolean; file: string }
}
export type State = {
  language: 'en' | 'ko'
  paused: boolean
  history: Popup[]
  hooks: Hooks | null
  settingErrors: string[]
  warning: string
  problem: string
  /** A newer release than the installed one. `seen` once the settings have shown it. */
  update?: { version: string; url: string; page: string; seen?: boolean } | null
}

declare module 'orca' {
  interface PluginRequests {
    state: { input: undefined; output: State }
    seeUpdate: { input: { version: string }; output: null }
    chat: { input: { id: string }; output: { error?: string; notice?: string } }
    draft: { input: { id: string }; output: { error?: string } }
    form: { input: undefined; output: { values: Settings; apps: string[]; exe: string } }
    pause: { input: { paused: boolean }; output: { error?: string } }
    save: { input: Omit<Settings, 'paused'>; output: { errors: Partial<Record<keyof Settings, string>>; error: string } }
    preview: { input: undefined; output: null }
    install: { input: undefined; output: { error?: string; backup?: string } }
    opencode: { input: { on: boolean }; output: { error?: string } }
    uninstall: { input: undefined; output: { error?: string; backup?: string; restored?: boolean } }
  }
  interface PluginPanelEvents {
    state: State
  }
}

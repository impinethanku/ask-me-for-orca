import { defineCheck } from 'orca/testing'
import type { State } from './protocol'

const hooks = { count: 4, total: 4, others: [], error: '', settings: 'C:\\Users\\me\\.claude\\settings.json', canRestore: true, lastCall: Date.now() - 120000, opencode: { found: true, on: false, file: 'C:\\Users\\me\\.config\\opencode\\plugins\\ask-me.js' } }
const base: State = { language: 'ko', paused: false, history: [], hooks, settingErrors: [], warning: '', problem: '' }
const at = (m: number) => Date.now() - m * 60000
const past = [
  { id: '3', who: '포폴 담당', text: '썸네일은 A안과 B안 중 어느 쪽으로 갈까요?', created: at(4), chat: true, draft: '' },
  { id: '2', who: 'IT팀', text: '백업 폴더를 지워도 될까요? 지우면 되돌릴 수 없으니 안에 든 파일 목록을 먼저 확인해 주세요.', created: at(55), chat: true, draft: 'C:\\Users\\me\\.claude\\ask_popup_attachments\\draft_20261212_101500_000.txt' },
  { id: '1', who: 'orca', text: 'Should I push this branch?', created: at(1500), chat: false, draft: '' }
]
const show = (patch: Partial<State>) => ({ requests: { state: () => ({ ...base, ...patch }) } })

export default defineCheck({
  history: show({ history: past }),
  update: show({ history: past, update: { version: '1.2.0', url: 'https://github.com/impinethanku/ask-me-for-orca/releases/tag/v1.2.0', page: 'https://orca.dev/plugins/impinethanku.ask-popup?catalog=community' } }),
  updateEn: show({ language: 'en', update: { version: '1.2.0', url: 'https://github.com/impinethanku/ask-me-for-orca/releases/tag/v1.2.0', page: 'https://orca.dev/plugins/impinethanku.ask-popup?catalog=community' } }),
  historyEn: show({ history: past, language: 'en' }),
  empty: show({}),
  other: show({ hooks: { ...hooks, count: 0, lastCall: null, others: ['C:/old/ask_popup.py'] } }),
  fresh: show({ hooks: { ...hooks, count: 0, lastCall: null } }),
  errors: show({ paused: true, settingErrors: ['err'], warning: 'WebView2' }),
  problem: show({ problem: 'Python 3.10 or newer was not found.' })
})

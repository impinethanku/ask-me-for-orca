import {
  atom, Badge, Box, Button, Callout, Card, Code, Field, RadioGroup, Heading, host, Image, Input, Link, List, Markdown, ListItem, plugin, read, RelativeTime, Row,
  Select, Separator, set, Spinner, Stack, Switch, Text, Textarea,
  type OrcaNode, type PanelContext
} from 'orca'
import type { Popup, Settings, State } from './protocol'
import { texts } from './texts'

const state = atom<State | null>(null)
const failed = atom('')
/** Why the last press in the list did nothing, or, with notice, what to do instead (a bot group room's chat). */
const openError = atom<{ what: 'chat' | 'draft' | 'pause'; why: string; notice?: boolean } | null>(null)
/** The settings' folded groups, and the fields in each. */
const GROUPS = {
  skipGroup: ['skipApps', 'skipFolders'],
  timeGroup: ['popupSeconds', 'awaySkipSeconds', 'awayCloseSeconds'],
  otherGroup: ['focusApp', 'imageFolder']
} as const
type Group = keyof typeof GROUPS
/** The settings being edited, shown in place of the list; null while the list shows. */
const form = atom<{ values: Settings; apps: string[]; exe: string; open: Group[]; errors: Partial<Record<keyof Settings, string>>; error: string } | null>(null)
/** Connecting and disconnecting edit the Claude Code settings file, so each asks once more. */
const asking = atom(false)
const busy = atom(false)
const opencodeError = atom('')
const result = atom<{ tone: 'success' | 'danger'; text: string; backup: string } | null>(null)

/** Orca keeps a panel running while the sidebar is collapsed or its window hidden, and says so here. */
let visible: PanelContext['visible']

/**
 * The settings show a newer release first: one seen there gets no dot on the Settings button any more. Called while
 * they are drawn, so that one which came while nobody could see the panel counts once it is seen again.
 */
function see(s: State) {
  // A refusal leaves the dot, and the next drawing of the settings asks again.
  if (s.update && !s.update.seen && read(visible)) void plugin.request('seeUpdate', { version: s.update.version }).catch(() => {})
}

const receive = (s: State) => set(state, s)

const load = () => plugin.request('state').then(receive, (e) => set(failed, String(e.message ?? e)))

export function setup(ctx: PanelContext): void {
  visible = ctx.visible
  ctx.subscriptions.push(plugin.on('state', receive))
  void load()
}

type T = (typeof texts)['en']

async function open(what: 'chat' | 'draft', id: string) {
  set(openError, null)
  let why, notice
  try {
    const got: { error?: string; notice?: string } = await plugin.request(what, { id })
    why = got.error
    notice = got.notice
  } catch (error) {
    why = String((error as Error).message)
  }
  if (why) set(openError, { what, why })
  else if (notice) set(openError, { what, why: notice, notice: true })
}

async function pause(paused: boolean) {
  set(openError, null)
  let why
  try {
    why = (await plugin.request('pause', { paused })).error
  } catch (error) {
    why = String((error as Error).message)
  }
  if (why) set(openError, { what: 'pause', why })
}

async function change(action: 'install' | 'uninstall', t: T) {
  set(busy, true)
  try {
    const r = await plugin.request(action)
    set(result, r.error ? { tone: 'danger', text: r.error, backup: '' } : { tone: 'success', text: action === 'install' ? t.done : t.doneOff, backup: r.backup ?? '' })
  } catch (error) {
    set(result, { tone: 'danger', text: String((error as Error).message), backup: '' })
  }
  set(asking, false)
  set(busy, false)
}

async function opencode(on: boolean) {
  set(busy, true)
  set(opencodeError, '')
  try {
    set(opencodeError, (await plugin.request('opencode', { on })).error ?? '')
  } catch (error) {
    set(opencodeError, String((error as Error).message))
  }
  set(busy, false)
}

/** A row that opens its chat, or plain grey text when there is no chat to open. */
function PopupRow({ q, t }: { q: Popup; t: T }) {
  const about = <Text muted size="xs">{q.who} · <RelativeTime at={q.created} muted />{q.chat ? '' : ` · ${t.noChat}`}</Text>
  return q.chat ? (
    <ListItem title={q.text} onPress={() => open('chat', q.id)}>{about}</ListItem>
  ) : (
    <ListItem><Text muted truncate>{q.text}</Text>{about}</ListItem>
  )
}

/** Its own row: a pressable row cannot hold another button. */
function DraftRow({ q, t }: { q: Popup; t: T }) {
  return (
    <ListItem>
      <Row><Button size="xs" variant="outline" icon="file-text" onPress={() => open('draft', q.id)}>{t.openDraft}</Button></Row>
    </ListItem>
  )
}

async function openForm() {
  set(result, null)
  set(asking, false)
  try {
    set(form, { ...(await plugin.request('form')), open: [], errors: {}, error: '' })
  } catch (error) {
    set(result, { tone: 'danger', text: String((error as Error).message), backup: '' })
  }
}

async function save() {
  const f = read(form)
  if (!f) return
  set(busy, true)
  try {
    // The switch is in the list's header: leave it as it is, also when it changed meanwhile.
    const { paused: _, ...values } = f.values
    const { errors, error } = await plugin.request('save', values)
    // A folded group must not hide what is wrong.
    const open = (Object.keys(GROUPS) as Group[]).filter((g) => f.open.includes(g) || GROUPS[g].some((key) => errors[key]))
    // Something typed while it was saving stays in the form, to be saved next.
    const now = read(form) ?? f
    set(form, error || Object.keys(errors).length || now.values !== f.values ? { ...now, open, errors, error } : null)
  } catch (error) {
    set(form, { ...(read(form) ?? f), error: String((error as Error).message) })
  }
  set(busy, false)
}

function SettingsForm({ s, t }: { s: State; t: T }) {
  const f = read(form)!
  const v = f.values
  const put = (key: keyof Settings, value: string | boolean) =>
    set(form, { ...f, values: { ...v, [key]: value }, errors: { ...f.errors, [key]: undefined } })
  const line = (key: 'focusApp' | 'imageFolder') => (
    <Field label={t[key]} error={f.errors[key]}>
      <Input label={t[key]} labelHidden value={String(v[key])} invalid={!!f.errors[key]} onChange={(x) => put(key, x)} />
    </Field>
  )
  const seconds = (key: 'popupSeconds' | 'awaySkipSeconds' | 'awayCloseSeconds', help?: string) => (
    <Field label={t[key]} description={help} error={f.errors[key]}>
      <Row gap="sm">
        <Box width={88} shrink={false}>
          <Input label={t[key]} labelHidden value={String(v[key])} invalid={!!f.errors[key]} onChange={(x) => put(key, x)} />
        </Box>
        <Text muted>{t.seconds}</Text>
      </Row>
    </Field>
  )
  /** Orca's Collapsible lights up with no space before its title, so the folded groups are rows like the popup list's. */
  const group = (name: Group, fields: OrcaNode) => {
    const open = f.open.includes(name)
    return (
      <Stack gap="sm">
        <List label={t[name]}>
          <ListItem title={t[name]} icon={open ? 'expand' : 'next'}
            onPress={() => set(form, { ...read(form)!, open: open ? f.open.filter((x) => x !== name) : [...f.open, name] })} />
        </List>
        {open ? <Box paddingX="sm"><Stack gap="md">{fields}</Stack></Box> : null}
      </Stack>
    )
  }
  const addApp = (name: string) => {
    const there = v.skipApps.split('\n').map((x) => x.trim()).filter(Boolean)
    if (!there.some((x) => x.toLowerCase().replace(/\.exe$/, '') === name.toLowerCase())) there.push(name + f.exe)
    put('skipApps', there.join('\n'))
  }
  return (
    <Stack gap="md">
      <Box paddingX="sm"><Stack gap="md">
        <Heading level={1}>{t.settings}</Heading>
        <NewVersion s={s} t={t} />
        <Field label={t.language}>
          <Select label={t.language} labelHidden value={v.language} onChange={(x) => put('language', x)}
            options={[{ value: 'en', label: 'English' }, { value: 'ko', label: '한국어' }]} />
        </Field>
        <Separator />
        <Stack gap="sm">
          <RadioGroup label={t.notify} value={v.skipWordsOn ? 'skip' : 'all'} onChange={(x) => put('skipWordsOn', x === 'skip')}
            options={[{ value: 'all', label: t.notifyAll }, { value: 'skip', label: t.notifySkip }]} />
          {v.skipWordsOn ? (
            <Field label={t.words} description={t.wordsHelp}>
              <Textarea label={t.words} labelHidden rows={3} value={v.skipWords} onChange={(x) => put('skipWords', x)} />
            </Field>
          ) : null}
        </Stack>
        <Separator />
        <Stack gap="xs">
          <Switch label={t.orcaOtherChats} checked={v.orcaOtherChats} onChange={(on) => put('orcaOtherChats', on)} />
          <Text size="xs" muted>{v.orcaOtherChats ? t.orcaOtherChatsOn : t.orcaOtherChatsOff}</Text>
        </Stack>
        <Separator />
        <Stack gap="xs">
          <Switch label={t.updateNotice} checked={v.updateNotice !== false} onChange={(on) => put('updateNotice', on)} />
          <Text size="xs" muted>{t.updateNoticeHelp}</Text>
        </Stack>
        <Separator />
      </Stack></Box>
      {group('skipGroup', <>
        <Field label={t.skipApps} description={t.appsHelp} error={f.errors.skipApps}>
          <Stack gap="sm">
            <Textarea label={t.skipApps} labelHidden rows={3} value={v.skipApps} invalid={!!f.errors.skipApps} onChange={(x) => put('skipApps', x)} />
            {f.apps.length ? (
              <Select label={t.addApp} labelHidden value="" placeholder={t.addApp} onChange={addApp}
                options={f.apps.map((name) => ({ value: name, label: name }))} />
            ) : null}
          </Stack>
        </Field>
        <Field label={t.skipFolders} description={t.foldersHelp} error={f.errors.skipFolders}>
          <Textarea label={t.skipFolders} labelHidden rows={3} value={v.skipFolders} onChange={(x) => put('skipFolders', x)} />
        </Field>
      </>)}
      <Box paddingX="sm"><Separator /></Box>
      {group('timeGroup', <>
        {seconds('popupSeconds')}
        {seconds('awaySkipSeconds', t.awayHelp)}
        {seconds('awayCloseSeconds', t.awayHelp)}
      </>)}
      <Box paddingX="sm"><Separator /></Box>
      {group('otherGroup', <>
        {line('focusApp')}
        {line('imageFolder')}
      </>)}
      <Box paddingX="sm"><Stack gap="md">
        <Separator />
        {f.error ? <Callout tone="danger" title={t.saveFailed}>{f.error}</Callout> : null}
        <Row gap="sm">
          <Button size="sm" variant="solid" tone="accent" disabled={read(busy)} onPress={save}>{t.save}</Button>
          <Button size="sm" variant="ghost" disabled={read(busy)} onPress={() => { set(form, null); set(asking, false) }}>{t.cancel}</Button>
        </Row>
        {s.hooks?.opencode?.found || s.hooks?.opencode?.on ? (
          <Stack gap="md">
            <Separator />
            <Stack gap="xs">
              <Switch key={read(opencodeError)} label={t.opencode} checked={s.hooks.opencode.on} disabled={read(busy)} onChange={(on) => void opencode(on)} />
              <Text size="xs" muted>{t.opencodeHelp}</Text>
              <Text size="xs" muted><Code>{s.hooks.opencode.file}</Code></Text>
              {read(opencodeError) ? <Callout tone="danger" title={t.opencodeFailed}>{read(opencodeError)}</Callout> : null}
            </Stack>
          </Stack>
        ) : null}
        {s.hooks?.count ? (
          <Stack gap="md">
            <Separator />
            {read(asking) ? (
              <Stack gap="sm">
                <Text size="xs" muted>{t.change}: <Code>{s.hooks.settings}</Code></Text>
                <Row gap="xs">
                  <Button size="sm" variant="solid" tone="danger" disabled={read(busy)}
                    onPress={async () => { await change('uninstall', t); set(form, null) }}>{t.confirmOff}</Button>
                  <Button size="sm" variant="ghost" disabled={read(busy)} onPress={() => set(asking, false)}>{t.cancel}</Button>
                </Row>
              </Stack>
            ) : (
              <Row><Button size="sm" variant="outline" onPress={() => set(asking, true)}>{t.disconnect}</Button></Row>
            )}
          </Stack>
        ) : null}
        <Separator />
        <Row><Link href="https://github.com/impinethanku/ask-me-for-orca">GitHub</Link></Row>
      </Stack></Box>
    </Stack>
  )
}

/** Shown until all hooks are in place. Disconnecting is in the settings. */
function Connection({ s, t }: { s: State; t: T }) {
  const hooks = s.hooks
  const done = read(result)
  if (!hooks) return null
  if (hooks.count === hooks.total && !hooks.error) {
    return done ? (
      <Callout tone={done.tone} title={done.text}>
        {done.backup ? <Text size="xs" muted>{t.backup}: <Code>{done.backup}</Code></Text> : null}
      </Callout>
    ) : null
  }
  return (
    <Stack gap="sm">
      <Row gap="xs" align="center" wrap>
        <Heading level={2}>{t.connection}</Heading>
        <Badge tone="warning">{hooks.count ? t.partly(hooks.count, hooks.total) : t.notConnected}</Badge>
      </Row>
      {hooks.error ? <Callout tone="danger">{hooks.error}</Callout> : null}
      {done ? <Callout tone={done.tone} title={done.text} /> : null}
      <Text muted size="sm">{hooks.others.length ? t.moveHelp : t.setupHelp}</Text>
      {read(asking) ? (
        <Card>
          <Stack gap="sm">
            <Text size="xs" muted>{t.change}: <Code>{hooks.settings}</Code></Text>
            <Row gap="xs">
              <Button size="sm" variant="solid" tone="accent" disabled={read(busy)} icon="link" onPress={() => void change('install', t)}>{t.confirm}</Button>
              <Button size="sm" variant="ghost" disabled={read(busy)} onPress={() => set(asking, false)}>{t.cancel}</Button>
            </Row>
          </Stack>
        </Card>
      ) : (
        <Row>
          <Button size="sm" variant="solid" tone="accent" disabled={!!hooks.error}
            icon="link" onPress={() => { set(result, null); set(asking, true) }}>{t.connect}</Button>
        </Row>
      )}
    </Stack>
  )
}

/** A newer release: its name and notes, its button at the right end, and a line under them. */
function NewVersion({ s, t }: { s: State; t: T }) {
  const update = s.update
  if (!update) return null
  return (
    <Stack gap="md">
      <Row gap="sm" align="center" wrap>
        <Box grow>
          <Row gap="sm" align="center" wrap>
            <Text size="sm" weight="semibold">{t.newVersion(update.version)}</Text>
            {/* Markdown, not Link: Orca underlines its links only on hover in Link, and the other two panels underline this one. */}
            <Markdown content={`[${t.whatsNew}](${update.url})`} />
          </Row>
        </Box>
        {/* It grows too, so that the button stays at the right end when it takes a line of its own. */}
        <Box grow>
          <Row justify="end">
            <Button size="sm" variant="outline" onPress={() => host.call('shell.openExternal', { url: update.page })}>{t.openPage}</Button>
          </Row>
        </Box>
      </Row>
      <Separator />
    </Stack>
  )
}

export default function Panel() {
  const s = read(state)
  const t = texts[s?.language ?? 'en']
  if (!s) {
    const why = read(failed)
    return why ? <Callout tone="danger" title={t.problem}>{why}</Callout> : <Spinner label="Ask Me" labelHidden />
  }
  if (read(form)) see(s)
  if (s.problem) return <Stack gap="md"><Box paddingX="sm"><NewVersion s={s} t={t} /></Box><Callout tone="danger" title={t.problem}>{s.problem}</Callout></Stack>
  if (read(form)) return <Box maxWidth={560} paddingX="sm" paddingY="md"><SettingsForm s={s} t={t} /></Box>
  const notOpened = read(openError)
  return (
    <Box maxWidth={560} paddingX="sm" paddingY="md">
      <Stack gap="lg">
        <Box paddingX="sm"><Stack gap="lg">
          {s.warning ? <Callout tone="warning">{s.warning}</Callout> : null}
          {s.settingErrors.length ? <Callout tone="danger" title={t.settingsBad}>{s.settingErrors.join('\n')}</Callout> : null}
          <Connection s={s} t={t} />
          {/* One wrapping row of siblings: nested rows could overflow, and a right-aligned overflow is cut off on the left. */}
          <Row align="center" gap="sm" wrap>
            <Box grow>
              <Row align="center" gap="none" wrap>
                <Box grow><Heading level={2}>{t.history}</Heading></Box>
                {/* The only mark of a newer release outside the settings. A button takes only a lucide icon, before its
                    text, so the dot stands right after it, in a slot that is kept whether or not it is filled. */}
                <Row gap="none" align="center">
                  <Button size="xs" variant="ghost" tooltip={s.update && !s.update.seen ? t.settingsUpdate(s.update.version) : undefined} onPress={openForm}>{t.settings}</Button>
                  <Box width={12} shrink={false}>
                    {s.update && !s.update.seen ? <Image size="xs" src="media/update-dot-after.png" alt={t.settingsUpdate(s.update.version)} /> : null}
                  </Box>
                </Row>
              </Row>
            </Box>
            <Box shrink={false}><Switch label={s.paused ? t.off : t.on} checked={!s.paused} onChange={(on) => pause(!on)} /></Box>
            <Button size="xs" variant="ghost" tooltip={t.previewHelp} onPress={() => plugin.request('preview')}>{t.preview}</Button>
          </Row>
          {notOpened?.notice ? <Callout>{notOpened.why}</Callout> : notOpened ? <Callout tone="danger" title={{ chat: t.chatFailed, draft: t.draftFailed, pause: t.pauseFailed }[notOpened.what]}>{notOpened.why}</Callout> : null}
        </Stack></Box>
        <Stack gap="xs">
          {s.history.length ? (
            <List label={t.history}>{s.history.flatMap((q) => [
              <PopupRow key={q.id} q={q} t={t} />,
              q.draft ? <DraftRow key={`${q.id}-draft`} q={q} t={t} /> : null
            ])}</List>
          ) : (
            <Box paddingX="sm"><Text muted size="sm">{t.noneHelp}</Text></Box>
          )}
        </Stack>
      </Stack>
    </Box>
  )
}

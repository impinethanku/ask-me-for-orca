import { assert, test } from 'orca/testing'
import { texts } from '../src/texts.ts'

test('a Korean line breaks at spaces only, so no word is cut in a narrow panel', () => {
  const all = Object.values(texts.ko).map((value) => (typeof value === 'function' ? (value as (...a: unknown[]) => string)('1.10.10', 4) : value))
  // Chromium may break on either side of a syllable unless a word joiner (or a space) stands there.
  const open = all.filter((text) => /[^\s\u2060](?=[가-힣])|[가-힣](?=[^\s\u2060])/.test(text))
  assert.deepEqual(open, [])
  assert.ok(Object.values(texts.en).every((value) => typeof value !== 'string' || !value.includes('\u2060')))
})

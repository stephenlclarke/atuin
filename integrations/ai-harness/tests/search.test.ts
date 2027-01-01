import assert from 'node:assert/strict'
import test from 'node:test'
import { Cd } from '../src/cd'
import { Conversation } from '../src/conversation'
import { Title } from '../src/title'
import { SearchTerms, snippetLine } from '../src/search'
import { SeenCard } from '../src/seen'

test('a leading cd keeps a quoted path and discards shell options', () => {
  assert.equal(Cd.leading(" cd -P -e -- 'path with spaces' && build"), 'path with spaces')
  assert.equal(Cd.leading('cd "one;two"; pwd'), 'one;two')
  assert.equal(Cd.leading('cd src\npwd'), 'src')
  assert.equal(Cd.leading('cd .. || exit'), '..')
  for (const command of ['cd', 'cd -', 'cd $HOME', 'cd a b', 'cd src | wc', 'echo cd test']) {
    assert.equal(Cd.leading(command), undefined)
  }
})

test('error search removes whole paths and keeps surrounding words', () => {
  const path = 'x'.repeat(100_000)
  assert.equal(SeenCard.query('error /tmp/a/file.txt invalid C:\\src\\file.rs 42'), 'error invalid')
  assert.equal(SeenCard.query('error /tmp/path'), undefined)
  assert.equal(SeenCard.query('syntax error ' + path + '/file'), 'syntax error ' + 'x'.repeat(107))
})

test('a search excerpt keeps complete Unicode characters at both edges', () => {
  const terms = SearchTerms.of('needle')
  for (const text of [
    '**needle** ' + 'x'.repeat(50) + '🙂 after',
    'first🙂' + 'x'.repeat(15) + '**needle** ' + 'y'.repeat(60),
  ]) {
    const excerpt = snippetLine(text, terms)
    assert.ok(excerpt.includes('needle'))
    assert.equal(Buffer.from(excerpt).toString(), excerpt)
  }
})

test('thread views and summaries do not split surrogate pairs when shortening text', () => {
  assert.equal(Title.clipped('go🙂 now', 4), 'go…')
  assert.equal(Title.clipped('go🙂 now', 5), 'go🙂…')
  const text = 'x'.repeat(19993) + '🙂' + 'y'.repeat(40004) + '🙂' + 'z'.repeat(19999)
  const thread = { messages: [{ role: 'user', text }], next_cursor: null, last_reply: null }
  const pane = Conversation.shown(thread)
  assert.equal(pane.isPartial, true)
  assert.ok(pane.messages[0].text.endsWith('y…'))
  const transcript = Conversation.transcript(thread)
  assert.match(transcript, /middle left out/)
  assert.equal(Buffer.from(transcript).toString(), transcript)
})

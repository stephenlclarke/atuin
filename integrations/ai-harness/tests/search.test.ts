import assert from 'node:assert/strict'
import test from 'node:test'
import { Cd } from '../src/cd'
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

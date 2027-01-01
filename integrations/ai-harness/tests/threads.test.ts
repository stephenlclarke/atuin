import assert from 'node:assert/strict'
import test from 'node:test'
import type { Harness } from '@atuin/modkit'
import { Atuin } from '../src/atuin'
import { LocalThread } from '../src/local-thread'
import { Moves } from '../src/moves'
import { Octavo } from '../src/octavo'
import { Outcome } from '../src/outcome'
import { Pull } from '../src/pull'
import { Found, SearchTerms } from '../src/search'
import { SeenCard, SeenLookup } from '../src/seen'
import { TeamLookup } from '../src/team'
import { TeamThread } from '../src/team-thread'

const now = '2026-10-16T10:00:00Z'
const local = {
  harness: 'pi', session_id: 'this', atuin_id: 'here', started_at: now, message_count: 2,
}
const other = {
  ...local, session_id: 'previous', atuin_id: 'first', title: 'First', started_at: '2026-10-13T12:00:00Z',
}
const hit = {
  thread_id: 'shared', share_id: 'link', harness: 'pi', author: 'sam', started_at: now,
  cwd: '/project', preview: 'Fix a problem with long paths', snippet: 'a **path error** occurred',
}

function clients() {
  const calls: string[][] = []
  const replies: string[] = []
  const delivered: string[] = []
  const remote: Array<Omit<typeof hit, "started_at"> & { started_at: string | null }> = [hit]
  const harness = {
    session: { id: 'this' },
    now: () => Date.parse(now),
    root: async () => '/project',
    env: async () => '/project',
    run: async (args: string[]) => {
      calls.push(args)
      const stdout = replies.shift()
      if (stdout === undefined) throw new Error('unavailable')
      if (stdout === 'fail') return { exitCode: 1, stderr: 'bad config\ndetails' }
      return { stdout, exitCode: 0 }
    },
    mcp: async ({ tool, input = {} }: { tool: string; input?: Record<string, unknown> }) => {
      if (input?.org_slug === 'offline') return { isOk: false, reason: 'offline' }
      switch (tool) {
        case 'list_orgs':
          return { isOk: true, text: JSON.stringify({ username: 'me', orgs: [{ slug: 'team' }, { slug: 'offline' }] }) }
        case 'search_threads':
          return { isOk: true, structured: { hits: remote } }
        case 'list_recent_threads':
          return { isOk: true, structured: input.cursor
            ? { threads: [hit, { ...hit, thread_id: 'second' }] }
            : { threads: [hit], next_cursor: 'page2' } }
        case 'get_activity':
          return { isOk: true, structured: { days: [], members: [], totals: { threads: 2, tool_calls: 0, lines_added: 0, lines_removed: 0 } } }
        case 'get_thread':
          return { isOk: true, structured: { messages: [{ role: 'user', text: input.share_id }] } }
        default:
          throw new Error(tool)
      }
    },
    complete: async ({ prompt }: { prompt: string }) => ({ isAnswered: true, text: 'Summary of ' + prompt }),
    inject: async (text: string) => { delivered.push(text); return 'queued' },
    log: () => {},
  } as unknown as Harness
  const atuin = new Atuin(harness, { atuinPath: ' ' })
  const octavo = new Octavo(harness, { mcpServer: '' })
  return { harness, atuin, octavo, calls, replies, remote, delivered }
}

function ok<T>(outcome: Outcome<T>): T {
  assert.equal(outcome.isOk, true)
  return outcome.value
}

const lines = (...rows: unknown[]) => rows.map(row => JSON.stringify(row)).join('\n')
const query = SearchTerms.of(' “path error”  !!! --flag ')

test('search maps byte offsets and collapses local and shared copies', async () => {
  const { atuin, octavo, calls, replies, remote } = clients()
  const before = '猫🙂é '.repeat(12)
  const start = Buffer.byteLength(before)
  const preview = { text: before + 'path error' + '.'.repeat(60), matches: [[start, start + 10]] }
  replies.push(lines(local, other) + '\n{', JSON.stringify([
    {}, { session: local, preview }, { session: other, preview },
    { session: { ...other, atuin_id: 'child', parent: 'previous', root_atuin_id: 'first' }, preview },
  ]))
  remote.push({ ...hit, thread_id: 'copy', cwd: '/project/sub' },
    { ...hit, thread_id: 'mine', author: 'me', started_at: other.started_at })
  const captured = await atuin.captured()
  const mine = await atuin.search(query)
  const shared = await octavo.findShared(query)
  const results = Found.of({ sessionId: 'this', mine, captured, shared })
  assert.equal(query.query(), '"path error" --flag')
  assert.ok(SearchTerms.of(' --- !! ').isEmpty)
  assert.deepEqual(calls.at(-1)?.slice(-3), ['--', 'path error', '--flag'])
  assert.deepEqual(ok(results.mine).map(m => m.thread.title), ['First'])
  assert.match(ok(results.mine)[0].line, /^….*path error.*…$/u)
  assert.deepEqual(ok(results.team).map(m => m.line), ['a path error occurred'])
  assert.equal(results.skipped[0].org, 'offline')
  assert.deepEqual(Found.rows({ mine: 15, team: 5 }), { mine: 5, team: 4 })
  const offline = Found.of({ sessionId: 'this', mine, captured, shared: Outcome.failed('offline') })
  assert.deepEqual(offline.mine, results.mine)
})

for (const started_at of [null, 'not-a-date']) {
  test('missing start times must not associate unrelated threads: ' + started_at, async () => {
    const { atuin, octavo, replies, remote } = clients()
    replies.push(lines({ ...other, started_at }), '[]')
    remote[0] = { ...hit, author: 'me', started_at }
    const results = Found.of({ sessionId: 'this', captured: await atuin.captured(),
      mine: await atuin.search(query), shared: await octavo.findShared(query) })
    assert.deepEqual(ok(results.mine), [])
    assert.equal(ok(results.team)[0].thread.thread_id, 'shared')
  })
}

test('a remote hit for a captured thread uses the matching local agent and start', async () => {
  const { atuin, octavo, replies, remote } = clients()
  replies.push(lines(other), '[]')
  remote[0] = { ...hit, author: 'me', started_at: '2026-10-13T13:00:00+01:00' }
  const found = Found.of({ sessionId: 'this', captured: await atuin.captured(),
    mine: await atuin.search(query), shared: await octavo.findShared(query) })
  assert.equal(ok(found.mine)[0].thread.atuin_id, other.atuin_id)
  assert.deepEqual(ok(found.team), [])
})

test('team paging keeps the first page and separates unavailable organisations', async () => {
  const { harness, atuin, octavo, replies, delivered, remote } = clients()
  const team = ok((await new TeamLookup({ harness, octavo }).team())!)
  assert.equal(ok(team.orgs[0].threads).length, 2)
  assert.equal(ok(team.orgs[0].activity).totals.threads, 2)
  assert.equal(team.orgs[1].threads.isOk, false)
  const thread = ok(team.orgs[0].threads)[0]
  assert.equal(TeamThread.ids(thread), 'share_id link')
  const pull = new Pull({ harness, summaryModel: '' })
  const summary = await pull.of({ source: { kind: 'team', thread, org: 'team' },
    read: () => octavo.conversation(thread), readMore: 'open it' })
  assert.equal(ok(summary), 'Summary of user: link')
  assert.match(delivered[0], /sam's Octavo thread/)
  replies.push('[]', JSON.stringify([local]))
  remote.push({ ...hit, thread_id: 'own', author: 'me' })
  const hits = await new SeenLookup({ atuin, octavo }).hits('path')
  assert.deepEqual(hits.map(h => h.thread_id), ['shared'])
  assert.match(SeenCard.note({ query: 'path', hits }, 'hub'), /share_id link/)
})

test('local conversation preserves visible blocks and indicates truncated output', async () => {
  const { atuin, harness, replies, calls, delivered } = clients()
  replies.push(JSON.stringify([local, other]), lines(
    { kind: 'session', last_reply: 'finished' },
    { kind: 'message', role: 'user', content: 'hello' },
    { kind: 'message', role: 'assistant', content: [
      { type: 'text', text: 'working' }, { type: 'tool_use', text: 'hidden' }, { type: 'summary', text: 'done' },
    ] },
  ) + '\n{"kind":', '  resume command\n', '\nhttps://example.invalid/s/example\n')
  const threads = ok(await atuin.threads({ workspace: '/project', since: now, limit: 2 }))
  assert.deepEqual(LocalThread.agents(threads), [{ harness: 'pi', threads: 2 }])
  assert.ok(LocalThread.isContinuableIn('pi'))
  const pull = new Pull({ harness, summaryModel: 'local' })
  const summary = ok(await pull.of({ source: { kind: 'local', thread: threads[1] },
    read: () => atuin.conversation(other.atuin_id), readMore: 'open it' }))
  assert.ok(!summary.includes('hidden'))
  assert.match(summary, /working\ndone/)
  assert.match(summary, /later messages are left out/)
  assert.match(delivered[0], /atuin id first/)
  assert.equal(ok(await atuin.resumeCommand({ id: 'first', agent: 'pi' })), 'resume command')
  assert.deepEqual(calls.at(-1)?.slice(-3), ['--in', 'pi', '--print'])
  assert.equal(ok(await atuin.share()), 'https://example.invalid/s/example')
  replies.push('fail', '{}', '')
  assert.deepEqual(await atuin.unshare(), Outcome.failed('bad config'))
  assert.deepEqual(await atuin.threadStatus(), Outcome.failed('atuin printed no status'))
  assert.deepEqual(await atuin.share(), Outcome.failed('atuin printed no link'))
  assert.equal((await atuin.search(query)).isOk, false)
})

test('moves warn only when a change drops a shared organisation', async () => {
  const { harness, atuin, replies, calls } = clients()
  const octavo = { upload: 'on', orgs: [{ slug: 'team', state: 'open' }], dirs: [] }
  replies.push(JSON.stringify({ capture: 'on', thread: null, octavo }),
    JSON.stringify({ org: 'TEAM', config: null }), JSON.stringify({ org: null, config: null }))
  const shares = ok(await atuin.threadStatus()).octavo
  const moves = new Moves({ harness, atuin, shares })
  const cwd = '/project'
  assert.equal(await moves.ofShell({ command: 'cd ../project-extra', cwd }), undefined)
  assert.equal(calls.length, 1)
  assert.equal(await moves.ofShell({ command: 'cd ~/src && ls', cwd }), undefined)
  assert.equal(calls[1][3], '/project/src')
  const verdict = await moves.ofWorktree({ input: { path: './private' }, cwd })
  assert.match(verdict.ask, /\/project\/private closes this Octavo thread to team/)
})

// Exercise the original, pre-installation plugin sources with a private CLI.
import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import amp from '../res/harnesstools/amp/atuin.ts'
import pi from '../res/harnesstools/pi/atuin.ts'
import { AtuinPlugin } from '../res/harnesstools/opencode/atuin.ts'
import opencode from '../res/harnesstools/opencode/atuin.v2.ts'

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'plugin-'))
  const previous = process.env.PATH
  t.after(() => {
    process.env.PATH = previous
    rmSync(root, { recursive: true, force: true })
  })
  const log = join(root, 'calls')
  writeFileSync(log, '')
  writeFileSync(join(root, 'atuin'), String.raw`#!/usr/bin/python3
import json, os, sys
args = sys.argv[1:]
rows = [json.loads(line) for line in sys.stdin] if args[0] != 'history' else []
with open(os.path.join(os.path.dirname(__file__), 'calls'), 'a') as f:
    print(json.dumps(dict(args=args, rows=rows, cwd=os.getcwd())), file=f)
if args[:2] == ['history', 'start']:
    print('history-id')
elif args[0] == 'hook':
    if 'prompt' in rows[0] or rows[0]['hook_event_name'] == 'PreToolUse':
        print(json.dumps(dict(hookSpecificOutput=dict(additionalContext='notice'))))
    else:
        print('activity')
`, { mode: 0o700 })
  process.env.PATH = root
  const calls = () => readFileSync(log, 'utf8').split('\n').filter(Boolean).map(s => JSON.parse(s))
  const hooks = new Map()
  const on = (name, fn) => hooks.set(name, [...(hooks.get(name) ?? []), fn])
  async function fire(name, ...args) {
    const handlers = hooks.get(name)
    assert.ok(handlers, name)
    let result
    for (const fn of handlers) result = await fn(...args)
    return result
  }
  return { root, calls, on, fire }
}

test('Pi pairs commands with their own exit status even when they finish out of order', async t => {
  const { root, calls, on, fire } = fixture(t)
  const context = { cwd: root, sessionManager: { getSessionId: () => 'pi-id' } }
  const history = []
  pi({ on, async exec(command, args, options) {
    assert.equal(command, 'atuin')
    assert.equal(options.cwd, root)
    history.push(args)
    return { code: 0, stdout: args.at(-1) + '\n' }
  } })
  await fire('session_start', {}, context)
  assert.equal(calls()[0].rows[0].session_id, 'pi-id')
  assert.equal(await fire('before_agent_start', { messageType: 'custom' }, context), undefined)
  const response = await fire('before_agent_start', {}, context)
  assert.equal(response.message.content, 'activity')
  const commands = [
    ['ok', false, {}, '0'],
    ['failed', true, { details: { exitCode: 7 } }, '7'],
    ['timeout', true, { details: { timedOut: true } }, '124'],
    ['text', true, { content: [{ text: 'Command exited with code 2' }] }, '2'],
  ]
  for (const [command] of commands) {
    await fire('tool_call', { toolName: 'bash', toolCallId: command, input: { command } }, context)
  }
  for (const [toolCallId, isError, result, code] of commands.reverse()) {
    await fire('tool_execution_end', { toolCallId, result, isError }, context)
    assert.deepEqual(history.at(-1), ['history', 'end', toolCallId, '--exit', code])
    await fire('tool_execution_end', { toolCallId }, context)
  }
  assert.equal(history.length, 8)
})

test('Amp links messages to their parent and removes image bytes in tool results', async t => {
  const { root, calls, on, fire } = fixture(t)
  amp({ on, system: { workspaceRoot: 'root' }, helpers: { filePathFromURI: () => root } })
  const thread = { id: 'amp-id' }
  assert.equal((await fire('agent.start', { thread })).message.content, 'activity')
  const content = [
    { type: 'text', text: 'output' }, { type: 'summary', summary: { summary: 'summary' } },
    { type: 'thinking', thinking: 'step' }, { type: 'redacted_thinking' },
    { type: 'tool_use', name: 'tool', id: 'a', input: {} },
    { type: 'tool_result', toolUseID: 'a', output: [{ type: 'image', data: 'bytes' }], status: 'done' },
  ]
  const messages = [{ id: 'one', role: 'info' }, { id: 'two', role: 'assistant', content,
    usage: { model: 'example', inputTokens: 12, outputTokens: 9 } }]
  await fire('agent.end', { thread, messages }, { thread: { messages: async () => [{ id: 'old' }, ...messages] } })
  const { args, rows } = calls().at(-1)
  assert.deepEqual(args, ['threads', 'push', '--harness', 'amp', '--session', thread.id])
  assert.deepEqual(rows.map(r => r.parent), ['old', 'one'])
  assert.equal(rows[0].role, 'system')
  assert.equal(rows[1].usage.input, 12)
  assert.deepEqual(rows[1].content.at(-1).output, [{ type: 'image' }])
})

test('OpenCode records approved commands once and appends notices only to user text', async t => {
  const { root, calls } = fixture(t)
  const hooks = await AtuinPlugin({ directory: root })
  const sessionID = 'session'
  await hooks.event({ event: { type: 'session.created', properties: { info: { id: sessionID } } } })
  const parts = [{ type: 'text', text: 'user' }, { type: 'text', text: 'ignore', synthetic: true }]
  await hooks['chat.message']({ sessionID }, { parts })
  assert.deepEqual(parts.map(p => p.text), ['user\n\nnotice', 'ignore'])
  for (const callID of ['denied', 'allowed']) {
    const input = { sessionID, callID, tool: 'bash' }
    await hooks['tool.execute.before'](input, { args: { command: callID, description: 'check' } })
    if (callID === 'denied') continue
    await hooks['shell.env'](input)
    const result = { output: 'exceeding timeout 20 ms' }
    await hooks['tool.execute.after'](input, result)
    assert.ok(result.output.endsWith('notice'))
  }
  const history = calls().filter(c => c.args[0] === 'history')
  assert.equal(history.length, 2)
  assert.deepEqual(history[0].args.slice(-4), ['--intent', 'check', '--', 'allowed'])
  assert.deepEqual(history[1].args.slice(-3), ['history-id', '--exit', '124'])
})

test('OpenCode 2 only ends completed foreground commands and keeps prompt delivery', async t => {
  const { root, calls, on, fire } = fixture(t)
  const sessionID = 's'
  const messages = []
  const location = { directory: root }
  opencode.setup({
    session: { hook: on, get: async () => ({ location }), synthetic: m => messages.push(m) },
    event: { async *subscribe() { yield { type: 'session.created', data: { sessionID, location } } } },
    tool: { hook: on }, shell: { hook: on },
  })
  const prompt = { text: 'question' }
  await fire('prompt', { sessionID, prompt, delivery: 'queue' })
  assert.deepEqual(messages, [{ sessionID, text: 'activity', delivery: 'queue', resume: false }])
  assert.equal(prompt.text, 'question\n\nnotice')
  for (const id of ['background', 'foreground']) {
    const call = { id, sessionID, tool: 'shell', input: { command: 'pwd', description: 'directory' } }
    await fire('execute.before', call)
    await fire('create.before', { command: 'pwd', cwd: root })
    const metadata = id === 'background' ? { status: 'running' } : { exit: 4 }
    const result = { content: [], metadata }
    await fire('execute.after', { ...call, status: 'completed', result })
    assert.equal(result.content[0].text, 'notice')
  }
  const history = calls().filter(c => c.args[0] === 'history')
  assert.equal(history.length, 2)
  assert.deepEqual(history[1].args.slice(1, 6), ['end', 'history-id', '--exit', '4', '--duration'])
  assert.ok(BigInt(history[1].args.at(-1)) > 0n)
})

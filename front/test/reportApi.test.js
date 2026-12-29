import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { getReportResult, waitForReport } from '../src/services/reportApi.js'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })

function jsonResponse(detail, status = 409) {
  return new Response(JSON.stringify({ detail }), {
    status, headers: { 'Content-Type': 'application/json' },
  })
}

test('generation failure is an error with the server detail, never report HTML', async () => {
  globalThis.fetch = async () => jsonResponse('报告生成失败: Model disabled.')
  await assert.rejects(getReportResult('failed-generation'), error => {
    assert.equal(error.status, 409)
    assert.equal(error.message, '报告生成失败: Model disabled.')
    return true
  })
})

test('pending generation is polled until HTML succeeds', async () => {
  let calls = 0
  const polls = []
  globalThis.fetch = async () => ++calls === 1
    ? jsonResponse('报告尚未完成')
    : new Response('<html><body>报告尚未完成只是正文中的普通文字</body></html>', {
      headers: { 'Content-Type': 'text/html' },
    })
  const html = await waitForReport('generation', {
    intervalMs: 0, onPoll: value => polls.push(value),
  })
  assert.ok(html.startsWith('<html>'))
  assert.equal(calls, 2)
  assert.deepEqual(polls, [1, 2])
})

test('default polling continues beyond the former 300-poll limit', async () => {
  let calls = 0
  globalThis.fetch = async () => ++calls <= 305
    ? jsonResponse('报告尚未完成')
    : new Response('<html><body>完整报告</body></html>', {
      headers: { 'Content-Type': 'text/html' },
    })
  const html = await waitForReport('long-generation', { intervalMs: 0 })
  assert.ok(html.includes('完整报告'))
  assert.equal(calls, 306)
})

test('terminal generation failure stops polling immediately', async () => {
  let calls = 0
  globalThis.fetch = async () => {
    calls++
    return jsonResponse('报告生成失败: Error code: 403 - Model disabled.')
  }
  await assert.rejects(waitForReport('generation', { intervalMs: 0 }), /Model disabled/)
  assert.equal(calls, 1)
})

test('missing generation stops instead of waiting for timeout', async () => {
  globalThis.fetch = async () => jsonResponse('报告生成记录不存在', 404)
  await assert.rejects(waitForReport('unknown', { intervalMs: 0 }), /报告生成记录不存在/)
})

test('successful JSON error payload cannot become a preview', async () => {
  globalThis.fetch = async () => jsonResponse('unexpected error body', 200)
  await assert.rejects(waitForReport('generation', { intervalMs: 0 }), /没有返回有效的 HTML/)
})

test('pending generation respects the polling limit', async () => {
  let calls = 0
  globalThis.fetch = async () => { calls++; return jsonResponse('报告尚未完成') }
  await assert.rejects(waitForReport('generation', { intervalMs: 0, maxPolls: 2 }), /报告生成超时/)
  assert.equal(calls, 2)
})

test('leaving the generation cancels polling without requesting the old report', async () => {
  let calls = 0
  globalThis.fetch = async () => { calls++; return new Response('unexpected') }
  assert.equal(await waitForReport('old', { intervalMs: 0, shouldContinue: () => false }), null)
  assert.equal(calls, 0)
})

test('ongoing unlimited polling stops when the current task changes', async () => {
  let calls = 0
  let active = true
  globalThis.fetch = async () => {
    calls++
    active = false
    return jsonResponse('报告尚未完成')
  }
  const result = await waitForReport('old-generation', {
    intervalMs: 0, shouldContinue: () => active,
  })
  assert.equal(result, null)
  assert.equal(calls, 1)
})

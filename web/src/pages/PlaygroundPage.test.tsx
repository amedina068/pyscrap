import { QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { answers, renderWithClient } from '../testing'
import { PlaygroundPage } from './PlaygroundPage'

const BODY = '<img src=x onerror=alert(1)>'
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const sent = (fetch: { mock: { calls: unknown[][] } }, call = 0) =>
  JSON.parse((fetch.mock.calls[call]![1] as RequestInit).body as string)
/** Make fetch wait until the test calls finish(). */
function slowFetch() {
  let finish: (response: Response) => void = () => {}
  const fetch = vi.fn<typeof globalThis.fetch>(() => new Promise((resolve) => (finish = resolve)))
  vi.stubGlobal('fetch', fetch)
  return { fetch, finish: (body: unknown) => act(() => finish(new Response(JSON.stringify(body)))) }
}

afterEach(() => vi.useRealTimers())

test('one run at a time, the body stays text, and the curl line uses YOUR_API_KEY', async () => {
  const { fetch, finish } = slowFetch()
  renderWithClient(<PlaygroundPage />)
  type('URL', 'https://example.com/a?b=1')
  type('Extract rules (JSON)', `{"t": "it's"}`)
  fireEvent.click(screen.getByLabelText('Premium proxy'))
  const form = screen.getByRole('button', { name: 'Run' }).closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  expect(sent(fetch)).toEqual({ url: 'https://example.com/a?b=1',
    extract_rules: `{"t": "it's"}`, render_js: true, block_resources: true, premium_proxy: true })
  await finish({ status: 200, headers: { 'spb-cost': '5' }, duration_ms: 1500,
    body: BODY, truncated: true, binary: false })
  expect((await screen.findByText(BODY)).tagName).toBe('PRE')
  expect(document.querySelector('img')).toBeNull()
  expect(screen.getByRole('status').textContent).toBe('Status 200 in 1500 ms')
  expect(screen.getByText('spb-cost').nextSibling?.textContent).toBe('5')
  expect(screen.getByText(/cut at 2 MB/)).toBeTruthy()
  const curl = screen.getByText(/^curl/).textContent
  expect(curl).toMatch(`curl -G '${location.origin}/api/v1/' --data-urlencode 'api_key=YOUR_API_KEY'`)
  expect(curl).toMatch(`--data-urlencode 'extract_rules={"t": "it'\\''s"}'`)
  expect(curl).toMatch(`--data-urlencode 'premium_proxy=true'`)
})

test('Run keeps the focus, and the status announces the run every 10 s and the 400 reason', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
  const { finish } = slowFetch()
  renderWithClient(<PlaygroundPage />)
  type('URL', 'http://127.0.0.1/')
  const run = screen.getByRole('button', { name: 'Run' })
  run.focus()
  fireEvent.click(run)
  const status = screen.getByRole('status')
  await waitFor(() => expect(status.textContent).toBe('Running…'))
  expect([run.textContent, run.getAttribute('aria-disabled')]).toEqual(['Running…', 'true'])
  expect(document.activeElement).toBe(run)
  act(() => vi.advanceTimersByTime(9000))
  expect(status.textContent).toBe('Running…')
  act(() => vi.advanceTimersByTime(1000))
  expect(status.textContent).toBe('Running… 10 s')
  await finish({ status: 400, headers: {}, duration_ms: 10, truncated: false, binary: false,
    body: JSON.stringify({ message: 'the host 127.0.0.1 is not a public address' }) })
  await waitFor(() => expect(status.textContent)
    .toBe('Status 400 in 10 ms: the host 127.0.0.1 is not a public address'))
  expect([run.textContent, run.getAttribute('aria-disabled')]).toEqual(['Run', null])
  expect(document.activeElement).toBe(run)
})

test('an API error goes to the status line', async () => {
  answers([400, { message: 'only http and https URLs are allowed: ftp://example.com', field: '' }])
  renderWithClient(<PlaygroundPage />)
  type('URL', 'ftp://example.com')
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  await waitFor(() => expect(screen.getByRole('status').textContent)
    .toBe('only http and https URLs are allowed: ftp://example.com'))
})

test('curly quotes and a bare domain run, and bad JSON shows at the field', async () => {
  const fetch = answers([200, { status: 200, headers: {}, duration_ms: 5, body: 'ok', truncated: false, binary: false }])
  renderWithClient(<PlaygroundPage />)
  const url = screen.getByLabelText('URL') as HTMLInputElement
  const rules = screen.getByLabelText('Extract rules (JSON)') as HTMLTextAreaElement
  type('URL', 'example.com')
  type('Extract rules (JSON)', '{title: h1}')
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  expect(fetch).not.toHaveBeenCalled()
  expect(rules.getAttribute('aria-invalid')).toBe('true')
  const error = document.getElementById(rules.getAttribute('aria-describedby')!.split(' ')[1]!)!
  expect(error.textContent).toMatch(/^Extract rules \(JSON\) is not valid JSON\./)
  expect(document.activeElement).toBe(rules)
  type('Extract rules (JSON)', '{“title”: “h1”}')
  type('Wait for (CSS selector)', 'a[title=‘x’]')
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  expect(sent(fetch)).toMatchObject({ url: 'https://example.com', extract_rules: '{"title": "h1"}',
    wait_for: "a[title='x']" })
  expect([url.value, rules.value]).toEqual(['https://example.com', '{"title": "h1"}'])
  expect(rules.getAttribute('aria-invalid')).toBeNull()
})

test('the fields ask for the correct keyboard and have hints', () => {
  renderWithClient(<PlaygroundPage />)
  for (const label of ['Wait (ms)', 'Timeout (ms)'])
    expect(screen.getByLabelText(label).getAttribute('inputmode')).toBe('numeric')
  for (const label of ['URL', 'Wait for (CSS selector)', 'Country code', 'Extract rules (JSON)']) {
    const field = screen.getByLabelText(label)
    expect([field.getAttribute('autocapitalize'), field.getAttribute('spellcheck')]).toEqual(['off', 'false'])
  }
  expect(screen.getByLabelText('URL').getAttribute('type')).toBe('text')
  for (const label of ['URL', 'Wait (ms)', 'Wait for (CSS selector)', 'Timeout (ms)', 'Country code',
    'Extract rules (JSON)']) {
    const hint = document.getElementById(screen.getByLabelText(label).getAttribute('aria-describedby')!)
    expect(hint?.textContent).toBeTruthy()
  }
})

test('a return to the page during a run shows the run, blocks Run, and then shows the result', async () => {
  const { fetch, finish } = slowFetch()
  const { client, rerender } = renderWithClient(<PlaygroundPage />)
  const page = (ui: ReactNode) => rerender(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
  type('URL', 'https://example.com')
  type('Wait (ms)', '4000')
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  page(<h1>Keys</h1>)
  page(<PlaygroundPage />)
  expect((screen.getByLabelText('URL') as HTMLInputElement).value).toBe('https://example.com')
  const run = screen.getByRole('button', { name: 'Running…' })
  expect(run.getAttribute('aria-disabled')).toBe('true')
  fireEvent.click(run)
  expect(fetch).toHaveBeenCalledTimes(1)
  await finish({ status: 200, headers: {}, duration_ms: 4100, body: 'done', truncated: false, binary: false })
  await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Status 200 in 4100 ms'))
  expect(screen.getByText('done')).toBeTruthy()
  // A logout clears the query client. Then the old result does not show.
  act(() => client.clear())
  page(<h1>Keys</h1>)
  page(<PlaygroundPage />)
  expect(screen.queryByText('done')).toBeNull()
})

test('a run after a run, three times in a row and after a page change, shows each result', async () => {
  const done = (n: number) => [200, { status: 200, headers: {}, duration_ms: n, body: `body ${n}`,
    truncated: false, binary: false }] as [number, unknown]
  const fetch = answers(done(1), done(2), done(3), done(4))
  const { client, rerender } = renderWithClient(<PlaygroundPage />)
  const page = (ui: ReactNode) => rerender(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
  type('URL', 'https://example.com')
  for (const n of [1, 2, 3, 4]) {
    if (n === 3) type('URL', 'https://example.com/other')
    if (n === 4) {
      page(<h1>Keys</h1>)
      page(<PlaygroundPage />)
    }
    fireEvent.click(screen.getByRole('button', { name: 'Run' }))
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe(`Status 200 in ${n} ms`))
    expect(screen.getByText(`body ${n}`)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Run' }).getAttribute('aria-disabled')).toBeNull()
  }
  expect(fetch).toHaveBeenCalledTimes(4)
  expect(sent(fetch, 2).url).toBe('https://example.com/other')
})

test('a finished run marks the cached log as stale', async () => {
  const { finish } = slowFetch()
  const { client } = renderWithClient(<PlaygroundPage />)
  client.setQueryData(['log', { label: '' }], { pages: [], pageParams: [] })
  type('URL', 'https://example.com/')
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  expect(client.getQueryState(['log', { label: '' }])?.isInvalidated).toBe(false)
  await finish({ status: 200, headers: {}, duration_ms: 5, body: '', truncated: false, binary: false })
  await waitFor(() => expect(client.getQueryState(['log', { label: '' }])?.isInvalidated).toBe(true))
})

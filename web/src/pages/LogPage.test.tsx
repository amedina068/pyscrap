import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { renderWithClient } from '../testing'
import { LogPage } from './LogPage'

const at = (id: number, more = {}) => ({ id, created_at: '2026-12-14T09:30:00Z', key_label: 'ci',
  host: 'example.com', status: 200, kind: 'ok', duration_ms: 120, error: null, ...more })

/** Answer each API path from this table. An unknown path gets an empty log page. */
function serve(paths: Record<string, unknown>) {
  const fetch = vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(
    paths[url.replace('/admin/api', '')] ?? { rows: [], next_before: null }))))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

afterEach(() => history.replaceState(null, '', '/'))

test('Load more follows next_before and appends the next page once', async () => {
  const fetch = serve({
    '/log/labels': ['ci', 'playground'],
    '/log?': { rows: [at(9), at(8, { status: 500, kind: 'timeout', error: 'Timed out <b>x</b>' })], next_before: 8 },
    '/log?before=8': { rows: [at(7, { status: 403, kind: 'challenge' }), at(6, { status: 404, kind: 'target_error' })],
      next_before: null },
  })
  renderWithClient(<LogPage />)
  // A loaded machine can take more than the default 1 s to show the first page.
  fireEvent.click(await screen.findByRole('button', { name: 'Load more' }, { timeout: 5000 }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull())
  const rows = screen.getAllByRole('row').slice(1) as HTMLTableRowElement[]
  expect(rows.map((row) => row.cells[3]!.textContent)).toEqual(['200 OK', 'Timeout', 'Blocked', '404 Not Found'])
  expect(rows[1]!.cells[5]!.textContent).toBe('Timed out <b>x</b>')
  expect(rows[0]!.querySelector('time')?.title).toBe('2026-12-14 09:30:00 UTC')
  // Keyboard, touch and screen reader users cannot open a tooltip, so the UTC time is also text.
  expect(rows[0]!.cells[0]!.textContent).toMatch('(2026-12-14 09:30:00 UTC)')
  expect(screen.getByRole('status').textContent).toBe('4 rows shown.')
  expect(screen.getByRole('region', { name: 'Log rows' }).tabIndex).toBe(0)
  expect(fetch.mock.calls.filter(([url]) => url.endsWith('before=8'))).toHaveLength(1)
  expect(document.activeElement).toBe(screen.getByText('End of the log.'))
  expect(screen.getByRole('option', { name: 'playground' })).toBeTruthy()
})

test('the filters show the no-match state, and Clear filters goes back', async () => {
  const fetch = serve({ '/log/labels': [] })
  renderWithClient(<LogPage />)
  expect((await screen.findByText(/No requests yet/)).textContent).toMatch('/api/v1/')
  fireEvent.change(screen.getByLabelText('Host'), { target: { value: ' example.org ' } })
  fireEvent.click(screen.getByLabelText('Errors only'))
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  await waitFor(() => expect(screen.getByRole('status').textContent).toBe('No rows match these filters.'))
  expect(fetch).toHaveBeenCalledWith('/admin/api/log?host=example.org&errors=1', expect.anything())
  expect(location.search).toBe('?host=example.org&errors=1')
  fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[1]!)
  await screen.findByText(/No requests yet/)
  expect(screen.getByLabelText('Host')).toHaveProperty('value', '')
  expect(document.activeElement).toBe(screen.getByLabelText('Key'))
  expect(location.search).toBe('')
})

test('the filters come from the page URL, so that a reload keeps them', async () => {
  history.replaceState(null, '', '/log?key=ci&host=Example.com&errors=1')
  const fetch = serve({ '/log/labels': ['ci', 'playground'],
    '/log?label=ci&host=Example.com&errors=1': { rows: [at(3)], next_before: null } })
  renderWithClient(<LogPage />)
  await waitFor(() => expect(screen.getByRole('status').textContent).toBe('1 row shown.'))
  expect(fetch).not.toHaveBeenCalledWith('/admin/api/log?', expect.anything())
  await waitFor(() => expect(screen.getByLabelText('Key')).toHaveProperty('value', 'ci'))
  expect(screen.getByLabelText('Host')).toHaveProperty('value', 'Example.com')
  expect(screen.getByLabelText('Errors only')).toHaveProperty('checked', true)
})

test('the Host field says what it takes, and a phone keyboard does not change the text', () => {
  serve({ '/log/labels': [] })
  renderWithClient(<LogPage />)
  const host = screen.getByRole('textbox', { name: 'Host' })
  expect(host.getAttribute('aria-describedby')).toBeTruthy()
  expect(document.getElementById(host.getAttribute('aria-describedby')!)?.textContent)
    .toBe('A host name or a URL, for example example.com')
  expect([host.getAttribute('autocapitalize'), host.getAttribute('autocorrect'), host.getAttribute('spellcheck')])
    .toEqual(['off', 'off', 'false'])
})

test('an empty window goes on to the next page by itself and says that it searches', async () => {
  let release: (reply: Response) => void = () => {}
  const fetch = serve({ '/log/labels': ['ci'], '/log?label=ci&errors=1': { rows: [], next_before: 900001 } })
  const table = fetch.getMockImplementation()!
  fetch.mockImplementation((url: string) => url.includes('before=900001')
    ? new Promise<Response>((resolve) => { release = resolve }) : table(url))
  renderWithClient(<LogPage />)
  await screen.findByRole('option', { name: 'ci' })
  fireEvent.change(screen.getByLabelText('Key'), { target: { value: 'ci' } })
  fireEvent.click(screen.getByLabelText('Errors only'))
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Searching older requests…'))
  expect(screen.queryByText(/No rows match/)).toBeNull()
  expect(screen.getByRole('button', { name: 'Searching…' })).toHaveProperty('disabled', true)
  release(new Response(JSON.stringify({ rows: [at(5, { status: 500, kind: 'target_error' })], next_before: null })))
  await screen.findByText('500 Internal Server Error')
  expect(screen.getByRole('status').textContent).toBe('1 row shown.')
  expect(screen.queryByText(/No rows match/)).toBeNull()
  expect(fetch.mock.calls.filter(([url]) => url.includes('before='))).toHaveLength(1)
})

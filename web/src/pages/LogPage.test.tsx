import { fireEvent, screen, waitFor } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { renderWithClient } from '../testing'
import { LogPage } from './LogPage'

const at = (id: number, more = {}) => ({ id, created_at: '2026-12-14T09:30:00Z', key_label: 'ci',
  host: 'example.com', status: 200, kind: 'ok', duration_ms: 120, error: null, ...more })

/** Answer each API path from this table. An unknown path gets an empty log page. */
function serve(paths: Record<string, unknown>) {
  const fetch = vi.fn(async (url: string) => new Response(JSON.stringify(
    paths[url.replace('/admin/api', '')] ?? { rows: [], next_before: null })))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

test('Load more follows next_before and appends the next page once', async () => {
  const fetch = serve({
    '/log/labels': ['ci', 'playground'],
    '/log?': { rows: [at(9), at(8, { status: 500, kind: 'timeout', error: 'Timed out <b>x</b>' })], next_before: 8 },
    '/log?before=8': { rows: [at(7, { status: 403, kind: 'challenge' }), at(6, { status: 404, kind: 'target_error' })],
      next_before: null },
  })
  renderWithClient(<LogPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Load more' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull())
  const rows = screen.getAllByRole('row').slice(1) as HTMLTableRowElement[]
  expect(rows.map((row) => row.cells[3].textContent)).toEqual(['200 OK', 'Timeout', 'Blocked', '404 Not Found'])
  expect(rows[1].cells[5].textContent).toBe('Timed out <b>x</b>')
  expect(rows[0].querySelector('time')?.title).toBe('2026-12-14 09:30:00 UTC')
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
  await screen.findByText('No rows match these filters.')
  expect(fetch).toHaveBeenCalledWith('/admin/api/log?host=example.org&errors=1', expect.anything())
  fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[1])
  await screen.findByText(/No requests yet/)
  expect(screen.getByLabelText('Host')).toHaveProperty('value', '')
  expect(document.activeElement).toBe(screen.getByLabelText('Key'))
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
  expect(screen.getByRole('status').textContent).toBe('')
  expect(screen.queryByText(/No rows match/)).toBeNull()
  expect(fetch.mock.calls.filter(([url]) => url.includes('before='))).toHaveLength(1)
})

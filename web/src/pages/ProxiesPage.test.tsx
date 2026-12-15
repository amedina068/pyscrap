import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { answers, renderWithClient } from '../testing'
import { ProxiesPage } from './ProxiesPage'

const row = {
  id: 7, label: 'Home <img src=x onerror=alert(1)>', display: 'http://user:***@proxy.example.com:8080',
  country: 'us', premium: true, enabled: true, last_check_at: null, last_check_ok: null,
  last_check_error: null, last_exit_ip: null, created_at: '2026-12-01T10:00:00Z', error: null,
}
const lost = { ...row, id: 8, label: 'Old', error: 'Cannot decrypt this proxy. Add it again.' }
const REASON = 'Proxy authentication failed'
const body = (fetch: ReturnType<typeof answers>, call: number) =>
  JSON.parse(fetch.mock.calls[call][1].body)

test('a failed test announces the reason, and an unreadable row says so', async () => {
  const failed = { ...row, last_check_at: '2026-12-02T10:00:00Z', last_check_ok: false, last_check_error: REASON }
  const fetch = answers([200, [row, lost]], [200, { ok: false, exit_ip: null, latency_ms: 40, reason: REASON }],
    [200, [failed, lost]])
  renderWithClient(<ProxiesPage />)
  const cell = await screen.findByText(lost.error)
  expect(document.querySelector('img')).toBeNull()
  expect(within(cell.closest('tr')!).getByRole('button', { name: 'Test' })).toHaveProperty('disabled', true)
  const status = screen.getByRole('status')
  fireEvent.click(within(screen.getByRole('row', { name: /Home/ })).getByRole('button', { name: 'Test' }))
  expect(screen.getByRole('button', { name: 'Testing…' })).toBeTruthy()
  await waitFor(() => expect(status.textContent).toBe(`${row.label}: the test failed. ${REASON}`))
  expect(fetch.mock.calls[1][0]).toBe('/admin/api/proxies/7/test')
  await waitFor(() => expect(screen.getByRole('row', { name: /Home/ }).textContent).toMatch(`Failed: ${REASON}`))
})

test('add shows a field error, and edit keeps the stored URL', async () => {
  const fetch = answers([200, []], [400, { message: 'The scheme must be http or https.', field: 'url' }],
    [201, row], [200, [row]], [200, row], [200, [row]])
  renderWithClient(<ProxiesPage />)
  expect((await screen.findByText(/requests go direct/)).textContent).toMatch('country_code have no effect')
  fireEvent.click(screen.getByRole('button', { name: 'Add proxy' }))
  fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Home' } })
  fireEvent.change(screen.getByLabelText('Proxy URL'), { target: { value: 'ftp://x' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  const url = screen.getByLabelText('Proxy URL')
  await waitFor(() => expect(url.getAttribute('aria-invalid')).toBe('true'))
  expect(screen.getByRole('alert').textContent).toBe('The scheme must be http or https.')
  expect(url.getAttribute('aria-describedby')).toBe(screen.getByRole('alert').id)
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByRole('row', { name: /Home/ })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(body(fetch, 2)).toEqual({ label: 'Home', url: 'ftp://x', country: null, premium: false })

  fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
  fireEvent.click(screen.getByLabelText('Enabled'))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(fetch.mock.calls[4][1].method).toBe('PUT')
  expect(body(fetch, 4)).toEqual({ label: row.label, url: null, country: 'us', premium: true, enabled: false })
})

test('delete needs a confirm that starts on Cancel', async () => {
  const fetch = answers([200, [row]], [204], [200, []])
  renderWithClient(<ProxiesPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
  const dialog = screen.getByRole('dialog', { name: 'Delete proxy' })
  expect(dialog.textContent).toMatch(`Delete ${row.label}? Requests stop using this proxy at once.`)
  expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
  await screen.findByText(/requests go direct/)
  expect(fetch.mock.calls[1]).toEqual(['/admin/api/proxies/7', expect.objectContaining({ method: 'DELETE' })])
})

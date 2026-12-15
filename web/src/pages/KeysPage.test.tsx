import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { answers, renderWithClient } from '../testing'
import { KeysPage } from './KeysPage'

const row = { id: 1, name: 'ci <img src=x onerror=alert(1)>', prefix: 'psk_abcd', monthly_quota: 1000,
  max_concurrency: null, created_at: '2026-12-01T10:00:00Z', revoked_at: null, last_used_at: null, used: 12 }
const KEY = 'psk_abcdefghijklmnopqrstuvwxyz012345'
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

test('create checks the fields, then shows the key one time, selected, with a copy fallback', async () => {
  const fetch = answers([200, []], [422, { message: 'The log uses this name. Use another name.', field: 'name' }],
    [201, { ...row, key: KEY }], [200, [row]])
  renderWithClient(<KeysPage />)
  await screen.findByText('No API keys yet. Create one to start scraping.')
  fireEvent.click(screen.getByRole('button', { name: 'Create key' }))
  type('Name', 'playground')
  type('Monthly quota', '0')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  expect(screen.getByRole('alert').textContent).toBe('Use a whole number above 0, or leave it empty.')
  expect(fetch).toHaveBeenCalledTimes(1)
  type('Monthly quota', '')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  await waitFor(() => expect(screen.getByLabelText('Name').getAttribute('aria-invalid')).toBe('true'))
  type('Name', 'ci')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  const key = (await screen.findByLabelText('API key')) as HTMLInputElement
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ name: 'ci', monthly_quota: null, max_concurrency: null })
  expect([key.value, key.readOnly, key.selectionStart, key.selectionEnd]).toEqual([KEY, true, 0, KEY.length])
  expect(document.activeElement).toBe(key)
  expect(screen.getByRole('dialog').textContent).toMatch('You cannot see this key again.')
  expect(screen.getByText(/curl/).textContent).toBe(`curl '${location.origin}/api/v1/?api_key=${KEY}&url=https://example.com'`)
  const status = screen.getByRole('status')
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
  await waitFor(() => expect(status.textContent).toBe('Copy failed. Select the key and copy it.'))
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
  await waitFor(() => expect(status.textContent).toBe('Copied'))
  expect(writeText).toHaveBeenCalledWith(KEY)
  Reflect.deleteProperty(navigator, 'clipboard')
})

test('the list shows usage and the revoked state, and revoke needs a confirm', async () => {
  const old = { ...row, id: 2, name: 'old', revoked_at: '2026-12-05T10:00:00Z', last_used_at: '2026-12-04T10:00:00Z' }
  const fetch = answers([200, [row, old]], [204])
  const after = JSON.stringify([{ ...row, revoked_at: old.revoked_at }, old]) // A slow refetch, as on a network.
  fetch.mockImplementationOnce(() => new Promise((done) => setTimeout(() => done(new Response(after)), 50)))
  renderWithClient(<main><KeysPage /></main>)
  const oldRow = await screen.findByRole('row', { name: /old/ })
  expect(oldRow.textContent).toMatch('Revoked')
  expect(within(oldRow).queryByRole('button', { name: /^Revoke/ })).toBeNull()
  expect(oldRow.querySelector('time')?.title).toBe('2026-12-04 10:00:00 UTC')
  expect(document.querySelector('img')).toBeNull()
  const trigger = screen.getByRole('button', { name: `Revoke ${row.name}` })
  trigger.focus() // As a real click does. The Dialog returns the focus to its trigger.
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog', { name: 'Revoke key' })
  expect(dialog.textContent).toMatch(`Revoke ${row.name}? Clients that use this key get 401 at once.`)
  expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  fireEvent.click(within(dialog).getByRole('button', { name: 'Revoke' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Revoke/ })).toBeNull())
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Keys' }))
  expect(fetch.mock.calls[1]).toEqual(['/admin/api/keys/1/revoke', expect.objectContaining({ method: 'POST' })])
})

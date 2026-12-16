import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { answers, renderWithClient } from '../testing'
import { KeysPage } from './KeysPage'

const row = { id: 1, name: 'ci <img src=x onerror=alert(1)>', prefix: 'psk_abcd', monthly_quota: 1000,
  max_concurrency: null, created_at: '2026-12-01T10:00:00Z', revoked_at: null, last_used_at: null, used: 12 }
const KEY = 'psk_abcdefghijklmnopqrstuvwxyz012345'
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const escape = () => fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))
// A slow answer, as on a network, so the test can see the busy button.
const slow = (fetch: ReturnType<typeof answers>, status: number, body: unknown) =>
  fetch.mockImplementationOnce(() => new Promise((done) =>
    setTimeout(() => done(new Response(JSON.stringify(body), { status })), 50)))

afterEach(() => {
  vi.useRealTimers()
  Reflect.deleteProperty(navigator, 'clipboard')
})

test('create checks the fields, sends one request, and moves the focus to the field with the error', async () => {
  const fetch = answers([200, []])
  slow(fetch, 422, { message: 'Type a name.', field: 'name' })
  renderWithClient(<KeysPage />)
  await screen.findByText('No API keys yet. Create one to start scraping.')
  fireEvent.click(screen.getByRole('button', { name: 'Create key' }))
  const name = screen.getByLabelText('Name')
  expect(name.getAttribute('maxlength')).toBe('100')
  for (const label of ['Monthly quota', 'Max concurrency']) {
    const input = screen.getByLabelText(label)
    const hint = document.getElementById(input.getAttribute('aria-describedby')!)
    expect(hint?.textContent).toMatch('Leave it empty for no limit.')
  }
  type('Name', 'ci')
  type('Monthly quota', '0')
  const create = screen.getByRole('button', { name: 'Create' })
  fireEvent.click(create)
  expect(screen.getByRole('alert').textContent).toBe('Use a whole number above 0, or leave it empty.')
  expect(document.activeElement).toBe(screen.getByLabelText('Monthly quota'))
  expect(fetch).toHaveBeenCalledTimes(1)
  type('Monthly quota', '')
  type('Name', '   ')
  create.focus()
  fireEvent.click(create)
  fireEvent.click(create)
  await waitFor(() => expect(create.textContent).toBe('Creating…'))
  expect([create.getAttribute('aria-disabled'), document.activeElement]).toEqual(['true', create])
  fireEvent.click(create)
  await waitFor(() => expect(name.getAttribute('aria-invalid')).toBe('true'))
  expect(document.activeElement).toBe(name)
  expect(name.getAttribute('aria-describedby')).toBe(screen.getByRole('alert').id)
  expect(screen.getByRole('alert').textContent).toBe('Type a name.')
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(JSON.parse(fetch.mock.calls[1]![1].body)).toEqual({ name: '', monthly_quota: null, max_concurrency: null })
})

test('the new key shows one time, selected, Escape keeps it, and the key and the command copy', async () => {
  const fetch = answers([200, []], [201, { ...row, key: KEY }], [200, [row]])
  renderWithClient(<KeysPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Create key' }))
  type('Name', 'ci')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  const key = (await screen.findByLabelText('API key')) as HTMLInputElement
  expect(JSON.parse(fetch.mock.calls[1]![1].body)).toEqual({ name: 'ci', monthly_quota: null, max_concurrency: null })
  expect([key.value, key.readOnly, key.selectionStart, key.selectionEnd]).toEqual([KEY, true, 0, KEY.length])
  expect(key.hasAttribute('size')).toBe(false)
  expect(document.activeElement).toBe(key)
  escape()
  expect(screen.getByRole('dialog', { name: 'Your new key' }).textContent).toMatch('You cannot see this key again.')
  const command = `curl '${location.origin}/api/v1/?api_key=${KEY}&url=https://example.com'`
  expect(screen.getByText(/^curl/).textContent).toBe(command)
  expect(screen.getByText('Test it in a terminal:')).not.toBeNull()
  const status = within(screen.getByRole('dialog')).getByRole('status')
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
  await waitFor(() => expect(status.textContent).toBe('Copy failed. Select the key and copy it.'))
  fireEvent.click(screen.getByRole('button', { name: 'Copy command' }))
  await waitFor(() => expect(status.textContent).toBe('Copy failed. Select the command and copy it.'))
  expect(document.getSelection()?.toString()).toBe(command)
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
  await waitFor(() => expect(status.textContent).toBe('Copied'))
  fireEvent.click(screen.getByRole('button', { name: 'Copy command' }))
  await waitFor(() => expect(status.textContent).toBe('Command copied'))
  expect(writeText.mock.calls).toEqual([[KEY], [command]])
  fireEvent.click(screen.getByRole('button', { name: 'Done' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the create dialog closes on Escape before the key shows', async () => {
  answers([200, []])
  renderWithClient(<KeysPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Create key' }))
  escape()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the list scrolls in its own box and shows usage, the quota state and the revoked state', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-15T12:00:00Z'))
  const full = { ...row, id: 3, name: 'full', monthly_quota: 3, used: 3 }
  const old = { ...row, id: 2, name: 'old', revoked_at: '2026-12-05T10:00:00Z', last_used_at: '2026-12-04T10:00:00Z' }
  answers([200, [row, old, full]])
  renderWithClient(<KeysPage />)
  const oldRow = await screen.findByRole('row', { name: /old/ })
  const region = screen.getByRole('region', { name: 'Keys' })
  expect([region.className, region.getAttribute('tabindex')]).toEqual(['table-scroll', '0'])
  expect(region.querySelector('table')).not.toBeNull()
  expect(oldRow.textContent).toMatch('Revoked')
  expect(within(oldRow).queryByRole('button', { name: /^Revoke/ })).toBeNull()
  expect(oldRow.querySelector('time')?.title).toBe('2026-12-04 10:00:00 UTC')
  expect(document.querySelector('img')).toBeNull()
  const fullRow = screen.getByRole('row', { name: /^full/ })
  expect(fullRow.textContent).toMatch('3 of 3')
  expect(fullRow.textContent).toMatch('Quota reached. Resets on 2027-01-01 (UTC).')
  expect(screen.getByRole('row', { name: /^ci/ }).textContent).toMatch('Active')
})

test('revoke needs a confirm, sends one request, announces the result and moves the focus', async () => {
  const fetch = answers([200, [row]], [204])
  slow(fetch, 200, [{ ...row, revoked_at: '2026-12-05T10:00:00Z' }])
  renderWithClient(<main><KeysPage /></main>)
  const trigger = await screen.findByRole('button', { name: `Revoke ${row.name}` })
  trigger.focus() // As a real click does. The Dialog returns the focus to its trigger.
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog', { name: 'Revoke key' })
  expect(dialog.textContent).toMatch(`Revoke ${row.name}? Clients that use this key get 401 at once.`)
  expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  const revoke = within(dialog).getByRole('button', { name: 'Revoke' })
  revoke.focus()
  fireEvent.click(revoke)
  fireEvent.click(revoke)
  await waitFor(() => expect(revoke.textContent).toBe('Revoking…'))
  expect([revoke.getAttribute('aria-disabled'), document.activeElement]).toEqual(['true', revoke])
  fireEvent.click(revoke)
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Revoke/ })).toBeNull())
  expect(screen.getByRole('status').textContent).toBe(`Key ${row.name} revoked.`)
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Keys' }))
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(fetch.mock.calls[1]).toEqual(['/admin/api/keys/1/revoke', expect.objectContaining({ method: 'POST' })])
})

test('Cancel and Escape do not close the dialog while the key is in creation', async () => {
  const fetch = answers([200, []])
  slow(fetch, 201, { ...row, key: KEY })
  renderWithClient(<KeysPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Create key' }))
  type('Name', 'ci')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  await screen.findByRole('button', { name: 'Creating…' })
  const cancel = screen.getByRole('button', { name: 'Cancel' })
  expect(cancel.getAttribute('aria-disabled')).toBe('true')
  fireEvent.click(cancel)
  escape()
  expect(((await screen.findByLabelText('API key')) as HTMLInputElement).value).toBe(KEY)
})

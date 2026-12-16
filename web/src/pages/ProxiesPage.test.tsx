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
const COUNTRY = 'Use two letters, for example us.'
const body = (fetch: ReturnType<typeof answers>, call: number) =>
  JSON.parse(fetch.mock.calls[call]![1].body)
// The Dialog sends the focus to the heading of <main> when its trigger is gone.
const renderPage = () => renderWithClient(<main><ProxiesPage /></main>)

test('a test keeps the focus, sends one request, announces the reason, and an unreadable row says so', async () => {
  const failed = { ...row, last_check_at: '2026-12-02T10:00:00Z', last_check_ok: false, last_check_error: REASON }
  const fetch = answers([200, [row, lost]], [200, { ok: false, exit_ip: null, latency_ms: 40, reason: REASON }],
    [200, [failed, lost]])
  renderPage()
  const cell = await screen.findByText(lost.error)
  expect(document.querySelector('img')).toBeNull()
  const region = screen.getByRole('region', { name: 'Proxies' })
  expect([region.className, region.getAttribute('tabindex')]).toEqual(['table-scroll', '0'])
  expect(region.querySelector('table')).not.toBeNull()
  expect(within(cell.closest('tr')!).getByRole('button', { name: 'Test Old' })).toHaveProperty('disabled', true)
  const status = screen.getByRole('status')
  const button = screen.getByRole('button', { name: `Test ${row.label}` })
  button.focus()
  fireEvent.click(button)
  fireEvent.click(button)
  expect(screen.getByRole('button', { name: `Testing… ${row.label}` })).toBe(button)
  expect(button.getAttribute('aria-disabled')).toBe('true')
  expect(document.activeElement).toBe(button)
  await waitFor(() => expect(status.textContent).toBe(`${row.label}: the test failed. ${REASON}`))
  expect(fetch.mock.calls[1]![0]).toBe('/admin/api/proxies/7/test')
  await waitFor(() => expect(screen.getByRole('row', { name: /Home/ }).textContent).toMatch(`Failed: ${REASON}`))
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(document.activeElement).toBe(button)
})

test('add warns, sends one request, shows a 422 at the field, and announces the result', async () => {
  const fetch = answers([200, []], [422, { message: COUNTRY, field: 'country' }], [201, row], [200, [row]])
  renderPage()
  await screen.findByText(/requests go direct/)
  fireEvent.click(screen.getByRole('button', { name: 'Add proxy' }))
  expect(screen.getByRole('dialog', { name: 'Add proxy' }).textContent)
    .toMatch('Every scrape uses this proxy at once. Test it after you save.')
  const url = screen.getByLabelText('Proxy URL')
  expect([url.getAttribute('type'), url.getAttribute('autocapitalize'), url.getAttribute('spellcheck')])
    .toEqual(['url', 'off', 'false'])
  fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Home' } })
  fireEvent.change(url, { target: { value: 'http://u:password123@203.0.113.20:3128' } })
  const country = screen.getByLabelText('Country')
  fireEvent.change(country, { target: { value: '1a' } })
  const save = screen.getByRole('button', { name: 'Save' })
  fireEvent.click(save)
  fireEvent.click(save)
  await waitFor(() => expect(country.getAttribute('aria-invalid')).toBe('true'))
  expect(document.activeElement).toBe(country)
  expect(country.parentElement!.textContent).toMatch(`Empty means any country. ${COUNTRY}`)
  expect(fetch).toHaveBeenCalledTimes(2)
  fireEvent.change(country, { target: { value: '' } })
  fireEvent.click(save)
  fireEvent.click(save)
  await screen.findByRole('row', { name: /Home/ })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(4)
  expect(body(fetch, 2)).toEqual({ label: 'Home', url: 'http://u:password123@203.0.113.20:3128',
    country: null, premium: false })
  expect(screen.getByRole('status').textContent).toBe(`Proxy ${row.label} added.`)
})

test('a 400 at the URL shows under it, and edit keeps the stored URL', async () => {
  const fetch = answers([200, [row]], [400, { message: 'The scheme must be http or https.', field: 'url' }],
    [200, row], [200, [row]])
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: `Edit ${row.label}` }))
  const url = screen.getByLabelText('Proxy URL')
  fireEvent.change(url, { target: { value: 'ftp://x' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(url.getAttribute('aria-invalid')).toBe('true'))
  expect(screen.getByRole('alert').textContent).toBe('The scheme must be http or https.')
  expect(url.getAttribute('aria-describedby')).toBe(`proxy-url-hint ${screen.getByRole('alert').id}`)
  fireEvent.change(url, { target: { value: '' } })
  fireEvent.click(screen.getByLabelText('Enabled'))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(fetch.mock.calls[2]![1].method).toBe('PUT')
  expect(body(fetch, 2)).toEqual({ label: row.label, url: null, country: 'us', premium: true, enabled: false })
  expect(screen.getByRole('status').textContent).toBe(`Proxy ${row.label} saved.`)
})

test('delete starts on Cancel, shows the URL, sends one request, and moves the focus to the heading', async () => {
  const fetch = answers([200, [row]], [204], [200, []])
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: `Delete ${row.label}` }))
  const dialog = screen.getByRole('dialog', { name: 'Delete proxy' })
  expect(dialog.textContent).toMatch(`Delete ${row.label}? Requests stop using this proxy at once.`)
  expect(dialog.textContent).toMatch(`Proxy URL: ${row.display}`)
  expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  const remove = within(dialog).getByRole('button', { name: 'Delete' })
  fireEvent.click(remove)
  fireEvent.click(remove)
  await screen.findByText(/requests go direct/)
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(fetch.mock.calls[1]).toEqual(['/admin/api/proxies/7', expect.objectContaining({ method: 'DELETE' })])
  expect(screen.getByRole('status').textContent).toBe(`Proxy ${row.label} deleted.`)
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Proxies' })))
})

test('a second delete with the same text clears the status first, so it is announced again', async () => {
  const twin = { ...row, id: 9 }
  answers([200, [row, twin]], [204], [200, [twin]], [204], [200, []])
  renderPage()
  const status = screen.getByRole('status')
  for (const proxy of [row, twin]) {
    fireEvent.click((await screen.findAllByRole('button', { name: `Delete ${proxy.label}` }))[0]!)
    expect(status.textContent).toBe('')
    const dialog = screen.getByRole('dialog', { name: 'Delete proxy' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(status.textContent).toBe(`Proxy ${proxy.label} deleted.`))
  }
})

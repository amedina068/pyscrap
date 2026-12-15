import { fireEvent, screen, waitFor } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { renderWithClient } from '../testing'
import { PlaygroundPage } from './PlaygroundPage'

const BODY = '<img src=x onerror=alert(1)>'
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

test('one run at a time, the body stays text, and the curl line uses YOUR_API_KEY', async () => {
  let finish: (response: Response) => void = () => {}
  const fetch = vi.fn<typeof globalThis.fetch>(() => new Promise((resolve) => (finish = resolve)))
  vi.stubGlobal('fetch', fetch)
  renderWithClient(<PlaygroundPage />)
  type('URL', 'https://example.com/a?b=1')
  type('Extract rules (JSON)', `{"t": "it's"}`)
  fireEvent.click(screen.getByLabelText('Premium proxy'))
  const form = screen.getByRole('button', { name: 'Run' }).closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  expect(screen.getByRole('button', { name: 'Running… 0 s' })).toHaveProperty('disabled', true)
  expect(JSON.parse(fetch.mock.calls[0][1]!.body as string)).toEqual({ url: 'https://example.com/a?b=1',
    extract_rules: `{"t": "it's"}`, render_js: true, block_resources: true, premium_proxy: true })
  finish(new Response(JSON.stringify({ status: 200, headers: { 'spb-cost': '5' }, duration_ms: 1500,
    body: BODY, truncated: true, binary: false })))
  expect((await screen.findByText(BODY)).tagName).toBe('PRE')
  expect(document.querySelector('img')).toBeNull()
  expect(screen.getByRole('heading', { name: 'Status 200 in 1500 ms' })).toBeTruthy()
  expect(screen.getByText('spb-cost').nextSibling?.textContent).toBe('5')
  expect(screen.getByText(/cut at 2 MB/)).toBeTruthy()
  const curl = screen.getByText(/^curl/).textContent
  expect(curl).toMatch(`curl -G '${location.origin}/api/v1/' --data-urlencode 'api_key=YOUR_API_KEY'`)
  expect(curl).toMatch(`--data-urlencode 'extract_rules={"t": "it'\\''s"}'`)
  expect(curl).toMatch(`--data-urlencode 'premium_proxy=true'`)
})

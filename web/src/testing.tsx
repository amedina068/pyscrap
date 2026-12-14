import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactNode } from 'react'
import { vi } from 'vitest'

/** Render with a new query client that does not retry. Return the client too. */
export function renderWithClient(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return { client, ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>) }
}

/** Make fetch answer with these responses in turn. null is a network failure. */
export function answers(...replies: ([number, unknown?] | null)[]) {
  const fetch = vi.fn()
  for (const reply of replies) {
    const body = reply?.[1] === undefined ? null : JSON.stringify(reply[1])
    if (reply) fetch.mockResolvedValueOnce(new Response(body, { status: reply[0] }))
    else fetch.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  }
  vi.stubGlobal('fetch', fetch)
  return fetch
}

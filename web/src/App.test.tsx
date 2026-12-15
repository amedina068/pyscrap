import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import { App } from './App'
import { answers, renderWithClient } from './testing'

beforeEach(() => history.replaceState(null, '', '/keys'))

test('the boot gate routes to setup while no owner exists', async () => {
  answers([200, { needs_setup: true }], [200, { needs_setup: true, token_ok: true }])
  renderWithClient(<App />)
  expect(await screen.findByRole('heading', { name: 'Set up pyscrap' })).toBeTruthy()
  await waitFor(() => expect(location.pathname).toBe('/setup'))
})

const READY = [200, { needs_setup: false }] as [number, unknown]
const NO_SESSION = [401, { message: 'Log in first.', field: '' }] as [number, unknown]

test('the shell marks the current page and follows the nav links', async () => {
  answers(READY, [204])
  renderWithClient(<App />)
  const keys = await screen.findByRole('link', { name: 'Keys' })
  expect(keys.getAttribute('aria-current')).toBe('page')
  fireEvent.click(screen.getByRole('link', { name: 'Log' }))
  expect(await screen.findByRole('heading', { name: 'Log' })).toBeTruthy()
  expect(location.pathname).toBe('/log')
  expect(keys.getAttribute('aria-current')).toBeNull()
  expect(document.title).toBe('Log · pyscrap')
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Log' }))
})

test('a visitor without a session goes to the login page', async () => {
  // The 401 clears the cache, so setup-status loads again.
  answers(READY, NO_SESSION, READY, NO_SESSION)
  renderWithClient(<App />)
  expect(await screen.findByRole('heading', { name: 'Log in to pyscrap' })).toBeTruthy()
  expect(location.pathname + location.search).toBe('/login?next=%2Fkeys')
  expect(screen.queryByRole('link', { name: 'Keys' })).toBeNull()
})

test('a failed background refetch of setup-status keeps the shell', async () => {
  answers(READY, [204], null)
  const { client } = renderWithClient(<App />)
  await screen.findByRole('link', { name: 'Keys' })
  await act(async () => {
    await client.refetchQueries({ queryKey: ['setup-status'] })
    // TanStack Query tells the observers in a setTimeout batch.
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  expect(screen.getByRole('link', { name: 'Keys' })).toBeTruthy()
})

test('a network failure shows a retry button', async () => {
  answers(null, READY, [204])
  renderWithClient(<App />)
  expect((await screen.findByRole('alert')).textContent).toBe('Cannot reach the server. Retry')
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('heading', { name: 'Keys' })).toBeTruthy()
})

test('logout clears the query cache and goes to the login page', async () => {
  answers(READY, [204], [200, []], [204], READY, NO_SESSION)
  const { client } = renderWithClient(<App />)
  client.setQueryData(['keys'], [])
  fireEvent.click(await screen.findByRole('button', { name: 'Log out on all devices' }))
  expect(await screen.findByRole('heading', { name: 'Log in to pyscrap' })).toBeTruthy()
  expect(client.getQueryData(['keys'])).toBeUndefined()
})

test('a logged-in owner who opens the login page goes to Keys', async () => {
  history.replaceState(null, '', '/login?next=%2Flogin')
  answers(READY, [204], [200, []])
  renderWithClient(<App />)
  expect(await screen.findByRole('heading', { name: 'Keys' })).toBeTruthy()
  expect(location.pathname + location.search).toBe('/keys')
})

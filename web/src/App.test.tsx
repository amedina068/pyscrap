import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import { App } from './App'
import { answers, renderWithClient } from './testing'

beforeEach(() => history.replaceState(null, '', '/keys'))

test('the boot gate routes to setup while no owner exists', async () => {
  answers([200, { needs_setup: true }])
  renderWithClient(<App />)
  expect(await screen.findByRole('heading', { name: 'Set up pyscrap' })).toBeTruthy()
  await waitFor(() => expect(location.pathname).toBe('/setup'))
})

test('the shell marks the current page and follows the nav links', async () => {
  answers([200, { needs_setup: false }])
  renderWithClient(<App />)
  const keys = await screen.findByRole('link', { name: 'Keys' })
  expect(keys.getAttribute('aria-current')).toBe('page')
  fireEvent.click(screen.getByRole('link', { name: 'Log' }))
  expect(await screen.findByRole('heading', { name: 'Log' })).toBeTruthy()
  expect(location.pathname).toBe('/log')
  expect(keys.getAttribute('aria-current')).toBeNull()
})

test('a network failure shows a retry button', async () => {
  answers(null, [200, { needs_setup: false }])
  renderWithClient(<App />)
  expect((await screen.findByRole('alert')).textContent).toBe('Cannot reach the server. Retry')
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('heading', { name: 'Keys' })).toBeTruthy()
})

test('logout goes to the login page', async () => {
  answers([200, { needs_setup: false }], [204])
  renderWithClient(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Log out' }))
  await waitFor(() => expect(location.pathname).toBe('/login'))
})

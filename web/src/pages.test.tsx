import { fireEvent, screen, waitFor } from '@testing-library/react'
import { expect, test } from 'vitest'
import { LoginPage } from './pages/LoginPage'
import { SetupPage } from './pages/SetupPage'
import { answers, renderWithClient } from './testing'

function submit(label: string, password: string, button: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: button }))
}

test('setup removes the token, blocks a short password, and goes to Keys', async () => {
  history.replaceState(null, '', '/setup?token=abc')
  const fetch = answers([204])
  renderWithClient(<SetupPage />)
  expect(location.search).toBe('')
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Set up pyscrap' }))
  submit('Owner password', 'a'.repeat(11), 'Save password')
  expect(screen.getByRole('alert').textContent).toMatch('too short')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(fetch).not.toHaveBeenCalled()
  fireEvent.click(screen.getByLabelText('Show password'))
  expect(screen.getByLabelText('Owner password').getAttribute('type')).toBe('text')
  submit('Owner password', 'a'.repeat(12), 'Save password')
  await waitFor(() => expect(location.pathname).toBe('/keys'))
  const body = JSON.parse(fetch.mock.calls[0][1].body)
  expect(body).toEqual({ token: 'abc', password: 'a'.repeat(12) })
})

test('a used link shows the invalid-link copy', async () => {
  history.replaceState(null, '', '/setup?token=used')
  answers([403, { message: 'This setup link is not valid or was already used.', field: 'token' }])
  renderWithClient(<SetupPage />)
  submit('Owner password', 'a'.repeat(12), 'Save password')
  expect((await screen.findByRole('alert')).textContent).toMatch('run pyscrap setup-url')
  expect(screen.queryByLabelText('Owner password')).toBeNull()
})

test.each([
  [401, 'Wrong password.'],
  [429, 'Too many failed attempts. Try again in 15 minutes.'],
])('login shows the %i message', async (status, message) => {
  history.replaceState(null, '', '/login')
  answers([status, { message, field: 'password' }])
  renderWithClient(<LoginPage />)
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Log in to pyscrap' }))
  submit('Password', 'x', 'Log in')
  expect((await screen.findByRole('alert')).textContent).toBe(message)
  expect(location.pathname).toBe('/login')
})

test.each([
  ['//evil.example', '/keys'],
  ['%2Flog', '/log'],
])('login with next=%s goes to %s', async (next, path) => {
  history.replaceState(null, '', `/login?next=${next}`)
  answers([204])
  const { client } = renderWithClient(<LoginPage />)
  submit('Password', 'a'.repeat(12), 'Log in')
  await waitFor(() => expect(location.pathname).toBe(path))
  // The shell then shows at once, and no old 401 of the session probe shows.
  expect(client.getQueryData(['session'])).toBe(true)
})

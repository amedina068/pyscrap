import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import { LoginPage } from './pages/LoginPage'
import { SetupPage } from './pages/SetupPage'
import { answers, renderWithClient } from './testing'

beforeEach(() => sessionStorage.clear())

function submit(label: string, password: string, button: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: button }))
}

/** The error must be linked to the field, and the field must be marked as not valid. */
function expectLinked(label: string) {
  const field = screen.getByLabelText(label)
  const alert = screen.getByRole('alert')
  expect(field.getAttribute('aria-invalid')).toBe('true')
  expect(field.getAttribute('aria-describedby')?.split(' ')).toContain(alert.id)
}

const TOKEN_OK = [200, { needs_setup: true, token_ok: true }] as [number, unknown]
const NOT_VALID = 'This setup link is not valid. A newer setup URL replaced it.'

test('setup removes the token, blocks a short password, and goes to Keys', async () => {
  history.replaceState(null, '', '/setup?token=abc')
  const fetch = answers(TOKEN_OK, [204])
  renderWithClient(<SetupPage />)
  expect(location.search).toBe('')
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Set up pyscrap' }))
  await screen.findByLabelText('Owner password')
  expect(fetch.mock.calls[0]![0]).toBe('/admin/api/setup/status?token=abc')
  submit('Owner password', 'a'.repeat(11), 'Save password')
  expect(screen.getByRole('alert').textContent).toMatch('too short')
  expectLinked('Owner password')
  submit('Owner password', ' '.repeat(12), 'Save password')
  expect(screen.getByRole('alert').textContent).toMatch('other than spaces')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(fetch).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByLabelText('Show password'))
  expect(screen.getByLabelText('Owner password').getAttribute('type')).toBe('text')
  submit('Owner password', 'a'.repeat(12), 'Save password')
  await waitFor(() => expect(location.pathname).toBe('/keys'))
  const body = JSON.parse(fetch.mock.calls[1]![1].body)
  expect(body).toEqual({ token: 'abc', password: 'a'.repeat(12) })
  expect(sessionStorage.length).toBe(0)
})

test('an old setup link shows the server message before the form', async () => {
  history.replaceState(null, '', '/setup?token=old')
  answers([200, { needs_setup: true, token_ok: false, message: NOT_VALID }])
  renderWithClient(<SetupPage />)
  expect((await screen.findByRole('alert')).textContent).toBe(NOT_VALID)
  expect(screen.queryByLabelText('Owner password')).toBeNull()
})

test('a reload of the setup page keeps the form', async () => {
  history.replaceState(null, '', '/setup?token=abc')
  answers(TOKEN_OK)
  const { unmount } = renderWithClient(<SetupPage />)
  await screen.findByLabelText('Owner password')
  unmount()
  const fetch = answers(TOKEN_OK)
  renderWithClient(<SetupPage />)
  expect(await screen.findByLabelText('Owner password')).toBeTruthy()
  expect(fetch.mock.calls[0]![0]).toBe('/admin/api/setup/status?token=abc')
})

test('a used link shows the server message and no form', async () => {
  history.replaceState(null, '', '/setup?token=used')
  answers(TOKEN_OK, [403, { message: NOT_VALID, field: 'token' }])
  renderWithClient(<SetupPage />)
  await screen.findByLabelText('Owner password')
  submit('Owner password', 'a'.repeat(12), 'Save password')
  expect((await screen.findByRole('alert')).textContent).toBe(NOT_VALID)
  expect(screen.queryByLabelText('Owner password')).toBeNull()
})

test('a setup error from the server is linked to the field and keeps the focus there', async () => {
  history.replaceState(null, '', '/setup?token=abc')
  const message = 'Use a password of 12 to 1024 characters.'
  answers(TOKEN_OK, [422, { message, field: 'password' }])
  renderWithClient(<SetupPage />)
  await screen.findByLabelText('Owner password')
  submit('Owner password', 'a'.repeat(1025), 'Save password')
  expect((await screen.findByRole('alert')).textContent).toBe(message)
  expectLinked('Owner password')
  expect(document.activeElement).toBe(screen.getByLabelText('Owner password'))
})

test.each([
  [401, 'Wrong password.', 'password'],
  [429, 'Too many failed attempts. Try again in 7 minutes.', ''],
  [421, 'pyscrap does not accept this host name. Add the name to PYSCRAP_ALLOWED_HOSTS.', ''],
])('login shows the %i message', async (status, message, field) => {
  history.replaceState(null, '', '/login')
  answers([status, { message, field }])
  renderWithClient(<LoginPage />)
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Log in to pyscrap' }))
  submit('Password', 'x', 'Log in')
  expect((await screen.findByRole('alert')).textContent).toBe(message)
  expect(location.pathname).toBe('/login')
  expect(document.activeElement).toBe(screen.getByLabelText('Password'))
})

test('a wrong password is linked to the password field', async () => {
  history.replaceState(null, '', '/login')
  answers([401, { message: 'Wrong password.', field: 'password' }])
  renderWithClient(<LoginPage />)
  submit('Password', 'x', 'Log in')
  await screen.findByRole('alert')
  expectLinked('Password')
})

test('login tells how to reset a forgotten password', () => {
  history.replaceState(null, '', '/login')
  renderWithClient(<LoginPage />)
  expect(screen.getByText(/^Forgot the password\?/).textContent).toBe(
    'Forgot the password? Run pyscrap owner:reset on the server.',
  )
  expect(screen.queryByText('Your session ended. Log in again.')).toBeNull()
})

test('login says that the session ended', () => {
  history.replaceState(null, '', '/login?next=%2Fkeys&reason=expired')
  renderWithClient(<LoginPage />)
  expect(screen.getByText('Your session ended. Log in again.')).toBeTruthy()
})

test.each([
  ['//evil.example', '/keys'],
  ['%2Flog', '/log'],
  ['%2Flogin', '/keys'],
  ['%2Flogin%3Fnext%3D%252Flog', '/keys'],
])('login with next=%s goes to %s', async (next, path) => {
  history.replaceState(null, '', `/login?next=${next}`)
  answers([204])
  const { client } = renderWithClient(<LoginPage />)
  submit('Password', 'a'.repeat(12), 'Log in')
  await waitFor(() => expect(location.pathname).toBe(path))
  // The shell then shows at once, and no old 401 of the session probe shows.
  expect(client.getQueryData(['session'])).toBe(true)
})

test('a double submit sends one login and one setup', async () => {
  history.replaceState(null, '', '/login')
  const login = answers([401, { message: 'Wrong password.', field: 'password' }], [401])
  const page = renderWithClient(<LoginPage />)
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'x' } })
  const form = screen.getByRole('button', { name: 'Log in' }).closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  await screen.findByRole('alert')
  expect(login).toHaveBeenCalledTimes(1)
  page.unmount()
  history.replaceState(null, '', '/setup?token=abc')
  const setup = answers(TOKEN_OK, [204], [204])
  renderWithClient(<SetupPage />)
  fireEvent.change(await screen.findByLabelText('Owner password'), { target: { value: 'a'.repeat(12) } })
  fireEvent.submit(screen.getByRole('button', { name: 'Save password' }).closest('form')!)
  fireEvent.submit(screen.getByRole('button', { name: 'Save password' }).closest('form')!)
  await waitFor(() => expect(location.pathname).toBe('/keys'))
  expect(setup).toHaveBeenCalledTimes(2)
})

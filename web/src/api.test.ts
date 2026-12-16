import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, login, queryClient, request, setupStatus } from './api'
import { answers } from './testing'
import { safeNext } from './useRoute'

beforeEach(() => history.replaceState(null, '', '/keys?page=2'))

test('a private 401 goes to the login page with the path as next', async () => {
  const fetch = answers(...Array(2).fill([401, { message: 'Log in first.', field: '' }]))
  const length = history.length
  queryClient.setQueryData(['keys'], ['cached key'])
  await expect(request('/keys')).rejects.toEqual(new ApiError(401, 'Log in first.'))
  expect(queryClient.getQueryData(['keys'])).toBeUndefined()
  expect(location.pathname + location.search).toBe('/login?next=%2Fkeys%3Fpage%3D2')
  expect(history.length).toBe(length)
  // A second 401 on the login page keeps its next path.
  await expect(request('/keys')).rejects.toMatchObject({ status: 401 })
  expect(location.pathname + location.search).toBe('/login?next=%2Fkeys%3Fpage%3D2')
  const init = expect.objectContaining({ credentials: 'same-origin' })
  expect(fetch).toHaveBeenCalledWith('/admin/api/keys', init)
})

test('a 401 in a known session says that the session ended', async () => {
  answers([401, { message: 'Log in first.', field: '' }])
  queryClient.setQueryData(['session'], true)
  await expect(request('/keys')).rejects.toMatchObject({ status: 401 })
  expect(location.pathname + location.search).toBe('/login?next=%2Fkeys%3Fpage%3D2&reason=expired')
})

test('a login 401 shows its message and does not redirect', async () => {
  answers([401, { message: 'Wrong password.', field: 'password' }])
  const error = { status: 401, message: 'Wrong password.', field: 'password' }
  await expect(login('x')).rejects.toMatchObject(error)
  expect(location.pathname).toBe('/keys')
})

test('a network failure is an ApiError with status 0', async () => {
  answers(null)
  await expect(request('/keys')).rejects.toEqual(new ApiError(0, 'Cannot reach the server.'))
})

test('a 200 that is not JSON is an ApiError', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('<html>', { status: 200 })))
  await expect(request('/keys')).rejects.toEqual(new ApiError(200, 'The server answer is not valid JSON.'))
})

test.each([null, 'Bad Gateway', { message: 5, field: [] }])('a 502 with the body %j is an ApiError', async (body) => {
  answers([502, body])
  await expect(request('/keys')).rejects.toEqual(new ApiError(502, 'The server answered 502.'))
})

test.each([
  ['/log?x=1', '/log?x=1'],
  ['//evil.example', '/keys'],
  ['/\t/evil.example', '/keys'],
  ['/\\evil.example', '/keys'],
  ['https://evil.example/', '/keys'],
  ['/.//evil.example', '/keys'],
  ['//[', '/keys'],
])('safeNext(%j) is %j', (next, path) => {
  expect(safeNext(next)).toBe(path)
})

// In jsdom, URL inherits parse. An own undefined property hides it, and the delete shows it again.
afterEach(() => Reflect.deleteProperty(URL, 'parse'))

test('safeNext works in a browser without URL.parse', () => {
  Object.defineProperty(URL, 'parse', { value: undefined, configurable: true })
  expect(safeNext('/log?x=1')).toBe('/log?x=1')
  expect(safeNext('//[')).toBe('/keys')
})

test('the setup status sends the token of the link', async () => {
  const fetch = answers([200, { needs_setup: true, token_ok: true }], [200, { needs_setup: true }])
  await setupStatus('a b')
  await setupStatus()
  expect(fetch.mock.calls.map((call) => call[0])).toEqual([
    '/admin/api/setup/status?token=a%20b',
    '/admin/api/setup/status',
  ])
})

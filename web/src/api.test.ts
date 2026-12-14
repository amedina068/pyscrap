import { beforeEach, expect, test } from 'vitest'
import { ApiError, login, request } from './api'
import { answers } from './testing'
import { safeNext } from './useRoute'

beforeEach(() => history.replaceState(null, '', '/keys?page=2'))

test('a private 401 goes to the login page with the path as next', async () => {
  const fetch = answers([401, { message: 'Log in first.', field: '' }])
  await expect(request('/keys')).rejects.toEqual(new ApiError(401, 'Log in first.'))
  expect(location.pathname + location.search).toBe('/login?next=%2Fkeys%3Fpage%3D2')
  expect(fetch).toHaveBeenCalledWith('/admin/api/keys', expect.objectContaining({ credentials: 'same-origin' }))
})

test('a login 401 shows its message and does not redirect', async () => {
  answers([401, { message: 'Wrong password.', field: 'password' }])
  await expect(login('x')).rejects.toMatchObject({ status: 401, message: 'Wrong password.', field: 'password' })
  expect(location.pathname).toBe('/keys')
})

test('a network failure is an ApiError with status 0', async () => {
  answers(null)
  await expect(request('/keys')).rejects.toEqual(new ApiError(0, 'Cannot reach the server.'))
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

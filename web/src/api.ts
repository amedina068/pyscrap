import { QueryClient } from '@tanstack/react-query'
import { navigate } from './useRoute'

// The one query client. No automatic retry: a 401 must not repeat, and the boot page
// has a Retry button.
export const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

/** The one error shape of the admin API. Status 0 means that the server did not answer. */
export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly field = '') {
    super(message)
  }
}

type Options = { method?: string; body?: unknown; redirect?: boolean }

/** Call the admin API. With redirect, a 401 goes to the login page. */
export async function request<T = void>(
  path: string,
  { method = 'GET', body, redirect = true }: Options = {},
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/admin/api${path}`, {
      method,
      credentials: 'same-origin',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the server.')
  }
  if (response.status === 401 && redirect && location.pathname !== '/login') {
    queryClient.clear() // No data of the ended session stays readable, for example after Back.
    navigate(`/login?next=${encodeURIComponent(location.pathname + location.search)}`, true)
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    const message = error.message ?? `The server answered ${response.status}.`
    throw new ApiError(response.status, message, error.field ?? '')
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

// The setup and login calls show their own 401 and 403, so they do not redirect.
export const setupStatus = () =>
  request<{ needs_setup: boolean }>('/setup/status', { redirect: false })
export const setup = (token: string, password: string) =>
  request('/setup', { method: 'POST', body: { token, password }, redirect: false })
export const login = (password: string) =>
  request('/login', { method: 'POST', body: { password }, redirect: false })
export const logout = () => request('/logout', { method: 'POST' })
// A query result must not be undefined, so the probe answers true.
export const checkSession = () => request('/session').then(() => true)

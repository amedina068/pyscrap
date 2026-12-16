import { QueryClient } from '@tanstack/react-query'
import { navigate } from './useRoute'

// The one query client. No automatic retry: a 401 must not repeat, and the boot page
// has a Retry button.
export const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

/** The one error shape of the admin API. Status 0 means that the server did not answer. */
export class ApiError extends Error {
  readonly status: number
  readonly field: string
  constructor(status: number, message: string, field = '') {
    super(message)
    this.status = status
    this.field = field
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
      ...(body !== undefined && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the server.')
  }
  if (response.status === 401 && redirect && location.pathname !== '/login') {
    // A 401 after a good session probe means that the session ended, so the login page says so.
    const reason = queryClient.getQueryData(['session']) === true ? '&reason=expired' : ''
    queryClient.clear() // No data of the ended session stays readable, for example after Back.
    const next = encodeURIComponent(location.pathname + location.search)
    navigate(`/login?next=${next}${reason}`, true)
  }
  if (!response.ok) {
    const error: unknown = await response.json().catch(() => null)
    const message = text(error, 'message') ?? `The server answered ${response.status}.`
    throw new ApiError(response.status, message, text(error, 'field') ?? '')
  }
  if (response.status === 204) return undefined as T
  let data: unknown
  try {
    data = await response.json()
  } catch {
    throw new ApiError(response.status, 'The server answer is not valid JSON.')
  }
  return data as T
}

/** A string field of an error body, which can be any JSON or no JSON. */
function text(body: unknown, name: 'message' | 'field'): string | undefined {
  const value: unknown = typeof body === 'object' && body !== null ? Reflect.get(body, name) : undefined
  return typeof value === 'string' ? value : undefined
}

// The setup and login calls show their own 401 and 403, so they do not redirect.
// With a token, the answer also says if the setup form can use it, and why not.
export type SetupStatus = { needs_setup: boolean; token_ok?: boolean; message?: string }
export const setupStatus = (token?: string) =>
  request<SetupStatus>(
    token === undefined ? '/setup/status' : `/setup/status?token=${encodeURIComponent(token)}`,
    { redirect: false },
  )
export const setup = (token: string, password: string) =>
  request('/setup', { method: 'POST', body: { token, password }, redirect: false })
export const login = (password: string) =>
  request('/login', { method: 'POST', body: { password }, redirect: false })
export const logout = () => request('/logout', { method: 'POST' })
// A query result must not be undefined, so the probe answers true.
export const checkSession = () => request('/session').then(() => true)

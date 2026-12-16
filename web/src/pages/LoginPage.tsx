import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { login, type ApiError } from '../api'
import { useOnce } from '../useOnce'
import { focusHeading, navigate, safeNext } from '../useRoute'

/** The page after the login. A next path of the login page itself goes to /keys. */
export function loginNext(): string {
  const next = safeNext(new URLSearchParams(location.search).get('next'))
  return new URL(next, location.origin).pathname === '/login' ? '/keys' : next
}

export function LoginPage() {
  const [password, setPassword] = useState('')
  const [expired] = useState(() => new URLSearchParams(location.search).get('reason') === 'expired')
  const field = useRef<HTMLInputElement>(null)
  const client = useQueryClient()
  const once = useOnce() // Each wrong password counts toward the lockout.
  useEffect(focusHeading, [])
  const enter = useMutation<void, ApiError>({
    mutationFn: () => login(password),
    onSuccess: () => {
      // The session is known now, so an old 401 of the probe does not show.
      client.setQueryData(['session'], true)
      navigate(loginNext(), true)
    },
    // The button is disabled during the request, so the focus goes back to the field.
    onError: () => field.current?.focus(),
  })
  return (
    <main>
      <h1>Log in to pyscrap</h1>
      {expired && <p role="status">Your session ended. Log in again.</p>}
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault()
          once(() => enter.mutateAsync())
        }}
      >
        <label htmlFor="password">Password</label>
        <input id="password" ref={field} type="password" autoComplete="current-password"
          value={password} onChange={(event) => setPassword(event.target.value)}
          aria-invalid={enter.error?.field === 'password' || undefined}
          aria-describedby={enter.error ? 'login-error' : undefined} />
        {enter.error && <p id="login-error" role="alert">{enter.error.message}</p>}
        <button type="submit" disabled={enter.isPending}>Log in</button>
      </form>
      <p>Forgot the password? Run <code>pyscrap owner:reset</code> on the server.</p>
    </main>
  )
}

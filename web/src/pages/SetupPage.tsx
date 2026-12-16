import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type SubmitEvent } from 'react'
import { setup, setupStatus, type ApiError } from '../api'
import { useOnce } from '../useOnce'
import { focusHeading, navigate } from '../useRoute'

// The tab keeps the token, so that a reload keeps the form. Storage can be blocked.
const TOKEN_KEY = 'pyscrap-setup-token'
function storage(action: (store: Storage) => string | null | void): string | null {
  try {
    return action(sessionStorage) ?? null
  } catch {
    return null
  }
}

function readToken(): string {
  const token = new URLSearchParams(location.search).get('token')
  if (token) storage((store) => store.setItem(TOKEN_KEY, token))
  return token || storage((store) => store.getItem(TOKEN_KEY)) || ''
}

function passwordProblem(password: string): string {
  if (password.length < 12) return 'The password is too short. Use 12 characters or more.'
  return password.trim() ? '' : 'Use a password that has characters other than spaces.'
}

export function SetupPage() {
  // Read the token one time. Then remove it from the address bar and the history.
  const [token] = useState(readToken)
  useEffect(() => history.replaceState(null, '', '/setup'), [])
  useEffect(focusHeading, [])
  const [password, setPassword] = useState('')
  const [shown, setShown] = useState(false)
  const [problem, setProblem] = useState('')
  const field = useRef<HTMLInputElement>(null)
  const client = useQueryClient()
  const once = useOnce()
  const check = useQuery({ queryKey: ['setup-token', token], queryFn: () => setupStatus(token) })
  const save = useMutation<void, ApiError>({
    mutationFn: () => setup(token, password),
    onSuccess: async () => {
      storage((store) => store.removeItem(TOKEN_KEY))
      await client.invalidateQueries({ queryKey: ['setup-status'] })
      navigate('/keys', true)
    },
    // The button is disabled during the request, so the focus goes back to the field.
    onError: () => field.current?.focus(),
  })
  function submit(event: SubmitEvent) {
    event.preventDefault()
    const text = passwordProblem(password)
    setProblem(text)
    if (!text) once(() => save.mutateAsync())
  }
  const linkError =
    check.data?.token_ok === false ? check.data.message
    : save.error?.field === 'token' ? save.error.message
    : check.error?.message
  const error = problem || save.error?.message
  const invalid = Boolean(problem) || save.error?.field === 'password'
  return (
    <main>
      <h1>Set up pyscrap</h1>
      {linkError ? (
        <p role="alert">{linkError}</p>
      ) : !check.data ? (
        <p>Loading…</p>
      ) : (
        <form className="stack" onSubmit={submit} noValidate>
          <label htmlFor="password">Owner password</label>
          <input id="password" ref={field} type={shown ? 'text' : 'password'}
            autoComplete="new-password" value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={invalid || undefined}
            aria-describedby={error ? 'password-rule password-error' : 'password-rule'} />
          <p id="password-rule">Use 12 to 1024 characters.</p>
          <label>
            <input
              type="checkbox"
              checked={shown}
              onChange={(event) => setShown(event.target.checked)}
            />
            Show password
          </label>
          {error && <p id="password-error" role="alert">{error}</p>}
          <button type="submit" disabled={save.isPending}>Save password</button>
        </form>
      )}
    </main>
  )
}

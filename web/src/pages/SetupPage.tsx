import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type FormEvent } from 'react'
import { setup, type ApiError } from '../api'
import { focusHeading, navigate } from '../useRoute'

const INVALID_LINK =
  'This setup link is not valid or was already used. ' +
  'Restart the container or run pyscrap setup-url.'

export function SetupPage() {
  // Read the token one time. Then remove it from the address bar and the history.
  const [token] = useState(() => new URLSearchParams(location.search).get('token') ?? '')
  useEffect(() => history.replaceState(null, '', '/setup'), [])
  useEffect(focusHeading, [])
  const [password, setPassword] = useState('')
  const [shown, setShown] = useState(false)
  const [tooShort, setTooShort] = useState(false)
  const client = useQueryClient()
  const save = useMutation<void, ApiError>({
    mutationFn: () => setup(token, password),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['setup-status'] })
      navigate('/keys', true)
    },
  })
  function submit(event: FormEvent) {
    event.preventDefault()
    setTooShort(password.length < 12)
    if (password.length >= 12) save.mutate()
  }
  const short = 'The password is too short. Use 12 characters or more.'
  const error = tooShort ? short : save.error?.message
  return (
    <main>
      <h1>Set up pyscrap</h1>
      {!token || save.error?.field === 'token' ? (
        <p role="alert">{INVALID_LINK}</p>
      ) : (
        <form onSubmit={submit} noValidate>
          <label htmlFor="password">Owner password</label>
          <input id="password" type={shown ? 'text' : 'password'} autoComplete="new-password"
            aria-describedby="password-rule" value={password}
            onChange={(event) => setPassword(event.target.value)} />
          <p id="password-rule">Use 12 to 1024 characters.</p>
          <label>
            <input
              type="checkbox"
              checked={shown}
              onChange={(event) => setShown(event.target.checked)}
            />
            Show password
          </label>
          {error && <p role="alert">{error}</p>}
          <button type="submit" disabled={save.isPending}>Save password</button>
        </form>
      )}
    </main>
  )
}

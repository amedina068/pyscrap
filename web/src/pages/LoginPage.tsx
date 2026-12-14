import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { login, type ApiError } from '../api'
import { focusHeading, navigate, safeNext } from '../useRoute'

export function LoginPage() {
  const [password, setPassword] = useState('')
  const client = useQueryClient()
  useEffect(focusHeading, [])
  const enter = useMutation<void, ApiError>({
    mutationFn: () => login(password),
    onSuccess: () => {
      // The session is known now, so an old 401 of the probe does not show.
      client.setQueryData(['session'], true)
      navigate(safeNext(new URLSearchParams(location.search).get('next')), true)
    },
  })
  return (
    <main>
      <h1>Log in to pyscrap</h1>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          enter.mutate()
        }}
      >
        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" value={password}
          onChange={(event) => setPassword(event.target.value)} />
        {enter.error && <p role="alert">{enter.error.message}</p>}
        <button type="submit" disabled={enter.isPending}>Log in</button>
      </form>
    </main>
  )
}

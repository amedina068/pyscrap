import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { login, type ApiError } from '../api'
import { navigate, safeNext } from '../useRoute'

export function LoginPage() {
  const [password, setPassword] = useState('')
  const enter = useMutation<void, ApiError>({
    mutationFn: () => login(password),
    onSuccess: () => navigate(safeNext(new URLSearchParams(location.search).get('next')), true),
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

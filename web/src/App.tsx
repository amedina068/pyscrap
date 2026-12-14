import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, type MouseEvent } from 'react'
import { logout, setupStatus } from './api'
import { KeysPage } from './pages/KeysPage'
import { LoginPage } from './pages/LoginPage'
import { LogPage } from './pages/LogPage'
import { PlaygroundPage } from './pages/PlaygroundPage'
import { ProxiesPage } from './pages/ProxiesPage'
import { SetupPage } from './pages/SetupPage'
import { navigate, useRoute } from './useRoute'

// The route table of the shell. Each page has its own file.
const pages = [
  { path: '/keys', label: 'Keys', Page: KeysPage },
  { path: '/playground', label: 'Playground', Page: PlaygroundPage },
  { path: '/proxies', label: 'Proxies', Page: ProxiesPage },
  { path: '/log', label: 'Log', Page: LogPage },
]

export function App() {
  const path = useRoute()
  // No background refetch: a failed refetch must not swap the shell for the Retry page.
  const status = useQuery({ queryKey: ['setup-status'], queryFn: setupStatus, staleTime: Infinity })
  const needsSetup = status.data?.needs_setup
  const target = needsSetup ? '/setup' : ['/', '/setup'].includes(path) ? '/keys' : path
  useEffect(() => {
    if (needsSetup !== undefined && target !== path) navigate(target, true)
  }, [needsSetup, target, path])

  if (status.isPending) return <p>Loading…</p>
  if (status.isError) {
    return (
      <p role="alert">
        {status.error.message}{' '}
        <button type="button" onClick={() => status.refetch()}>Retry</button>
      </p>
    )
  }
  if (needsSetup) return <SetupPage />
  if (path === '/login') return <LoginPage />
  return <Shell path={path} />
}

function Shell({ path }: { path: string }) {
  const [error, setError] = useState('')
  const page = pages.find((page) => page.path === path)
  const logOut = () => logout().then(() => navigate('/login'), (e: Error) => setError(e.message))
  return (
    <>
      <header>
        <nav aria-label="Main">
          {pages.map(({ path: href, label }) => (
            <a key={href} href={href} aria-current={href === path ? 'page' : undefined} onClick={follow}>
              {label}
            </a>
          ))}
          <button type="button" onClick={logOut}>Log out</button>
        </nav>
        {error && <p role="alert">{error}</p>}
      </header>
      <main>{page ? <page.Page /> : <h1>Page not found</h1>}</main>
    </>
  )
}

function follow(event: MouseEvent<HTMLAnchorElement>) {
  // A middle click or Ctrl+click opens a new tab as usual.
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return
  event.preventDefault()
  navigate(event.currentTarget.pathname)
}

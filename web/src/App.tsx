import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type MouseEvent } from 'react'
import { checkSession, logout, setupStatus } from './api'
import { KeysPage } from './pages/KeysPage'
import { LoginPage, loginNext } from './pages/LoginPage'
import { LogPage } from './pages/LogPage'
import { PlaygroundPage } from './pages/PlaygroundPage'
import { ProxiesPage } from './pages/ProxiesPage'
import { SetupPage } from './pages/SetupPage'
import { focusHeading, navigate, useRoute } from './useRoute'

// The route table of the shell. Each page has its own file.
const pages = [
  { path: '/keys', label: 'Keys', Page: KeysPage },
  { path: '/playground', label: 'Playground', Page: PlaygroundPage },
  { path: '/proxies', label: 'Proxies', Page: ProxiesPage },
  { path: '/log', label: 'Log', Page: LogPage },
]

export function App() {
  const path = useRoute()
  // The owner does not go away while the app runs, so setup-status needs no refetch.
  const status = useQuery({
    queryKey: ['setup-status'],
    queryFn: () => setupStatus(),
    staleTime: Infinity,
  })
  const needsSetup = status.data?.needs_setup
  // After setup, the probe sends a visitor without a session to the login page. On the login
  // page, a good session goes on to the next page.
  const session = useQuery({ queryKey: ['session'], queryFn: checkSession, enabled: needsSetup === false })
  const target = needsSetup ? '/setup'
    : ['/', '/setup'].includes(path) ? '/keys'
    : path === '/login' && session.data ? loginNext()
    : path
  useEffect(() => {
    if (needsSetup !== undefined && target !== path) navigate(target, true)
  }, [needsSetup, target, path])
  const page = pages.find((page) => page.path === path)
  const title = needsSetup ? 'Set up' : path === '/login' ? 'Log in' : (page?.label ?? 'Not found')
  useEffect(() => {
    document.title = `${title} · pyscrap`
  }, [title])

  // A failed refetch keeps the old data. Then the page stays, and no Retry page replaces it.
  if (status.data === undefined) return <Boot error={status.error} retry={status.refetch} />
  if (needsSetup) return <SetupPage />
  if (path === '/login') return session.isPending ? <Boot error={null} retry={session.refetch} /> : <LoginPage />
  if (session.data === undefined) return <Boot error={session.error} retry={session.refetch} />
  return <Shell path={path} />
}

function Boot({ error, retry }: { error: Error | null; retry: () => void }) {
  if (!error) return <p>Loading…</p>
  return (
    <p role="alert">
      {error.message} <button type="button" onClick={() => retry()}>Retry</button>
    </p>
  )
}

function Shell({ path }: { path: string }) {
  const client = useQueryClient()
  const [error, setError] = useState('')
  const page = pages.find((page) => page.path === path)
  useEffect(focusHeading, [path])
  // Clear the cache, so that no data of the session stays readable after logout.
  const logOut = () =>
    logout().then(() => {
      client.clear()
      navigate('/login')
    }, (e: Error) => setError(e.message))
  return (
    <>
      <header>
        <nav aria-label="Main">
          {pages.map(({ path: href, label }) => (
            <a
              key={href}
              href={href}
              aria-current={href === path ? 'page' : undefined}
              onClick={follow}
            >
              {label}
            </a>
          ))}
          <button type="button" onClick={logOut}>Log out on all devices</button>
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

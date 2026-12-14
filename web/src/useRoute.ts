import { useSyncExternalStore } from 'react'

const NAVIGATE = 'pyscrap:navigate'

export function navigate(to: string, replace = false) {
  history[replace ? 'replaceState' : 'pushState'](null, '', to)
  window.dispatchEvent(new Event(NAVIGATE))
}

function subscribe(onChange: () => void) {
  window.addEventListener('popstate', onChange)
  window.addEventListener(NAVIGATE, onChange)
  return () => {
    window.removeEventListener('popstate', onChange)
    window.removeEventListener(NAVIGATE, onChange)
  }
}

/** The current path. It changes on navigate() and on the back and forward buttons. */
export function useRoute(): string {
  return useSyncExternalStore(subscribe, () => location.pathname)
}

/** Return next when it is a path on this origin. Else return /keys. */
export function safeNext(next: string | null): string {
  if (next?.startsWith('/')) {
    // The URL parser removes tabs and reads a backslash as a slash, as the browser does.
    const url = new URL(next, location.origin)
    if (url.origin === location.origin) return url.pathname + url.search + url.hash
  }
  return '/keys'
}

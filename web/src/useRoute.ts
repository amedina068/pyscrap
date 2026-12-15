import { useSyncExternalStore } from 'react'

const NAVIGATE = 'pyscrap:navigate'
const EVENTS = ['popstate', NAVIGATE]

export function navigate(to: string, replace = false) {
  history[replace ? 'replaceState' : 'pushState'](null, '', to)
  window.dispatchEvent(new Event(NAVIGATE))
}

function subscribe(onChange: () => void) {
  EVENTS.forEach((name) => window.addEventListener(name, onChange))
  return () => EVENTS.forEach((name) => window.removeEventListener(name, onChange))
}

/** The current path. It changes on navigate() and on the back and forward buttons. */
export function useRoute(): string {
  return useSyncExternalStore(subscribe, () => location.pathname)
}

/** Return next when it is a path on this origin. Else return /keys. */
export function safeNext(next: string | null): string {
  // The parser removes tabs, reads \ as /, and resolves dot segments, as the browser does.
  // URL.parse is not used, because Safari 17 and Chrome 125 do not have it.
  let url: URL
  try {
    url = new URL(next ?? '', location.origin)
  } catch {
    return '/keys'
  }
  const path = url.pathname + url.search + url.hash
  const same = next?.startsWith('/') && url.origin === location.origin
  return same && !path.startsWith('//') ? path : '/keys'
}

/** Move the focus to the page heading, so that a screen reader reads the new page. */
export function focusHeading() {
  const heading = document.querySelector<HTMLElement>('main h1')
  heading?.setAttribute('tabindex', '-1')
  heading?.focus()
}

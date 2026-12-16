import { useRef } from 'react'

/**
 * Run one action at a time: a second click before the answer does nothing. The button gets
 * aria-disabled and not disabled, because a disabled button loses the focus.
 */
export function useOnce() {
  const busy = useRef(false)
  return (run: () => Promise<unknown>) => {
    if (busy.current) return
    busy.current = true
    // The executor turns a throw before the first await into a rejection, so the lock opens.
    new Promise((resolve) => { resolve(run()) })
      .catch(() => { /* onError shows the error. */ })
      .finally(() => { busy.current = false })
  }
}

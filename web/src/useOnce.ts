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
    run().catch(() => {}).finally(() => { busy.current = false }) // onError shows the error.
  }
}

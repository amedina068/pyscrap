import { useEffect, useEffectEvent, useId, useRef, type ReactNode } from 'react'

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

type Props = { title: string; onClose: () => void; children: ReactNode }

/** A modal dialog. Tab stays inside, Esc closes it, and the focus goes back to the trigger. */
export function Dialog({ title, onClose, children }: Props) {
  const id = useId()
  const box = useRef<HTMLDivElement>(null)
  const keyDown = useEffectEvent((event: KeyboardEvent) => {
    if (event.key === 'Escape') return onClose()
    if (event.key !== 'Tab' || !box.current) return
    const items = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)]
    const [first, last] = [items[0], items[items.length - 1]]
    if (document.activeElement === (event.shiftKey ? first : last)) {
      event.preventDefault()
      ;(event.shiftKey ? last : first)?.focus()
    }
  })
  useEffect(() => {
    const node = box.current
    const trigger = document.activeElement as HTMLElement | null
    node?.querySelector<HTMLElement>(FOCUSABLE)?.focus()
    // A native listener, because jsx-a11y does not allow a key handler prop on a dialog.
    node?.addEventListener('keydown', keyDown)
    return () => {
      node?.removeEventListener('keydown', keyDown)
      trigger?.focus()
    }
  }, [])

  return (
    <div className="backdrop">
      <div ref={box} role="dialog" aria-modal="true" aria-labelledby={id}>
        <h2 id={id}>{title}</h2>
        {children}
      </div>
    </div>
  )
}

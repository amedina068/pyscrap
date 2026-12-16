import { useEffect, useEffectEvent, useId, useRef, type ReactNode, type RefObject } from 'react'
import { focusHeading } from '../useRoute'

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/** Close a dialog. A message goes to the status line. */
export type Close = (message?: string) => void

type Props = {
  title: string
  onClose: () => void
  children?: ReactNode
  /** The element to focus first. The default is the first focusable element, else the box. */
  initialFocus?: RefObject<HTMLElement | null>
}

/**
 * A modal dialog. showModal() makes the page behind it inert, and Esc closes only the top
 * dialog. Tab stays inside, and on close the focus goes back to the trigger.
 */
export function Dialog({ title, onClose, children, initialFocus }: Props) {
  const id = useId()
  const box = useRef<HTMLDialogElement>(null)
  const cancel = useEffectEvent((event: Event) => {
    event.preventDefault() // The parent closes the dialog when it removes it.
    onClose()
  })
  const keyDown = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== 'Tab' || !box.current) return
    event.stopPropagation() // A parent dialog must not move the focus again.
    const items = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)]
    const [first, last] = [items[0], items[items.length - 1]]
    if (!first || document.activeElement === (event.shiftKey ? first : last)) {
      event.preventDefault()
      ;(event.shiftKey ? last : first)?.focus()
    }
  })
  useEffect(() => {
    const node = box.current
    if (!node) return
    const trigger = document.activeElement as HTMLElement | null
    node.showModal()
    ;(initialFocus?.current ?? node.querySelector<HTMLElement>(FOCUSABLE) ?? node).focus()
    node.addEventListener('cancel', cancel)
    node.addEventListener('keydown', keyDown)
    return () => {
      node.removeEventListener('cancel', cancel)
      node.removeEventListener('keydown', keyDown)
      node.close()
      // A removed trigger, for example the row of a revoked key, cannot take the focus back.
      if (trigger?.isConnected && trigger !== document.body) trigger.focus()
      else focusHeading()
    }
  }, [initialFocus])

  return (
    <dialog ref={box} aria-labelledby={id} tabIndex={-1}>
      <h2 id={id}>{title}</h2>
      {children}
    </dialog>
  )
}

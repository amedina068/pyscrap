import { fireEvent, render, screen, within } from '@testing-library/react'
import { useRef, useState, type ReactNode } from 'react'
import { expect, test } from 'vitest'
import { Dialog } from './Dialog'

type DemoProps = { name: string; keep?: boolean; children?: ReactNode }

/** A button that opens a dialog. With keep false, closing the dialog removes the button. */
function Demo({ name, keep = true, children }: DemoProps) {
  const [open, setOpen] = useState(false)
  const [gone, setGone] = useState(false)
  const cancel = useRef<HTMLButtonElement>(null)
  return (
    <>
      {!gone && <button type="button" onClick={() => setOpen(true)}>{name}</button>}
      {open && (
        <Dialog
          title={name}
          onClose={() => {
            setOpen(false)
            setGone(!keep)
          }}
          {...(children ? { initialFocus: cancel } : {})}
        >
          {children}
          {children && <button type="button" ref={cancel}>Cancel</button>}
        </Dialog>
      )}
    </>
  )
}

function open(name: string) {
  const trigger = screen.getByRole('button', { name })
  trigger.focus()
  fireEvent.click(trigger)
  return { trigger, dialog: screen.getByRole('dialog', { name }) }
}

test('the dialog traps Tab, closes on Esc, and returns the focus to the trigger', () => {
  render(<Demo name="Revoke key"><button type="button">Revoke</button></Demo>)
  const { trigger, dialog } = open('Revoke key')
  expect(dialog.hasAttribute('open')).toBe(true)
  const [first, last] = within(dialog).getAllByRole('button') as [HTMLElement, HTMLElement]
  expect(document.activeElement).toBe(last)
  fireEvent.keyDown(last, { key: 'Tab' })
  expect(document.activeElement).toBe(first)
  fireEvent.keyDown(first, { key: 'Tab', shiftKey: true })
  expect(document.activeElement).toBe(last)
  fireEvent(dialog, new Event('cancel', { cancelable: true }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(document.activeElement).toBe(trigger)
})

test('Esc closes only the top dialog', () => {
  render(<Demo name="Outer"><Demo name="Inner" /></Demo>)
  open('Outer')
  const { trigger, dialog } = open('Inner')
  fireEvent(dialog, new Event('cancel', { cancelable: true }))
  expect(screen.queryByRole('dialog', { name: 'Inner' })).toBeNull()
  expect(screen.getByRole('dialog', { name: 'Outer' })).toBeTruthy()
  expect(document.activeElement).toBe(trigger)
})

test('with nothing to focus, the box gets focus, then the heading if the trigger is gone', () => {
  render(<main><h1>Keys</h1><Demo name="Delete" keep={false} /></main>)
  const { dialog } = open('Delete')
  expect(document.activeElement).toBe(dialog)
  fireEvent(dialog, new Event('cancel', { cancelable: true }))
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Keys' }))
})

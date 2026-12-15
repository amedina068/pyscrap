import { render } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Time } from './Time'

test('the hidden UTC text is positioned inside its time element, so it cannot widen the page', () => {
  const { container } = render(<Time iso="2026-12-04T10:00:00Z" />)
  const time = container.querySelector('time')!
  const hidden = time.querySelector('span')!
  expect(hidden.textContent).toBe(' (2026-12-04 10:00:00 UTC)')
  expect(getComputedStyle(hidden).position).toBe('absolute')
  // An absolute box uses the nearest positioned ancestor. With none, it can get out of a scroll box.
  expect(getComputedStyle(time).position).toBe('relative')
})

import type { ReactNode } from 'react'

/**
 * A table box that scrolls on a narrow screen. A row can have no control, so the box takes the
 * focus. Then a keyboard user can scroll it.
 */
export function TableScroll({ label, children }: { label: string; children: ReactNode }) {
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- axe rule scrollable-region-focusable
    <div className="table-scroll" role="region" aria-label={label} tabIndex={0}>{children}</div>
  )
}

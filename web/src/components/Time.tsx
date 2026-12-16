import type { CSSProperties } from 'react'

// Screen readers read this text, but it takes no space on the screen.
const HIDDEN: CSSProperties = { position: 'absolute', width: 1, height: 1, margin: -1, padding: 0,
  overflow: 'hidden', clipPath: 'inset(50%)', whiteSpace: 'nowrap', border: 0 }

/**
 * A UTC timestamp of the API in local time. The tooltip shows the UTC time. Keyboard, touch and
 * screen reader users cannot open a tooltip, so the UTC time is also in hidden text.
 */
export function Time({ iso }: { iso: string }) {
  const utc = iso.replace('T', ' ').replace('Z', ' UTC')
  return (
    // The hidden text is positioned in this element. Else it can get out of a scroll box and widen the page.
    <time dateTime={iso} title={utc} style={{ position: 'relative' }}>
      {new Date(iso).toLocaleString()}<span style={HIDDEN}> ({utc})</span>
    </time>
  )
}

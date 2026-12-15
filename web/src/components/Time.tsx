/** A UTC timestamp of the API in local time, with the UTC time in the tooltip. */
export function Time({ iso }: { iso: string }) {
  const utc = iso.replace('T', ' ').replace('Z', ' UTC')
  return <time dateTime={iso} title={utc}>{new Date(iso).toLocaleString()}</time>
}

import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { request } from '../api'
import { Time } from '../components/Time'

type Row = { id: number; created_at: string; key_label: string; host: string; status: number
  kind: string; duration_ms: number; error: string | null }
type Page = { rows: Row[]; next_before: number | null }

const PHRASES: Record<number, string> = { 301: 'Moved Permanently', 302: 'Found',
  304: 'Not Modified', 400: 'Bad Request', 401: 'Unauthorized', 403: 'Forbidden', 404: 'Not Found',
  407: 'Proxy Authentication Required', 408: 'Request Timeout', 410: 'Gone',
  429: 'Too Many Requests', 500: 'Internal Server Error', 502: 'Bad Gateway',
  503: 'Service Unavailable', 504: 'Gateway Timeout' }
const OK = 'light-dark(#116329, #3fb950)'
const BAD = 'light-dark(#b42318, #ff7b72)'
const NONE = { label: '', host: '', errors: false }

/** The status label of PLAN 12.3. */
function statusLabel({ status, kind }: Row) {
  if (kind === 'timeout') return 'Timeout'
  if (kind === 'challenge') return 'Blocked'
  if (status >= 200 && status < 300) return `${status} OK`
  return `${status} ${PHRASES[status] ?? ''}`.trim()
}

export function LogPage() {
  const form = useRef<HTMLFormElement>(null)
  const [filters, setFilters] = useState(NONE)
  const labels = useQuery({ queryKey: ['log-labels'], queryFn: () => request<string[]>('/log/labels') })
  const log = useInfiniteQuery({
    queryKey: ['log', filters],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      const { label, host, errors } = filters
      const values = { before: pageParam ? String(pageParam) : '', label, host, errors: errors ? '1' : '' }
      const query = new URLSearchParams(Object.entries(values).filter(([, value]) => value))
      return request<Page>(`/log?${query}`)
    },
    // A page can have fewer than 50 rows and still have a next page, so only next_before counts.
    getNextPageParam: (last) => last.next_before ?? undefined,
  })
  const rows = log.data?.pages.flatMap((page) => page.rows)
  const clear = () => {
    form.current?.reset()
    setFilters(NONE)
    document.getElementById('log-label')?.focus()
  }
  return (
    <>
      <h1>Log</h1>
      <form ref={form} aria-label="Filters" onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const [label, host] = ['label', 'host'].map((name) => String(data.get(name)).trim())
        setFilters({ label, host, errors: data.has('errors') })
      }}>
        <label htmlFor="log-label">Key</label>{' '}
        <select id="log-label" name="label">
          <option value="">All keys</option>
          {labels.data?.map((label) => <option key={label}>{label}</option>)}
        </select>{' '}
        <label htmlFor="log-host">Host</label>{' '}
        <input id="log-host" name="host" placeholder="example.com" />{' '}
        <label><input type="checkbox" name="errors" /> Errors only</label>{' '}
        <button type="submit">Apply filters</button>{' '}
        <button type="button" onClick={clear}>Clear filters</button>
      </form>
      {log.error && <p role="alert">{log.error.message}</p>}
      {rows?.length === 0 && (filters.label || filters.host || filters.errors
        ? <p>No rows match these filters. <button type="button" onClick={clear}>Clear filters</button></p>
        : <p>No requests yet. Run a test in the Playground, or point your client at this URL:{' '}
          <code>{location.origin}/api/v1/</code></p>)}
      {!!rows?.length && (
        <table>
          <thead>
            <tr>
              {['Time', 'Key', 'Host', 'Status', 'Duration', 'Error'].map(
                (name) => <th key={name} scope="col">{name}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td><Time iso={row.created_at} /></td>
                <td>{row.key_label}</td>
                <td>{row.host}</td>
                <td style={{ color: row.kind === 'ok' ? OK : BAD }}>{statusLabel(row)}</td>
                <td>{row.duration_ms} ms</td>
                <td>{row.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {log.hasNextPage && (
        <button type="button" disabled={log.isFetchingNextPage} onClick={() => log.fetchNextPage()}>
          {log.isFetchingNextPage ? 'Loading…' : 'Load more'}
        </button>
      )}
    </>
  )
}

import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { request } from '../api'
import { Time } from '../components/Time'

type Row = { id: number; created_at: string; key_label: string; host: string; status: number
  kind: string; duration_ms: number; error: string | null }
type Page = { rows: Row[]; next_before: number | null }
type Filters = { label: string; host: string; errors: boolean }

const PHRASES: Record<number, string> = { 301: 'Moved Permanently', 302: 'Found',
  304: 'Not Modified', 400: 'Bad Request', 401: 'Unauthorized', 403: 'Forbidden', 404: 'Not Found',
  407: 'Proxy Authentication Required', 408: 'Request Timeout', 410: 'Gone',
  429: 'Too Many Requests', 500: 'Internal Server Error', 502: 'Bad Gateway',
  503: 'Service Unavailable', 504: 'Gateway Timeout' }
const OK = 'light-dark(#116329, #3fb950)'
const NONE: Filters = { label: '', host: '', errors: false }

/** A query string of the values that are not empty. */
const search = (values: Record<string, string>) =>
  new URLSearchParams(Object.entries(values).filter(([, value]) => value))

/** The filters in the page URL, so that a reload keeps them. */
function readUrl(): Filters {
  const query = new URLSearchParams(location.search)
  return { label: query.get('key') ?? '', host: query.get('host') ?? '', errors: query.get('errors') === '1' }
}

function writeUrl({ label, host, errors }: Filters) {
  const query = search({ key: label, host, errors: errors ? '1' : '' })
  history.replaceState(null, '', query.size ? `${location.pathname}?${query}` : location.pathname)
}

/** The status label of a log row. */
function statusLabel({ status, kind }: Row) {
  if (kind === 'timeout') return 'Timeout'
  if (kind === 'challenge') return 'Blocked'
  if (status >= 200 && status < 300) return `${status} OK`
  return `${status} ${PHRASES[status] ?? ''}`.trim()
}

export function LogPage() {
  const [filters, setFilters] = useState(readUrl)
  const [draft, setDraft] = useState(filters)
  const change = (part: Partial<Filters>) => setDraft((old) => ({ ...old, ...part }))
  const [paged, setPaged] = useState(false)
  const end = useRef<HTMLParagraphElement>(null)
  const labels = useQuery({ queryKey: ['log-labels'], queryFn: () => request<string[]>('/log/labels') })
  const log = useInfiniteQuery({
    queryKey: ['log', filters],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      const { label, host, errors } = filters
      const before = pageParam ? String(pageParam) : ''
      return request<Page>(`/log?${search({ before, label, host, errors: errors ? '1' : '' })}`)
    },
    // A page can have fewer than 50 rows and still have a next page, so only next_before counts.
    // next_before must go down, or the search of empty windows below can never stop.
    getNextPageParam: (last, _, param) =>
      last.next_before && (!param || last.next_before < param) ? last.next_before : undefined,
    // A refetch reads every loaded page again, and a sparse walk can hold many empty windows.
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  })
  const rows = log.data?.pages.flatMap((page) => page.rows)
  // A combined filter reads one id window for each page, so a page can be empty and not the end.
  const searching = log.hasNextPage && log.data?.pages.at(-1)?.rows.length === 0 && !log.isError
  const { fetchNextPage, isFetchingNextPage } = log
  useEffect(() => {
    if (searching && !isFetchingNextPage) void fetchNextPage()
  }, [searching, isFetchingNextPage, fetchNextPage])
  // The Load more button goes away on the last page. Keep the keyboard focus in the list.
  const ended = paged && !log.hasNextPage
  useEffect(() => {
    if (ended) end.current?.focus()
  }, [ended])
  const apply = (next: Filters) => {
    setDraft(next)
    setFilters(next)
    setPaged(false)
    writeUrl(next)
  }
  const clear = () => {
    apply(NONE)
    document.getElementById('log-label')?.focus()
  }
  const filtered = !!(filters.label || filters.host || filters.errors)
  const status = searching ? 'Searching older requests…'
    : !rows ? ''
    : rows.length ? `${rows.length} ${rows.length === 1 ? 'row' : 'rows'} shown.`
    : filtered && !log.hasNextPage ? 'No rows match these filters.' : ''
  return (
    <>
      <h1>Log</h1>
      <form className="stack" aria-label="Filters" onSubmit={(event) => {
        event.preventDefault()
        apply({ ...draft, host: draft.host.trim() })
      }}>
        <div>
          <label htmlFor="log-label">Key</label>{' '}
          {/* A long key name must not make the page wider than a phone screen. */}
          <select id="log-label" value={draft.label} style={{ maxWidth: '16rem' }}
            onChange={(event) => change({ label: event.target.value })}>
            <option value="">All keys</option>
            {labels.data?.map((label) => <option key={label}>{label}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="log-host">Host</label>{' '}
          <input id="log-host" value={draft.host} aria-describedby="log-host-hint" autoCapitalize="off"
            autoCorrect="off" spellCheck={false} onChange={(event) => change({ host: event.target.value })} />
          <small id="log-host-hint" style={{ display: 'block' }}>A host name or a URL, for example example.com</small>
        </div>
        <label>
          <input type="checkbox" checked={draft.errors} onChange={(event) => change({ errors: event.target.checked })} />
          {' '}Errors only
        </label>
        <div className="actions">
          <button type="submit">Apply filters</button>
          <button type="button" onClick={clear}>Clear filters</button>
        </div>
      </form>
      {log.error && <p role="alert">{log.error.message}</p>}
      <p role="status">{status}</p>
      {rows?.length === 0 && !log.hasNextPage && (filtered
        ? <p><button type="button" onClick={clear}>Clear filters</button></p>
        : <p>No requests yet. Run a test in the Playground, or point your client at this URL:{' '}
          <code>{location.origin}/api/v1/</code></p>)}
      {!!rows?.length && (
        // The table has no control, so the scroll box takes the focus. Then a keyboard user can scroll it.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- axe rule scrollable-region-focusable
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Log rows">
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
                  <td style={{ color: row.kind === 'ok' ? OK : 'var(--error)' }}>{statusLabel(row)}</td>
                  <td>{row.duration_ms} ms</td>
                  <td>{row.error}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ended && <p ref={end} tabIndex={-1}>End of the log.</p>}
      {log.hasNextPage && (
        <button type="button" disabled={isFetchingNextPage || searching} onClick={() => {
          setPaged(true)
          void fetchNextPage()
        }}>
          {searching ? 'Searching…' : isFetchingNextPage ? 'Loading…' : 'Load more'}
        </button>
      )}
    </>
  )
}

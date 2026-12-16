import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useRef, useState, type SubmitEvent } from 'react'
import { request, type ApiError } from '../api'

type Params = Record<string, string | boolean>
type Result = { status: number; headers: Record<string, string>; duration_ms: number
  body: string; truncated: boolean; binary: boolean }
/**
 * The last run. It is in the query client and not in the page, so a return to the page shows it
 * and blocks a second run. A logout clears the client, and with it the run.
 */
type Run = { id: number; params: Params; started: number; result?: Result; error?: ApiError }
const KEY = ['playground']
let runs = 0

const TEXT = [
  ['url', 'URL', 'The page to scrape. If the URL has no scheme, the page adds https://.', 'url'],
  ['wait', 'Wait (ms)', 'The time to wait after the page loads. Only with Render JavaScript.', 'numeric'],
  ['wait_for', 'Wait for (CSS selector)', 'Wait until the page has this element, for example #content. ' +
    'Only with Render JavaScript.', 'text'],
  ['timeout', 'Timeout (ms)', 'The time limit of the scrape. A value below 1000 uses the default.', 'numeric'],
  ['country_code', 'Country code', 'Two letters, for example us. The scrape uses a proxy of this country.', 'text'],
] as const
const FLAGS = [['render_js', 'Render JavaScript', true], ['block_resources', 'Block images and fonts', true],
  ['premium_proxy', 'Premium proxy', false]] as const
const RULES_ERROR = 'Extract rules (JSON) is not valid JSON. Put each name and text in double quotes, ' +
  'for example {"title": "h1"}.'
// A phone keyboard can type curly quotes. JSON and CSS need straight quotes.
const STRAIGHT: Record<string, string> = { '“': '"', '”': '"', '‘': "'", '’': "'" }
const straight = (text: string) => text.replace(/[“”‘’]/g, (quote) => STRAIGHT[quote] ?? quote)
// The off values stop a phone from changing the text.
const PLAIN = { autoCapitalize: 'off', autoCorrect: 'off', autoComplete: 'off', spellCheck: false }

/** The same request as a curl command for /api/v1, with a placeholder for the key. */
function curl(params: Params) {
  const quote = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`
  const pairs = Object.entries({ api_key: 'YOUR_API_KEY', ...params })
  return ['curl -G', quote(`${location.origin}/api/v1/`),
    ...pairs.map(([name, value]) => `--data-urlencode ${quote(`${name}=${value}`)}`)].join(' ')
}

const running = (run: Run | null | undefined) => !!run && !run.result && !run.error

/** Start a run, if no run is in progress. The answer of a run that a logout cleared is dropped. */
function start(client: QueryClient, params: Params) {
  if (running(client.getQueryData<Run>(KEY))) return
  const run: Run = { id: ++runs, params, started: Date.now() }
  client.setQueryData(KEY, run)
  // Compare the id, not the object. setQueryData can keep a copy of the run and not the run itself.
  const end = (change: Partial<Run>) => {
    if (client.getQueryData<Run>(KEY)?.id === run.id) client.setQueryData(KEY, { ...run, ...change })
  }
  request<Result>('/playground', { method: 'POST', body: params })
    .then((result) => end({ result }), (error: ApiError) => end({ error }))
    // A run writes a log row, so the Log page must not show its cached rows.
    .finally(() => client.invalidateQueries({ queryKey: ['log'] }))
}

/** The seconds since the start, in steps of 10, so that a screen reader is not interrupted each second. */
function useSeconds(started: number | undefined) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (started === undefined) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [started])
  return started === undefined ? 0 : Math.max(0, Math.floor((now - started) / 10000) * 10)
}

/** The status line. An error status gives the reason from the pyscrap error body. */
function statusText(run: Run, seconds: number) {
  if (run.error) return run.error.message
  if (!run.result) return seconds ? `Running… ${seconds} s` : 'Running…'
  const { status, duration_ms, body } = run.result
  let reason = ''
  try {
    const error = status >= 400 ? (JSON.parse(body) as { message?: unknown } | null) : null
    const message = error?.message
    if (typeof message === 'string') reason = `: ${message}`
  } catch { /* The body is not a pyscrap error. */ }
  return `Status ${status} in ${duration_ms} ms${reason}`
}

export function PlaygroundPage() {
  const client = useQueryClient()
  const run = useQuery<Run | null>({ queryKey: KEY, queryFn: () => null, enabled: false,
    staleTime: Infinity, gcTime: Infinity }).data
  const busy = running(run)
  const seconds = useSeconds(busy ? run?.started : undefined)
  const [rulesBad, setRulesBad] = useState(false)
  const rules = useRef<HTMLTextAreaElement>(null)
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget.elements
    const field = (name: string) => form.namedItem(name) as HTMLInputElement
    // The fields show the text that the request sends.
    for (const name of ['wait_for', 'extract_rules']) field(name).value = straight(field(name).value)
    const url = field('url').value.trim()
    if (url && !/^[a-z][a-z0-9+.-]*:\/\//i.test(url)) field('url').value = `https://${url}`
    try {
      if (field('extract_rules').value.trim()) JSON.parse(field('extract_rules').value)
      setRulesBad(false)
    } catch {
      setRulesBad(true)
      rules.current?.focus()
      return
    }
    const data = new FormData(event.currentTarget)
    const params: Params = {}
    for (const [name, value] of data) if (typeof value === 'string' && value.trim()) params[name] = value.trim()
    for (const [name] of FLAGS) params[name] = data.has(name)
    start(client, params)
  }
  const before = (name: string) => {
    const value = run?.params[name]
    return typeof value === 'string' ? value : undefined
  }
  const result = run?.result
  return (
    <>
      <h1>Playground</h1>
      <form onSubmit={submit}>
        {TEXT.map(([name, label, hint, mode]) => (
          <p key={name}>
            <label htmlFor={`play-${name}`}>{label}</label>{' '}
            <input id={`play-${name}`} name={name} type="text" required={name === 'url'} inputMode={mode}
              aria-describedby={`play-${name}-hint`} defaultValue={before(name)} {...PLAIN} /><br />
            <small id={`play-${name}-hint`}>{hint}</small>
          </p>
        ))}
        <p>
          <label htmlFor="play-extract_rules">Extract rules (JSON)</label><br />
          <textarea id="play-extract_rules" name="extract_rules" rows={3} cols={50} ref={rules}
            aria-invalid={rulesBad || undefined} defaultValue={before('extract_rules')} {...PLAIN}
            aria-describedby={`play-extract_rules-hint${rulesBad ? ' play-extract_rules-error' : ''}`} />
          <small id="play-extract_rules-hint">
            Names and CSS selectors as JSON, for example {'{"title": "h1"}'}.
          </small>
          {rulesBad && <span id="play-extract_rules-error" role="alert">{RULES_ERROR}</span>}
        </p>
        <p>
          {FLAGS.map(([name, label, on]) => (
            <label key={name}>
              <input type="checkbox" name={name} defaultChecked={run ? run.params[name] === true : on} /> {label}{' '}
            </label>
          ))}
        </p>
        <button type="submit" aria-disabled={busy || undefined}>{busy ? 'Running…' : 'Run'}</button>
      </form>
      <p role="status">{run && statusText(run, seconds)}</p>
      {result && (
        <section aria-label="Result">
          <h2>Result</h2>
          <dl>
            {Object.entries(result.headers).map(([name, value]) => (
              <Fragment key={name}><dt>{name}</dt><dd>{value}</dd></Fragment>
            ))}
          </dl>
          {result.binary ? <p>{result.body}</p> : (
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll it.
            <pre tabIndex={0} style={{ maxHeight: '30rem', overflow: 'auto' }}>{result.body}</pre>
          )}
          {result.truncated && <p>The body is cut at 2 MB.</p>}
        </section>
      )}
      {run && (
        <>
          <p>Run the same request with your key:</p>
          <pre><code>{curl(run.params)}</code></pre>
        </>
      )}
    </>
  )
}

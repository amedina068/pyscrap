import { useMutation } from '@tanstack/react-query'
import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { request, type ApiError } from '../api'

type Params = Record<string, string | boolean>
type Result = { status: number; headers: Record<string, string>; duration_ms: number
  body: string; truncated: boolean; binary: boolean }

const TEXT = [['url', 'URL'], ['wait', 'Wait (ms)'], ['wait_for', 'Wait for (CSS selector)'],
  ['timeout', 'Timeout (ms)'], ['country_code', 'Country code']]
const FLAGS = [['render_js', 'Render JavaScript', true], ['block_resources', 'Block images and fonts', true],
  ['premium_proxy', 'Premium proxy', false]] as const

/** The same request as a curl command for /api/v1, with a placeholder for the key. */
function curl(params: Params) {
  const quote = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`
  const pairs = Object.entries({ api_key: 'YOUR_API_KEY', ...params })
  return ['curl -G', quote(`${location.origin}/api/v1/`),
    ...pairs.map(([name, value]) => `--data-urlencode ${quote(`${name}=${value}`)}`)].join(' ')
}

export function PlaygroundPage() {
  const [seconds, setSeconds] = useState(0)
  // isPending changes only after a render, so a fast second submit needs this guard.
  const busy = useRef(false)
  const run = useMutation<Result, ApiError, Params>({
    mutationFn: (params) => request<Result>('/playground', { method: 'POST', body: params }),
    onMutate: () => setSeconds(0),
    onSettled: () => (busy.current = false),
  })
  useEffect(() => {
    if (!run.isPending) return
    const start = Date.now()
    const timer = setInterval(() => setSeconds(Math.round((Date.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [run.isPending])
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy.current) return
    busy.current = true
    const data = new FormData(event.currentTarget)
    const params: Params = {}
    for (const [name, value] of data) if (String(value).trim()) params[name] = String(value).trim()
    for (const [name] of FLAGS) params[name] = data.has(name)
    run.mutate(params)
  }
  const result = run.data
  return (
    <>
      <h1>Playground</h1>
      <form onSubmit={submit}>
        {TEXT.map(([name, label]) => (
          <p key={name}>
            <label htmlFor={`play-${name}`}>{label}</label>{' '}
            <input id={`play-${name}`} name={name} required={name === 'url'}
              type={name === 'url' ? 'url' : 'text'} />
          </p>
        ))}
        <p>
          <label htmlFor="play-extract_rules">Extract rules (JSON)</label><br />
          <textarea id="play-extract_rules" name="extract_rules" rows={3} cols={50} />
        </p>
        <p>
          {FLAGS.map(([name, label, on]) => (
            <label key={name}><input type="checkbox" name={name} defaultChecked={on} /> {label} </label>
          ))}
        </p>
        <button type="submit" disabled={run.isPending}>
          {run.isPending ? `Running… ${seconds} s` : 'Run'}
        </button>
      </form>
      {run.error && <p role="alert">{run.error.message}</p>}
      <p role="status">{result && `Status ${result.status} in ${result.duration_ms} ms`}</p>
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
      {run.variables && (
        <>
          <p>Run the same request with your key:</p>
          <pre><code>{curl(run.variables)}</code></pre>
        </>
      )}
    </>
  )
}

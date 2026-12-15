import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { request, type ApiError } from '../api'
import { Dialog } from '../components/Dialog'
import { Time } from '../components/Time'

type Key = { id: number; name: string; prefix: string; monthly_quota: number | null
  max_concurrency: number | null; revoked_at: string | null; last_used_at: string | null; used: number }
type Form = { name: string; monthly_quota: string; max_concurrency: string }
/** Close a dialog. A message goes to the status line. */
type Close = (message?: string) => void

const POSITIVE = 'Use a whole number above 0, or leave it empty.'
const HINTS: Partial<Record<keyof Form, string>> = {
  monthly_quota: 'The number of API calls in one UTC month. Leave it empty for no limit.',
  max_concurrency: 'The number of requests that can run at the same time. Leave it empty for no limit.',
}

/**
 * Run one action at a time: a second click before the answer does nothing. The button gets
 * aria-disabled and not disabled, because a disabled button loses the focus.
 */
function useOnce() {
  const busy = useRef(false)
  return (run: () => Promise<unknown>) => {
    if (busy.current) return
    busy.current = true
    run().catch(() => {}).finally(() => { busy.current = false }) // onError shows the error.
  }
}

/** The usage of a key starts again at 0 on the first day of the next UTC month. */
function state(key: Key) {
  if (key.revoked_at) return <>Revoked <Time iso={key.revoked_at} /></>
  if (key.monthly_quota === null || key.used < key.monthly_quota) return 'Active'
  const now = new Date()
  const reset = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1))
  return `Quota reached. Resets on ${reset.toISOString().slice(0, 10)} (UTC).`
}

export function KeysPage() {
  const list = useQuery({ queryKey: ['keys'], queryFn: () => request<Key[]>('/keys') })
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<Key | null>(null)
  const [result, setResult] = useState('')
  const closeRevoke: Close = (message) => {
    setRevoking(null)
    if (message) setResult(message)
  }
  return (
    <>
      <h1>Keys</h1>
      <button type="button" onClick={() => setCreating(true)}>Create key</button>
      <p role="status">{result}</p>
      {list.error && <p role="alert">{list.error.message}</p>}
      {list.data?.length === 0 && <p>No API keys yet. Create one to start scraping.</p>}
      {!!list.data?.length && (
        // When all keys are revoked, the box has no button, so it takes the focus for the keyboard.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll it.
        <div className="table-scroll" role="region" aria-label="Keys" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {['Name', 'Prefix', 'Used this month', 'Concurrency', 'Last used', 'State', 'Actions'].map(
                  (name) => <th key={name} scope="col">{name}</th>)}
              </tr>
            </thead>
            <tbody>
              {list.data.map((key) => (
                <tr key={key.id}>
                  <th scope="row">{key.name}</th>
                  <td><code>{key.prefix}…</code></td>
                  <td>
                    {key.used.toLocaleString()}
                    {key.monthly_quota && ` of ${key.monthly_quota.toLocaleString()}`}
                  </td>
                  <td>{key.max_concurrency ?? 'No limit'}</td>
                  <td>{key.last_used_at ? <Time iso={key.last_used_at} /> : 'Never'}</td>
                  <td>{state(key)}</td>
                  <td>
                    {!key.revoked_at && (
                      <button type="button" aria-label={`Revoke ${key.name}`}
                        onClick={() => setRevoking(key)}>Revoke</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {creating && <CreateKey onClose={() => setCreating(false)} />}
      {revoking && <RevokeKey apiKey={revoking} onClose={closeRevoke} />}
    </>
  )
}

function CreateKey({ onClose }: { onClose: () => void }) {
  const client = useQueryClient()
  const [form, setForm] = useState<Form>({ name: '', monthly_quota: '', max_concurrency: '' })
  const [error, setError] = useState<{ field: string; message: string } | null>(null)
  const once = useOnce()
  const create = useMutation<Key & { key: string }, ApiError, object>({
    mutationFn: (body) => request('/keys', { method: 'POST', body }),
    gcTime: 0, // The raw key leaves the mutation cache when the dialog closes.
    onSuccess: () => client.invalidateQueries({ queryKey: ['keys'] }),
  })
  // The focus goes to the field with the error, else it stays on Create.
  const fail = (field: string, message: string) => {
    setError({ field, message })
    document.getElementById(`key-${field}`)?.focus()
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const numbers = ['monthly_quota', 'max_concurrency'] as const
    const bad = numbers.find((name) => form[name] && !/^[1-9]\d*$/.test(form[name]))
    if (bad) return fail(bad, POSITIVE)
    const number = (value: string) => (value ? Number(value) : null)
    const body = { name: form.name.trim(), monthly_quota: number(form.monthly_quota),
      max_concurrency: number(form.max_concurrency) }
    once(() => {
      setError(null)
      return create.mutateAsync(body).catch((failed: ApiError) => fail(failed.field, failed.message))
    })
  }
  const field = (name: keyof Form, label: string) => {
    const bad = error?.field === name
    const hint = HINTS[name]
    const described = [hint && `key-${name}-hint`, bad && `key-${name}-error`].filter(Boolean).join(' ')
    return (
      <p>
        <label htmlFor={`key-${name}`}>{label}</label>{' '}
        <input id={`key-${name}`} value={form[name]} required={name === 'name'}
          maxLength={name === 'name' ? 100 : undefined}
          inputMode={hint ? 'numeric' : undefined} placeholder={hint ? 'No limit' : undefined}
          aria-invalid={bad || undefined} aria-describedby={described || undefined}
          onChange={(event) => setForm({ ...form, [name]: event.target.value })} />
        {hint && <small id={`key-${name}-hint`}> {hint}</small>}
        {bad && <>{' '}<span id={`key-${name}-error`} role="alert">{error.message}</span></>}
      </p>
    )
  }
  // The app shows the key one time only, so Escape does not close it. Only Done closes it.
  return (
    <Dialog title={create.data ? 'Your new key' : 'Create key'} onClose={create.data ? () => {} : onClose}>
      {create.data ? (
        <>
          <NewKey value={create.data.key} />
          <button type="button" onClick={onClose}>Done</button>
        </>
      ) : (
        <form onSubmit={submit}>
          {field('name', 'Name')}
          {field('monthly_quota', 'Monthly quota')}
          {field('max_concurrency', 'Max concurrency')}
          {error && !(error.field in form) && <p role="alert">{error.message}</p>}
          <div className="actions">
            <button type="submit" aria-disabled={create.isPending || undefined}>
              {create.isPending ? 'Creating…' : 'Create'}
            </button>
            <button type="button" onClick={onClose}>Cancel</button>
          </div>
        </form>
      )}
    </Dialog>
  )
}

/** The key, shown this one time, selected, with Copy and a ready curl command. */
function NewKey({ value }: { value: string }) {
  const input = useRef<HTMLInputElement>(null)
  const command = useRef<HTMLElement>(null)
  const [status, setStatus] = useState('')
  const curl = `curl '${location.origin}/api/v1/?api_key=${value}&url=https://example.com'`
  useEffect(() => {
    input.current?.focus()
    input.current?.select()
  }, [])
  const copy = (text: string, what: 'key' | 'command') => async () => {
    try {
      await navigator.clipboard.writeText(text)
      setStatus(what === 'key' ? 'Copied' : 'Command copied')
    } catch {
      // No clipboard, for example on plain http. The text stays selected for a manual copy.
      if (what === 'key') {
        input.current?.focus()
        input.current?.select()
      } else if (command.current) getSelection()?.selectAllChildren(command.current)
      setStatus(`Copy failed. Select the ${what} and copy it.`)
    }
  }
  return (
    <>
      <p>You cannot see this key again. Copy it now.</p>
      <label htmlFor="new-key">API key</label>{' '}
      <input id="new-key" ref={input} readOnly value={value} autoComplete="off" spellCheck={false} />{' '}
      <button type="button" onClick={copy(value, 'key')}>Copy</button>
      <p role="status">{status}</p>
      <p>Test it in a terminal:</p>
      <pre><code ref={command}>{curl}</code></pre>
      <p><button type="button" onClick={copy(curl, 'command')}>Copy command</button></p>
    </>
  )
}

function RevokeKey({ apiKey, onClose }: { apiKey: Key; onClose: Close }) {
  const client = useQueryClient()
  const cancel = useRef<HTMLButtonElement>(null)
  const once = useOnce()
  const revoke = useMutation<void, ApiError>({
    mutationFn: () => request(`/keys/${apiKey.id}/revoke`, { method: 'POST' }),
    // The row loses its button first, so the Dialog sends the focus to the heading.
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['keys'] })
      onClose(`Key ${apiKey.name} revoked.`)
    },
  })
  return (
    <Dialog title="Revoke key" onClose={() => onClose()} initialFocus={cancel}>
      <p>Revoke {apiKey.name}? Clients that use this key get 401 at once.</p>
      {revoke.error && <p role="alert">{revoke.error.message}</p>}
      <div className="actions">
        <button type="button" aria-disabled={revoke.isPending || undefined}
          onClick={() => once(() => revoke.mutateAsync())}>
          {revoke.isPending ? 'Revoking…' : 'Revoke'}
        </button>
        <button type="button" ref={cancel} onClick={() => onClose()}>Cancel</button>
      </div>
    </Dialog>
  )
}

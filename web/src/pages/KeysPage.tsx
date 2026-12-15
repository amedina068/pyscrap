import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { request, type ApiError } from '../api'
import { Dialog } from '../components/Dialog'
import { Time } from '../components/Time'

type Key = { id: number; name: string; prefix: string; monthly_quota: number | null
  max_concurrency: number | null; revoked_at: string | null; last_used_at: string | null; used: number }
type Form = { name: string; monthly_quota: string; max_concurrency: string }

const POSITIVE = 'Use a whole number above 0, or leave it empty.'

export function KeysPage() {
  const list = useQuery({ queryKey: ['keys'], queryFn: () => request<Key[]>('/keys') })
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<Key | null>(null)
  return (
    <>
      <h1>Keys</h1>
      <button type="button" onClick={() => setCreating(true)}>Create key</button>
      {list.error && <p role="alert">{list.error.message}</p>}
      {list.data?.length === 0 && <p>No API keys yet. Create one to start scraping.</p>}
      {!!list.data?.length && (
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
                <td>{key.revoked_at ? <>Revoked <Time iso={key.revoked_at} /></> : 'Active'}</td>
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
      )}
      {creating && <CreateKey onClose={() => setCreating(false)} />}
      {revoking && <RevokeKey apiKey={revoking} onClose={() => setRevoking(null)} />}
    </>
  )
}

function CreateKey({ onClose }: { onClose: () => void }) {
  const client = useQueryClient()
  const [form, setForm] = useState<Form>({ name: '', monthly_quota: '', max_concurrency: '' })
  const [error, setError] = useState<{ field: string; message: string } | null>(null)
  const create = useMutation<Key & { key: string }, ApiError, object>({
    mutationFn: (body) => request('/keys', { method: 'POST', body }),
    gcTime: 0, // The raw key leaves the mutation cache when the dialog closes.
    onSuccess: () => client.invalidateQueries({ queryKey: ['keys'] }),
    onError: setError,
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const numbers = ['monthly_quota', 'max_concurrency'] as const
    const bad = numbers.find((name) => form[name] && !/^[1-9]\d*$/.test(form[name]))
    if (bad) return setError({ field: bad, message: POSITIVE })
    setError(null)
    const number = (value: string) => (value ? Number(value) : null)
    create.mutate({ name: form.name.trim(), monthly_quota: number(form.monthly_quota),
      max_concurrency: number(form.max_concurrency) })
  }
  const field = (name: keyof Form, label: string) => {
    const bad = error?.field === name
    return (
      <p>
        <label htmlFor={`key-${name}`}>{label}</label>{' '}
        <input id={`key-${name}`} value={form[name]} required={name === 'name'}
          inputMode={name === 'name' ? undefined : 'numeric'}
          placeholder={name === 'name' ? undefined : 'No limit'}
          aria-invalid={bad || undefined} aria-describedby={bad ? `key-${name}-error` : undefined}
          onChange={(event) => setForm({ ...form, [name]: event.target.value })} />{' '}
        {bad && <span id={`key-${name}-error`} role="alert">{error.message}</span>}
      </p>
    )
  }
  return (
    <Dialog title={create.data ? 'Your new key' : 'Create key'} onClose={onClose}>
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
          <button type="submit" disabled={create.isPending}>Create</button>{' '}
          <button type="button" onClick={onClose}>Cancel</button>
        </form>
      )}
    </Dialog>
  )
}

/** The key, shown this one time, selected, with Copy and a ready curl command. */
function NewKey({ value }: { value: string }) {
  const input = useRef<HTMLInputElement>(null)
  const [status, setStatus] = useState('')
  useEffect(() => {
    input.current?.focus()
    input.current?.select()
  }, [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      setStatus('Copied')
    } catch {
      // No clipboard, for example on plain http. The key stays selected for a manual copy.
      input.current?.focus()
      input.current?.select()
      setStatus('Copy failed. Select the key and copy it.')
    }
  }
  return (
    <>
      <p>You cannot see this key again. Copy it now.</p>
      <label htmlFor="new-key">API key</label>{' '}
      <input id="new-key" ref={input} readOnly value={value} size={40} autoComplete="off" spellCheck={false} />{' '}
      <button type="button" onClick={copy}>Copy</button>
      <p role="status">{status}</p>
      <p>Test it:</p>
      <pre><code>{`curl '${location.origin}/api/v1/?api_key=${value}&url=https://example.com'`}</code></pre>
    </>
  )
}

function RevokeKey({ apiKey, onClose }: { apiKey: Key; onClose: () => void }) {
  const client = useQueryClient()
  const cancel = useRef<HTMLButtonElement>(null)
  const revoke = useMutation<void, ApiError>({
    mutationFn: () => request(`/keys/${apiKey.id}/revoke`, { method: 'POST' }),
    // The row leaves the list first, so the Dialog sends the focus to the heading.
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['keys'] })
      onClose()
    },
  })
  return (
    <Dialog title="Revoke key" onClose={onClose} initialFocus={cancel}>
      <p>Revoke {apiKey.name}? Clients that use this key get 401 at once.</p>
      {revoke.error && <p role="alert">{revoke.error.message}</p>}
      <button type="button" disabled={revoke.isPending} onClick={() => revoke.mutate()}>
        Revoke
      </button>{' '}
      <button type="button" ref={cancel} onClick={onClose}>Cancel</button>
    </Dialog>
  )
}

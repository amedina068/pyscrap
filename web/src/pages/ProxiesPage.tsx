import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type InputHTMLAttributes } from 'react'
import { request, type ApiError } from '../api'
import { Dialog } from '../components/Dialog'
import { Time } from '../components/Time'
import { useOnce } from '../useOnce'

type Proxy = {
  id: number; label: string; display: string; country: string | null; premium: boolean
  enabled: boolean; last_check_at: string | null; last_check_ok: boolean | null
  last_check_error: string | null; last_exit_ip: string | null; error: string | null
}
type Check = { ok: boolean; exit_ip: string | null; latency_ms: number; reason: string | null }
/** Close a dialog. A message goes to the status line. */
type Close = (message?: string) => void

export function ProxiesPage() {
  const client = useQueryClient()
  const list = useQuery({ queryKey: ['proxies'], queryFn: () => request<Proxy[]>('/proxies') })
  const [editing, setEditing] = useState<Proxy | 'new' | null>(null)
  const [deleting, setDeleting] = useState<Proxy | null>(null)
  const [result, setResult] = useState('')
  const once = useOnce()
  const check = useMutation<Check, ApiError, Proxy>({
    mutationFn: (proxy) => request<Check>(`/proxies/${proxy.id}/test`, { method: 'POST' }),
    onMutate: (proxy) => setResult(`Testing ${proxy.label}…`),
    onSuccess: (r, proxy) => setResult(r.ok
      ? `${proxy.label}: the test passed. Exit IP ${r.exit_ip}, ${r.latency_ms} ms.`
      : `${proxy.label}: the test failed. ${r.reason}`),
    onError: (error, proxy) => setResult(`${proxy.label}: the test failed. ${error.message}`),
    onSettled: () => client.invalidateQueries({ queryKey: ['proxies'] }),
  })
  const close: Close = (message) => {
    setEditing(null)
    setDeleting(null)
    if (message) setResult(message)
  }
  // A dialog clears the status line. Then a message that is the same as the last one is announced again.
  const open = (dialog: () => void) => {
    setResult('')
    dialog()
  }
  return (
    <>
      <h1>Proxies</h1>
      <button type="button" onClick={() => open(() => setEditing('new'))}>Add proxy</button>
      <p role="status">{result}</p>
      {list.error && <p role="alert">{list.error.message}</p>}
      {list.data?.length === 0 && (
        <p>
          With no proxies, requests go direct and <code>premium_proxy</code> and{' '}
          <code>country_code</code> have no effect.
        </p>
      )}
      {!!list.data?.length && (
        // The buttons scroll the box only to themselves, so the box takes the focus for the keyboard.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll it.
        <div className="table-scroll" role="region" aria-label="Proxies" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {['Label', 'Proxy', 'Country', 'Premium', 'Enabled', 'Last check', 'Actions'].map(
                  (name) => <th key={name} scope="col">{name}</th>)}
              </tr>
            </thead>
            <tbody>
              {list.data.map((proxy) => {
                const testing = check.isPending && check.variables?.id === proxy.id
                return (
                  <tr key={proxy.id}>
                    <th scope="row">{proxy.label}</th>
                    <td>{proxy.error ?? proxy.display}</td>
                    <td>{proxy.country?.toUpperCase() ?? 'Any'}</td>
                    <td>{proxy.premium ? 'Yes' : 'No'}</td>
                    <td>{proxy.enabled ? 'Yes' : 'No'}</td>
                    <td>
                      {proxy.last_check_at ? <Time iso={proxy.last_check_at} /> : 'Never'}
                      {proxy.last_check_at && (proxy.last_check_ok
                        ? ` OK, exit IP ${proxy.last_exit_ip}`
                        : ` Failed: ${proxy.last_check_error}`)}
                    </td>
                    <td>
                      <div className="actions">
                        <button type="button" disabled={!!proxy.error}
                          aria-disabled={check.isPending || undefined}
                          aria-label={`${testing ? 'Testing…' : 'Test'} ${proxy.label}`}
                          onClick={() => once(() => check.mutateAsync(proxy))}>
                          {testing ? 'Testing…' : 'Test'}
                        </button>
                        <button type="button" aria-label={`Edit ${proxy.label}`}
                          onClick={() => open(() => setEditing(proxy))}>Edit</button>
                        <button type="button" aria-label={`Delete ${proxy.label}`}
                          onClick={() => open(() => setDeleting(proxy))}>Delete</button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {editing && <ProxyForm proxy={editing === 'new' ? null : editing} onClose={close} />}
      {deleting && <DeleteProxy proxy={deleting} onClose={close} />}
    </>
  )
}

/**
 * A mutation that refreshes the list and then closes its dialog with a message. The list
 * refreshes first, so a deleted row is gone and the Dialog sends the focus to the heading.
 */
function useChange<T>(fn: () => Promise<T>, onClose: Close, message: (data: T) => string) {
  const client = useQueryClient()
  return useMutation<T, ApiError>({
    mutationFn: fn,
    onSuccess: async (data) => {
      await client.invalidateQueries({ queryKey: ['proxies'] })
      onClose(message(data))
    },
  })
}

const FIELDS = ['label', 'url', 'country']

function ProxyForm({ proxy, onClose }: { proxy: Proxy | null; onClose: Close }) {
  const [form, setForm] = useState({
    label: proxy?.label ?? '', url: '', country: proxy?.country ?? '',
    premium: proxy?.premium ?? false, enabled: proxy?.enabled ?? true,
  })
  const once = useOnce()
  const save = useChange(() => {
    const body = { label: form.label, url: form.url || null, country: form.country || null,
      premium: form.premium }
    // On edit, url null keeps the stored URL, and PUT also replaces enabled.
    return proxy
      ? request<Proxy>(`/proxies/${proxy.id}`, { method: 'PUT', body: { ...body, enabled: form.enabled } })
      : request<Proxy>('/proxies', { method: 'POST', body })
  }, onClose, (saved) => `Proxy ${saved.label} ${proxy ? 'saved' : 'added'}.`)
  const field = (name: 'label' | 'url' | 'country') => ({
    name, error: save.error, value: form[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  })
  const box = (name: 'premium' | 'enabled', label: string) => (
    <label>
      <input type="checkbox" checked={form[name]}
        onChange={(event) => setForm({ ...form, [name]: event.target.checked })} /> {label}
    </label>
  )
  return (
    <Dialog title={proxy ? 'Edit proxy' : 'Add proxy'} onClose={() => onClose()}>
      <form onSubmit={(event) => {
        event.preventDefault()
        // The focus goes to the field with the error, else it stays on Save.
        once(() => save.mutateAsync().catch((error: ApiError) =>
          document.getElementById(`proxy-${error.field}`)?.focus()))
      }}>
        {!proxy && <p>Every scrape uses this proxy at once. Test it after you save.</p>}
        <Field label="Label" required maxLength={100} {...field('label')} />
        <Field label="Proxy URL" type="url" autoCapitalize="off"
          placeholder="http://user:password@proxy.example.com:8080"
          hint={proxy ? 'Leave this empty to keep the stored URL.' : undefined} {...field('url')} />
        <Field label="Country" hint="Two letters, for example us. Empty means any country."
          maxLength={2} {...field('country')} />
        <p>{box('premium', 'Premium')} {proxy && box('enabled', 'Enabled')}</p>
        {save.error && !FIELDS.includes(save.error.field) && <p role="alert">{save.error.message}</p>}
        <div className="actions">
          <button type="submit" aria-disabled={save.isPending || undefined}>
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
          <button type="button" onClick={() => onClose()}>Cancel</button>
        </div>
      </form>
    </Dialog>
  )
}

type FieldProps = InputHTMLAttributes<HTMLInputElement> & {
  name: string; label: string; hint?: string | undefined; error: ApiError | null
}

/** A labelled input. The API error of this field shows under it and marks it invalid. */
function Field({ name, label, hint, error, ...input }: FieldProps) {
  const id = `proxy-${name}`
  const bad = error?.field === name
  const described = [hint && `${id}-hint`, bad && `${id}-error`].filter(Boolean).join(' ')
  return (
    <p>
      <label htmlFor={id}>{label}</label>{' '}
      <input id={id} name={name} aria-invalid={bad || undefined} autoComplete="off" spellCheck={false}
        aria-describedby={described || undefined} {...input} />
      {hint && <small id={`${id}-hint`}> {hint}</small>}
      {bad && <>{' '}<span id={`${id}-error`} role="alert">{error.message}</span></>}
    </p>
  )
}

function DeleteProxy({ proxy, onClose }: { proxy: Proxy; onClose: Close }) {
  const cancel = useRef<HTMLButtonElement>(null)
  const once = useOnce()
  const remove = useChange(() => request(`/proxies/${proxy.id}`, { method: 'DELETE' }), onClose,
    () => `Proxy ${proxy.label} deleted.`)
  return (
    <Dialog title="Delete proxy" onClose={() => onClose()} initialFocus={cancel}>
      <p>Delete {proxy.label}? Requests stop using this proxy at once.</p>
      {!proxy.error && <p>Proxy URL: <code>{proxy.display}</code></p>}
      {remove.error && <p role="alert">{remove.error.message}</p>}
      <div className="actions">
        <button type="button" aria-disabled={remove.isPending || undefined}
          onClick={() => once(() => remove.mutateAsync())}>
          {remove.isPending ? 'Deleting…' : 'Delete'}
        </button>
        <button type="button" ref={cancel} onClick={() => onClose()}>Cancel</button>
      </div>
    </Dialog>
  )
}

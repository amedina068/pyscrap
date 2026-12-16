import type { InputHTMLAttributes } from 'react'

type Props = InputHTMLAttributes<HTMLInputElement> & {
  prefix: string; name: string; label: string; hint?: string | undefined
  error: { field: string; message: string } | null
}

/** A labelled input with the id prefix-name. The error of this field shows under it and marks it invalid. */
export function Field({ prefix, name, label, hint, error, ...input }: Props) {
  const id = `${prefix}-${name}`
  const bad = error?.field === name
  const described = [hint && `${id}-hint`, bad && `${id}-error`].filter(Boolean).join(' ')
  return (
    <p>
      <label htmlFor={id}>{label}</label>{' '}
      <input id={id} name={name} aria-invalid={bad || undefined} aria-describedby={described || undefined}
        {...input} />
      {hint && <small id={`${id}-hint`}> {hint}</small>}
      {bad && <>{' '}<span id={`${id}-error`} role="alert">{error.message}</span></>}
    </p>
  )
}

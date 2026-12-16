import { renderHook } from '@testing-library/react'
import { expect, test } from 'vitest'
import { useOnce } from './useOnce'

const tick = () => new Promise((resolve) => setTimeout(resolve, 0))

test('useOnce ignores a second call while the first is pending, then runs a new call', async () => {
  const { result } = renderHook(() => useOnce())
  let finish = () => {}
  let runs = 0
  const run = () => {
    runs += 1
    return new Promise<void>((resolve) => { finish = resolve })
  }

  result.current(run)
  result.current(run)
  expect(runs).toBe(1)

  finish()
  await tick()
  result.current(run)
  expect(runs).toBe(2)
})

test('useOnce runs a new call after the first one fails', async () => {
  const { result } = renderHook(() => useOnce())
  let runs = 0
  const fail = () => {
    runs += 1
    return Promise.reject(new Error('no'))
  }

  result.current(fail)
  await tick()
  result.current(fail)
  expect(runs).toBe(2)
})

test('useOnce runs a new call after the first one throws before it returns a promise', async () => {
  const { result } = renderHook(() => useOnce())
  let runs = 0
  const fail = (): Promise<void> => {
    runs += 1
    throw new Error('no')
  }

  expect(() => result.current(fail)).not.toThrow()
  await tick()
  result.current(fail)
  expect(runs).toBe(2)
})

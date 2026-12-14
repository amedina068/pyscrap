import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { App } from './App'

test('App renders the heading', () => {
  render(<App />)
  expect(screen.getByRole('heading', { name: 'pyscrap' })).toBeTruthy()
})

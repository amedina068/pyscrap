// @vitest-environment node
import { ESLint } from 'eslint'
import { expect, test } from 'vitest'

// The first ESLint run loads all the plugins. On a loaded machine, it takes more than 5 s.
// The type-aware rules know only the files on disk, so the test text uses the path of a real file.
test('lint fails on a jsx-a11y violation', async () => {
  const code = 'export const Photo = () => <img src="photo.png" />\n'
  const [result] = await new ESLint().lintText(code, { filePath: 'src/main.tsx' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('jsx-a11y/alt-text')
  expect(result?.errorCount).toBeGreaterThan(0)
}, 30_000)

test('lint fails on URL.parse, which old browsers do not have', async () => {
  const code = "export const url = URL.parse('/keys', 'http://example.com')\n"
  const [result] = await new ESLint().lintText(code, { filePath: 'src/useRoute.ts' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('no-restricted-properties')
}, 30_000)

test('lint fails on a use of an any value', async () => {
  const code = "export const title: unknown = JSON.parse('{}').title\n"
  const [result] = await new ESLint().lintText(code, { filePath: 'src/useRoute.ts' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('@typescript-eslint/no-unsafe-member-access')
}, 30_000)

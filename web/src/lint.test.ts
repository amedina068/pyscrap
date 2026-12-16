// @vitest-environment node
import { ESLint } from 'eslint'
import { expect, test } from 'vitest'

const eslint = new ESLint()

// The first ESLint run loads all the plugins and TypeScript. With coverage, it takes about 60 s.
// The type-aware rules know only the files on disk, so the test text uses the path of a real file.
test('lint fails on a jsx-a11y violation', async () => {
  const code = 'export const Photo = () => <img src="photo.png" />\n'
  const [result] = await eslint.lintText(code, { filePath: 'src/main.tsx' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('jsx-a11y/alt-text')
  expect(result?.errorCount).toBeGreaterThan(0)
}, 120_000)

test('lint fails on URL.parse, which old browsers do not have', async () => {
  const code = "export const url = URL.parse('/keys', 'http://example.com')\n"
  const [result] = await eslint.lintText(code, { filePath: 'src/useRoute.ts' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('no-restricted-properties')
}, 120_000)

test('lint fails on a use of an any value', async () => {
  const code = "export const title: unknown = JSON.parse('{}').title\n"
  const [result] = await eslint.lintText(code, { filePath: 'src/useRoute.ts' })
  expect(result?.messages.map((message) => message.ruleId)).toContain('@typescript-eslint/no-unsafe-member-access')
}, 120_000)

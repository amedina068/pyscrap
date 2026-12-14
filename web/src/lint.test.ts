// @vitest-environment node
import { ESLint } from 'eslint'
import { expect, test } from 'vitest'

test('lint fails on a jsx-a11y violation', async () => {
  const code = 'export const Photo = () => <img src="photo.png" />\n'
  const [result] = await new ESLint().lintText(code, { filePath: 'src/Photo.tsx' })
  expect(result.messages.map((message) => message.ruleId)).toContain('jsx-a11y/alt-text')
  expect(result.errorCount).toBeGreaterThan(0)
})

import js from '@eslint/js'
import jsxA11y from 'eslint-plugin-jsx-a11y'
import reactHooks from 'eslint-plugin-react-hooks'
import { defineConfig, globalIgnores } from 'eslint/config'
import globals from 'globals'
import tseslint from 'typescript-eslint'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.strictTypeChecked,
      tseslint.configs.stylisticTypeChecked,
      reactHooks.configs.flat.recommended,
      jsxA11y.flatConfigs.strict,
    ],
    languageOptions: {
      globals: globals.browser,
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      'no-restricted-properties': [
        'error',
        {
          object: 'URL',
          property: 'parse',
          message: 'Safari 17 and Chrome 125 do not have URL.parse. Use new URL() in a try block.',
        },
      ],
      eqeqeq: 'error',
      'no-console': 'error',
      'no-eval': 'error',
      // An arrow that returns a void call, for example () => setOpen(true), is the React style.
      '@typescript-eslint/no-confusing-void-expression': 'off',
      // Promise<void> and a void callback type are clear here.
      '@typescript-eslint/no-invalid-void-type': 'off',
      // request() wraps every failure in ApiError, and each mutation names ApiError as its error type.
      '@typescript-eslint/use-unknown-in-catch-callback-variable': 'off',
      // An empty string must fall back to the next value, as a missing value does.
      '@typescript-eslint/prefer-nullish-coalescing': ['error', { ignorePrimitives: { string: true } }],
      // The code uses type aliases for props and API shapes.
      '@typescript-eslint/consistent-type-definitions': ['error', 'type'],
      '@typescript-eslint/restrict-template-expressions': ['error', { allowNumber: true }],
      // React accepts an async event handler. A floating promise is still an error.
      '@typescript-eslint/no-misused-promises': ['error', { checksVoidReturn: { attributes: false } }],
    },
  },
  {
    files: ['**/*.test.{ts,tsx}', 'src/testing.tsx', 'src/setupTests.ts'],
    rules: {
      // A test knows that the element or the call is there.
      '@typescript-eslint/no-non-null-assertion': 'off',
      // A test stub can do nothing.
      '@typescript-eslint/no-empty-function': 'off',
      // Mock calls and parsed request bodies are any. The assertions check their values.
      '@typescript-eslint/no-unsafe-argument': 'off',
      '@typescript-eslint/no-unsafe-assignment': 'off',
      '@typescript-eslint/no-unsafe-member-access': 'off',
      '@typescript-eslint/no-unsafe-return': 'off',
    },
  },
])

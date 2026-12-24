// @vitest-environment node
import { ESLint } from 'eslint'
import tseslint from 'typescript-eslint'
import { fileURLToPath } from 'node:url'
import { expect, test } from 'vitest'

const eslint = new ESLint({
  cwd: fileURLToPath(new URL('..', import.meta.url)),
  // The samples are not files of the project, so the type rules are off.
  overrideConfig: [
    tseslint.configs.disableTypeChecked,
    { languageOptions: { parserOptions: { project: false } } },
  ],
})

async function rules(code: string): Promise<(string | null)[]> {
  const [result] = await eslint.lintText(code, { filePath: 'src/sample.tsx' })
  return result?.messages.map((message) => message.ruleId) ?? []
}

test.each([
  'export const a = <div dangerouslySetInnerHTML={{ __html: "x" }} />',
  'export const a = { dangerouslySetInnerHTML: { __html: "x" } }',
  'document.body.innerHTML = "x"',
  'document.body.insertAdjacentHTML("beforeend", "x")',
])('refuses HTML from text: %s', async (code) => {
  expect(await rules(code)).toContain('no-restricted-syntax')
})

test('refuses crypto.randomUUID, which needs a secure context', async () => {
  expect(await rules('export const id = crypto.randomUUID()')).toContain('no-restricted-properties')
})

test('allows rendering text', async () => {
  expect(await rules('export const a = <div title="x">{"<b>"}</div>')).toEqual([])
})

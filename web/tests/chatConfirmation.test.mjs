import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/chatConfirmation.ts', import.meta.url), 'utf8')
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText
const { parseConfirmation } = await import(
  `data:text/javascript;base64,${Buffer.from(javascript).toString('base64')}`
)

test('hides the code while retaining the preview and exact confirmation command', () => {
  const reply = 'האם לעדכן את משימה 1? לאישור כתוב: אשר a12f09. לביטול כתוב: ביטול'
  assert.deepEqual(parseConfirmation(reply), {
    text: 'האם לעדכן את משימה 1? לביטול כתוב: ביטול',
    command: 'אשר a12f09',
  })
})

test('ignores normal messages and malformed confirmation previews', () => {
  for (const reply of [
    'משימה 1: לאישור כתוב: אשר a12f09. לביטול כתוב: ביטול',
    'האם לעדכן? לאישור כתוב: אשר a12f0. לביטול כתוב: ביטול',
    'האם לעדכן? לאישור כתוב: אשר a12f09. לביטול כתוב: ביטול נוסף',
  ]) {
    assert.equal(parseConfirmation(reply), null)
  }
})

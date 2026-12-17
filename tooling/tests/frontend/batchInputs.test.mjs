import assert from 'node:assert/strict'
import test from 'node:test'
import { expandInputs, inFolder, settleInputs } from '../../frontend/src/features/audio-tools/batchInputs.ts'
import { loadBatchInputs } from './batchInputsHarness.mjs'

const plain = value => JSON.parse(JSON.stringify(value))

test('folder membership follows the scanner path join on both separators', () => {
  assert.equal(inFolder('D:\\voice\\a.wav', 'D:\\voice'), true)
  assert.equal(inFolder('D:\\voice\\sub\\a.wav', 'D:\\voice\\'), true)
  assert.equal(inFolder('D:\\voice2\\a.wav', 'D:\\voice'), false)
  assert.equal(inFolder('/music/a.wav', '/music'), true)
  assert.equal(inFolder('/musician/a.wav', '/music'), false)
})

test('expansion keeps list order and assigns a file to its first entry only', () => {
  const batch = expandInputs(['/one.wav', '/set', '/set/b.wav', '/two.wav'], new Map([['/set', ['/set/a.wav', '/set/b.wav']]]))
  assert.deepEqual(batch.files, ['/one.wav', '/set/a.wav', '/set/b.wav', '/two.wav'])
  assert.deepEqual(batch.entries.get('/set/b.wav'), [])
})

test('settling keeps untouched folders whole, splits partly processed folders and keeps entries added during the run', () => {
  const folders = { '/done': 2, '/partial': 3, '/failed': 1 }
  const batch = expandInputs(['/done', '/partial', '/failed', '/single.wav'], new Map([
    ['/done', ['/done/1.wav', '/done/2.wav']],
    ['/partial', ['/partial/1.wav', '/partial/2.wav', '/partial/3.wav']],
    ['/failed', ['/failed/1.wav']],
  ]))
  const next = settleInputs(['/done', '/partial', '/failed', '/single.wav', '/later'], { ...folders, '/later': 4 }, batch,
    new Set(['/partial/2.wav', '/failed/1.wav']))
  assert.deepEqual(next.inputs, ['/partial/2.wav', '/failed', '/later'])
  assert.deepEqual(next.folders, { '/failed': 1, '/later': 4 })
})

test('a picked folder is listed once with its file count and rescanned when a run starts', async () => {
  const tree = { '/voice': ['/voice/a.wav', '/voice/b.wav'] }
  const h = loadBatchInputs({ tree, picked: '/voice' })
  const batch = h.useBatchInputs()
  await batch.pickFolder()
  await batch.pickFolder()
  assert.deepEqual(plain(batch.inputs.value), ['/voice'])
  assert.equal(batch.fileCount.value, 2)
  assert.deepEqual(h.messages.map(([level, text]) => [level, text.split(':')[0]]), [['success', 'tools.folderScanned'], ['info', 'tools.folderAlreadyAdded']])

  batch.addFiles(['/single.wav', '/single.wav'])
  tree['/voice'] = [...tree['/voice'], '/voice/c.wav']
  const submitted = await batch.prepare()
  assert.deepEqual(submitted.files, ['/voice/a.wav', '/voice/b.wav', '/voice/c.wav', '/single.wav'])
  assert.equal(batch.fileCount.value, 4)
  assert.equal(batch.scanning.value, false)

  batch.settle(submitted, ['/voice/b.wav'])
  assert.deepEqual(plain(batch.inputs.value), ['/voice/b.wav'])
  assert.deepEqual(plain(batch.folders.value), {})
})

test('an empty folder is not listed and a run with no files reports it', async () => {
  const h = loadBatchInputs({ picked: '/empty' })
  const batch = h.useBatchInputs()
  await batch.pickFolder()
  assert.deepEqual(plain(batch.inputs.value), [])
  assert.deepEqual(h.messages, [['info', 'tools.folderEmpty']])

  h.values.get('inputs').value = ['/gone']
  h.values.get('inputFolders').value = { '/gone': 5 }
  const submitted = await batch.prepare()
  assert.deepEqual(submitted.files, [])
  assert.deepEqual(h.messages.at(-1), ['warning', 'tools.folderEmpty'])
})

test('dropped folders become folder entries and dropped files stay individual', () => {
  const h = loadBatchInputs()
  const batch = h.useBatchInputs()
  batch.addDropped(['/drop/x.wav', '/set/a.wav', '/set/sub/b.wav'], ['/drop/x.wav', '/set', '/notes.txt'])
  assert.deepEqual(plain(batch.inputs.value), ['/drop/x.wav', '/set'])
  assert.deepEqual(plain(batch.folders.value), { '/set': 2 })
  batch.remove('/set')
  assert.deepEqual(plain(batch.folders.value), {})
  batch.clear()
  assert.deepEqual(plain(batch.inputs.value), [])
})

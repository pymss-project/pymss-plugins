import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import ts from 'typescript'
import * as batchInputs from '../../frontend/src/features/audio-tools/batchInputs.ts'

const code = ts.transpileModule(readFileSync(new URL('../../frontend/src/features/audio-tools/useBatchInputs.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText

/**
 * Load the real batch input composable against an in-memory tool form.
 * `tree` maps a folder path to the audio files a scan of it returns; `picked` is the folder the picker returns.
 */
export function loadBatchInputs({ values = new Map(), tree = {}, picked = null } = {}) {
  const messages = [], scans = []
  const toolRef = (key, initial) => {
    if (!values.has(key)) values.set(key, { value: initial })
    return values.get(key)
  }
  const exports = {}
  vm.runInNewContext(code, {
    exports,
    require: name => ({
      vue: { computed: getter => ({ get value() { return getter() } }), ref: value => ({ value }) },
      'vue-i18n': { useI18n: () => ({ t: (key, params) => params ? `${key}:${JSON.stringify(params)}` : key }) },
      'naive-ui': { useMessage: () => Object.fromEntries(['info', 'success', 'warning', 'error'].map(level => [level, text => messages.push([level, text])])) },
      '@/sdk': {
        toolRef,
        async invoke(command, args) {
          if (command === 'pick_input_folder') return picked
          if (command === 'scan_audio_paths_with_options') { scans.push(args.paths); return { files: tree[args.paths[0]] ?? [], warnings: [] } }
          throw new Error(`Unexpected command: ${command}`)
        },
      },
      './batchInputs': batchInputs,
    })[name],
  })
  return { useBatchInputs: exports.useBatchInputs, toolRef, values, messages, scans }
}

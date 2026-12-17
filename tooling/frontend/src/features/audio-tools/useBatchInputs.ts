import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useMessage } from 'naive-ui'
import { invoke, toolRef } from '@/sdk'
import { expandInputs, inFolder, settleInputs, type InputBatch, type InputFolders } from './batchInputs'

type ScanResult = { files: string[]; warnings: string[] }

function scanFolder(folder: string) {
  return invoke<ScanResult>('scan_audio_paths_with_options', { paths: [folder], recursive: true, sortFiles: true })
}

/**
 * Batch input list for multi-file tools. Selected files are listed individually; an added
 * folder is listed as one entry and expanded into its audio files when a run starts.
 */
export function useBatchInputs(legacyKey?: string) {
  const { t } = useI18n()
  const message = useMessage()
  const inputs = toolRef<string[]>('inputs', [], legacyKey)
  const folders = toolRef<InputFolders>('inputFolders', {})
  const scanning = ref(false)
  const fileCount = computed(() => inputs.value.reduce((total, path) => total + (Object.hasOwn(folders.value, path) ? folders.value[path]! : 1), 0))

  function addFiles(paths: string[]) {
    const current = new Set(inputs.value)
    inputs.value = [...inputs.value, ...new Set(paths.filter(path => path.trim() && !current.has(path)))]
  }

  function addFolder(path: string, count: number) {
    if (inputs.value.includes(path)) return false
    folders.value = { ...folders.value, [path]: count }
    inputs.value = [...inputs.value, path]
    return true
  }

  /** Accept a drop: dropped audio files are listed individually, dropped folders as one entry each. */
  function addDropped(files: string[], paths: string[]) {
    const scanned = new Set(files)
    for (const path of paths) {
      if (scanned.has(path)) addFiles([path])
      else {
        const count = files.filter(file => inFolder(file, path)).length
        if (count) addFolder(path, count)
      }
    }
  }

  async function pickFolder() {
    const folder = await invoke<string | null>('pick_input_folder')
    if (!folder) return
    scanning.value = true
    try {
      const result = await scanFolder(folder)
      const count = result.files?.length || 0
      if (!count) message.info(t('tools.folderEmpty'))
      else if (addFolder(folder, count)) message.success(t('tools.folderScanned', { count }))
      else message.info(t('tools.folderAlreadyAdded'))
      if (result.warnings?.length) message.warning(t('tools.folderScanWarnings', { count: result.warnings.length }))
    } finally {
      scanning.value = false
    }
  }

  function remove(path: string) {
    inputs.value = inputs.value.filter(item => item !== path)
    if (Object.hasOwn(folders.value, path)) {
      const { [path]: _, ...rest } = folders.value
      folders.value = rest
    }
  }

  function clear() {
    inputs.value = []
    folders.value = {}
  }

  /** Rescan the listed folders and return the files to submit. */
  async function prepare(): Promise<InputBatch> {
    const entries = [...inputs.value]
    const folderFiles = new Map<string, string[]>()
    scanning.value = true
    try {
      for (const entry of entries) {
        if (Object.hasOwn(folders.value, entry)) folderFiles.set(entry, (await scanFolder(entry)).files || [])
      }
    } finally {
      scanning.value = false
    }
    if (folderFiles.size) {
      const counts = { ...folders.value }
      for (const [folder, files] of folderFiles) if (Object.hasOwn(counts, folder)) counts[folder] = files.length
      folders.value = counts
    }
    const batch = expandInputs(entries, folderFiles)
    if (!batch.files.length) message.warning(t('tools.folderEmpty'))
    return batch
  }

  /** Keep only the files of `batch` that are still listed in `remaining`. */
  function settle(batch: InputBatch, remaining: Iterable<string>) {
    const next = settleInputs(inputs.value, folders.value, batch, new Set(remaining))
    folders.value = next.folders
    inputs.value = next.inputs
  }

  return {
    inputs, folders, scanning, fileCount,
    isFolder: (path: string) => Object.hasOwn(folders.value, path),
    addFiles, addDropped, pickFolder, remove, clear, prepare, settle,
  }
}

import type { AudioToolResultBase } from './types'

export function remainingBatchInputs(current: string[], submitted: Set<string>, result: AudioToolResultBase): string[] {
  if (!result.succeeded) return current
  const retry = new Set([...(result.failed || []), ...(result.skipped || [])].map(item => item.path))
  // Keep all inputs if the report cannot account for the submitted batch.
  if ([...retry].some(path => !submitted.has(path)) || result.succeeded !== submitted.size - retry.size) return current
  return current.filter(path => !submitted.has(path) || retry.has(path))
}

/** Input folders and the number of audio files found when each was last scanned. */
export type InputFolders = Record<string, number>

/** The files submitted for one run, grouped by the list entry they came from. */
export type InputBatch = { files: string[]; entries: Map<string, string[]> }

/** Whether a scanned file lies inside `folder`; the scanner joins children onto the given folder path. */
export function inFolder(file: string, folder: string): boolean {
  const base = folder.replace(/[\\/]+$/, '')
  return file.length > base.length + 1 && file.startsWith(base) && (file[base.length] === '/' || file[base.length] === '\\')
}

/** Expand list entries into an ordered, duplicate-free file list. */
export function expandInputs(entries: string[], folderFiles: Map<string, string[]>): InputBatch {
  const seen = new Set<string>()
  const batch: InputBatch = { files: [], entries: new Map() }
  for (const entry of entries) {
    const owned = (folderFiles.get(entry) ?? [entry]).filter(file => !seen.has(file))
    for (const file of owned) seen.add(file)
    batch.files.push(...owned)
    batch.entries.set(entry, owned)
  }
  return batch
}

/**
 * Rebuild the input list after a run. Entries added during the run are kept. A submitted
 * folder stays as one entry while none of its files were consumed; otherwise only its
 * remaining files stay, as individual entries.
 */
export function settleInputs(current: string[], folders: InputFolders, batch: InputBatch, remaining: Set<string>) {
  const listed = new Set<string>()
  const nextFolders: InputFolders = {}
  for (const entry of current) {
    const files = batch.entries.get(entry)
    if (!files) {
      listed.add(entry)
      if (Object.hasOwn(folders, entry)) nextFolders[entry] = folders[entry]!
      continue
    }
    const kept = files.filter(file => remaining.has(file))
    if (Object.hasOwn(folders, entry) && kept.length === files.length) {
      listed.add(entry)
      nextFolders[entry] = files.length
    } else {
      for (const file of kept) listed.add(file)
    }
  }
  return { inputs: [...listed], folders: nextFolders }
}

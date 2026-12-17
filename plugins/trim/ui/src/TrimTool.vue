<script setup lang="ts">
import { toolRef } from '@/sdk'
import { computed, watch } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { useI18n } from 'vue-i18n'
import { useMessage } from 'naive-ui'
import { CloseCircleOutline, ContractOutline, DocumentOutline, FolderOpenOutline } from '@vicons/ionicons5'
import { useSettingsStore } from '@/stores/settings'
import AudioToolPanel from '@/features/audio-tools/shared/AudioToolPanel.vue'
import AudioToolHeader from '@/features/audio-tools/shared/AudioToolHeader.vue'
import { useAudioToolRuntime } from '@/features/audio-tools/runtime'
import { useAudioInputDrop } from '@/features/audio-tools/useAudioInputDrop'
type ScanResult = { files: string[]; warnings: string[] }
const { t } = useI18n(); const message = useMessage(); const settings = useSettingsStore(); const runtime = useAudioToolRuntime(); const state = runtime.stateFor('trim')
const inputs = toolRef<string[]>('inputs', []); const outputDir = toolRef('outputDir', settings.outputDir); const outputFormat = toolRef('outputFormat', 'wav'); const threshold = toolRef<number | null>('threshold', -45); const keepHead = toolRef<number | null>('keepHead', 0); const keepTail = toolRef<number | null>('keepTail', 0); const hopSize = toolRef<number | null>('hopSize', 10); const minRun = toolRef<number | null>('minRun', 30); const fadeIn = toolRef<number | null>('fadeIn', 0); const fadeOut = toolRef<number | null>('fadeOut', 0)
const concurrency = toolRef<number | null>('concurrency', 4)
const formats = ['wav', 'flac', 'mp3'].map(value => ({ label: value.toUpperCase(), value }))
const valid = computed(() => {
  const workers = concurrency.value
  if (workers === null || !Number.isInteger(workers) || workers < 1 || workers > 16) return false
  const values = [threshold.value, keepHead.value, keepTail.value, hopSize.value, minRun.value, fadeIn.value, fadeOut.value]
  if (!values.every((value): value is number => typeof value === 'number' && Number.isFinite(value))) return false
  const [level, head, tail, hop, run, fadeInMs, fadeOutMs] = values
  if (![head, tail, hop, run, fadeInMs, fadeOutMs].every(Number.isInteger)) return false
  return head >= 0 && tail >= 0 && hop > 0 && run >= 0 && fadeInMs >= 0 && fadeOutMs >= 0 && level >= -100 && level <= 0
})
watch(() => settings.outputDir, value => { if (!outputDir.value) outputDir.value = value })
function fileName(path: string) { return path.split(/[\\/]/).filter(Boolean).pop() || path }
function add(paths: string[]) { const current = new Set(inputs.value); inputs.value = [...inputs.value, ...paths.filter(path => path && !current.has(path))] }
async function pickFiles() { add(await invoke<string[]>('pick_audio_files') || []) }
async function pickFolder() {
  const folder = await invoke<string | null>('pick_input_folder')
  if (!folder) return
  inputScanning.value = true
  try {
    const result = await invoke<ScanResult>('scan_audio_paths_with_options', { paths: [folder], recursive: true, sortFiles: true })
    const before = inputs.value.length
    add(result.files || [])
    message.info(t(inputs.value.length > before ? 'tools.folderScanned' : 'tools.folderEmpty', { count: inputs.value.length - before }))
  } finally {
    inputScanning.value = false
  }
}
async function pickOutput() { const path = await invoke<string | null>('pick_output_folder'); if (path) outputDir.value = path }
async function run() {
  if (!valid.value) return void message.error(t('tools.trimParameterError'))
  const submitted = new Set(inputs.value)
  const result = await runtime.execute('trim', { inputs: [...submitted], inputDir: submitted.size ? [...submitted][0] : '', outputDir: outputDir.value, outputFormat: outputFormat.value, concurrency: concurrency.value, threshold: threshold.value, keepHead: keepHead.value, keepTail: keepTail.value, hopSize: hopSize.value, minRun: minRun.value, fadeIn: fadeIn.value, fadeOut: fadeOut.value })
  if (result?.operation !== 'trim') return
  const processed = new Set(result.processedInputs ?? result.trimmed.map((item: { sourcePath: string }) => item.sourcePath))
  if (processed.size) inputs.value = inputs.value.filter(path => !submitted.has(path) || !processed.has(path))
}
function seconds(value: number) { return `${value.toFixed(2)} s` }
const { dropZone: inputDropZone, dragging: inputDragging, scanning: inputScanning } = useAudioInputDrop({ disabled: () => state.value.anyBusy, accept: add })
</script>
<template><AudioToolPanel tool="trim" :status-title="t('tools.processingResult')" :status-hint="t('tools.trimHint')">
  <AudioToolHeader :icon="ContractOutline" :title="t('tools.trimTitle')" :description="t('tools.trimDescription')" />
  <div ref="inputDropZone" :class="{ 'audio-tool-drop--active': inputDragging }" :aria-busy="inputScanning" data-guide="tool-input" class="audio-tool-field">
    <div class="audio-tool-field-heading">
      <label>{{ t('tools.inputFiles') }}</label>
      <span style="display: inline-flex; align-items: center; gap: 10px">
        {{ t('tools.selectedCount', { count: inputs.length }) }}
        <n-button v-if="inputs.length > 0" text size="tiny" :disabled="state.anyBusy || inputScanning" @click="inputs = []">{{ t('tools.clearInputs') }}</n-button>
      </span>
    </div>
    <div class="audio-tool-picker-grid"><button class="audio-tool-picker" :disabled="state.anyBusy || inputScanning" @click="pickFiles"><n-icon :component="DocumentOutline" size="20" />{{ t('tools.chooseFiles') }}</button><button class="audio-tool-picker" :disabled="state.anyBusy || inputScanning" @click="pickFolder"><n-icon :component="FolderOpenOutline" size="20" />{{ t('tools.addInputFolder') }}</button></div><div v-if="inputs.length" class="audio-tool-files"><div v-for="path in inputs" :key="path"><span :title="path">{{ fileName(path) }}</span><button :disabled="state.anyBusy" @click="inputs = inputs.filter(item => item !== path)"><n-icon :component="CloseCircleOutline" /></button></div></div></div>
  <div class="audio-tool-field"><label>{{ t('tools.outputDirectory') }}</label><div class="audio-tool-path"><n-input :value="outputDir" readonly /><n-button secondary :disabled="state.anyBusy" @click="pickOutput"><template #icon><n-icon :component="FolderOpenOutline" /></template>{{ t('common.browse') }}</n-button></div></div>
  <div class="audio-tool-grid audio-tool-grid--three"><div class="audio-tool-field"><label>{{ t('tools.silenceThreshold') }}</label><n-input-number v-model:value="threshold" :min="-100" :max="0"><template #suffix>dB</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.trimKeepHead') }}</label><n-input-number v-model:value="keepHead" :min="0" :step="10"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.trimKeepTail') }}</label><n-input-number v-model:value="keepTail" :min="0" :step="10"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.analysisHop') }}</label><n-input-number v-model:value="hopSize" :min="1"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.trimMinRun') }}</label><n-input-number v-model:value="minRun" :min="0" :step="10"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.trimFadeIn') }}</label><n-input-number v-model:value="fadeIn" :min="0"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.trimFadeOut') }}</label><n-input-number v-model:value="fadeOut" :min="0"><template #suffix>ms</template></n-input-number></div><div class="audio-tool-field"><label>{{ t('tools.outputFormat') }}</label><n-select v-model:value="outputFormat" :options="formats" /></div>
    <div class="audio-tool-field">
      <label>{{ t('tools.concurrency') }}</label>
      <n-input-number v-model:value="concurrency" :min="1" :max="16" :step="1" />
      <small class="audio-tool-hint">{{ t('tools.concurrencyHint') }}</small>
    </div>
  </div>
  <n-alert v-if="!valid" type="error" :bordered="false">{{ t('tools.trimParameterError') }}</n-alert>
  <div class="audio-tool-actions"><n-button type="primary" :loading="state.busy" :disabled="state.anyBusy || inputScanning || !valid || !inputs.length || !outputDir" @click="run">{{ t('tools.trimStart') }}</n-button></div>
  <template #result="{ result }"><section v-if="result.operation === 'trim'" class="tool-result-stack"><div class="tool-result-grid"><div><span>{{ t('tools.sourceFiles') }}</span><strong>{{ result.sourceCount }}</strong></div><div><span>{{ t('tools.generatedClips') }}</span><strong>{{ result.trimmed.length }}</strong></div><div><span>{{ t('tools.keptDuration') }}</span><strong>{{ seconds(result.keptDuration) }}</strong></div></div><div class="tool-result-list"><div v-for="item in result.trimmed.slice(0, 8)" :key="item.outputPath"><strong>{{ fileName(item.outputPath) }}</strong><span>{{ seconds(item.start) }} – {{ seconds(item.end) }}</span></div><small v-if="result.trimmed.length > 8">+{{ result.trimmed.length - 8 }}</small></div><div v-if="result.skipped?.length" class="tool-result-list"><small>{{ t('tools.skippedCount', { count: result.skipped.length }) }}</small><div v-for="item in result.skipped" :key="item.path"><strong :title="item.path">{{ fileName(item.path) }}</strong></div></div><n-button v-if="result.outputDir" secondary size="small" @click="runtime.revealPath(result.outputDir)">{{ t('tools.openOutputLocation') }}</n-button></section></template>
</AudioToolPanel></template>

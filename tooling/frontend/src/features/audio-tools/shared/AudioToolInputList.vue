<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { CloseCircleOutline, FolderOutline } from '@vicons/ionicons5'
import type { InputFolders } from '../batchInputs'

defineProps<{ inputs: string[]; folders: InputFolders; disabled?: boolean }>()
defineEmits<{ remove: [path: string] }>()
const { t } = useI18n()

function fileName(path: string) { return path.split(/[\\/]/).filter(Boolean).pop() || path }
</script>
<template>
  <div v-if="inputs.length" class="audio-tool-files">
    <div v-for="path in inputs" :key="path">
      <template v-if="Object.hasOwn(folders, path)">
        <n-icon :component="FolderOutline" class="audio-tool-files__folder" />
        <span :title="path">{{ fileName(path) }}</span>
        <small class="audio-tool-files__count">{{ t('tools.folderFileCount', { count: folders[path] }) }}</small>
      </template>
      <span v-else :title="path">{{ fileName(path) }}</span>
      <button :title="t('tools.removeFile')" :disabled="disabled" @click="$emit('remove', path)"><n-icon :component="CloseCircleOutline" /></button>
    </div>
  </div>
</template>
<style>
.audio-tool-files__folder { flex: 0 0 auto; color: var(--primary-strong); }
.audio-tool-files__count { flex: 0 0 auto; color: var(--on-surface-muted); font-size: 11px; }
</style>

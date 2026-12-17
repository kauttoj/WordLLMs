<template>
  <CheckPointsPage
    v-if="showCheckpoints"
    :thread-id="threadId"
    :current-checkpoint-id="currentCheckpointId"
    @close="showCheckpoints = false"
    @select-thread="handleSelectThread"
  />
  <div
    v-show="!showCheckpoints"
    class="items-center relative flex h-full w-full flex-col justify-center bg-bg-secondary p-1"
  >
    <div class="relative flex h-full w-full flex-col gap-1 rounded-md">
      <!-- Header -->
      <div class="flex justify-between rounded-sm p-1">
        <div class="flex flex-1 items-center gap-2 text-accent">
          <img src="/logo.svg" alt="WordLLMs" class="h-[36px] w-auto" />
        </div>
        <div class="flex items-center gap-1 rounded-md border border-accent/10">
          <CustomButton
            :title="t('newChat')"
            :icon="Plus"
            text=""
            type="secondary"
            class="border-none p-1!"
            :icon-size="18"
            :disabled="loading"
            @click="startNewChat"
          />
          <CustomButton
            :title="t('settings')"
            :icon="Settings"
            text=""
            type="secondary"
            class="border-none p-1!"
            :icon-size="18"
            :disabled="loading"
            @click="settings"
          />
          <CustomButton
            :title="t('checkPoints')"
            :icon="History"
            text=""
            type="secondary"
            class="border-none p-1!"
            :icon-size="18"
            :disabled="loading"
            @click="checkPoints"
          />
        </div>
      </div>

      <!-- Read-Only Mode Banner -->
      <div
        v-if="readOnlyMode && mode !== 'ask'"
        class="flex items-center justify-center gap-1.5 rounded-md bg-amber-500/15 px-2 py-0.5 text-xs text-amber-700 dark:text-amber-400"
      >
        <Lock :size="12" />
        <span>{{ $t('readOnlyBanner') }}</span>
      </div>

      <!-- Quick Actions Bar -->
      <div class="flex w-full items-center justify-center gap-2 flex-wrap rounded-md">
        <CustomButton
          v-for="slot in enabledQuickActionSlots"
          :key="slot.id"
          :title="slot.name"
          text=""
          :icon="ICON_OPTIONS[slot.icon] || ICON_OPTIONS['Sparkle']"
          type="secondary"
          :icon-size="16"
          class="shrink-0! bg-surface! p-1.5!"
          :disabled="loading"
          @click="applyQuickActionSlot(slot)"
        />
        <SingleSelect
          v-model="activeSystemPromptId"
          :key-list="['', ...systemPromptPresets.map(p => p.id)]"
          :placeholder="t('selectSystemPrompt')"
          :display-value="activeSystemPromptDisplayName"
          title=""
          :fronticon="false"
          class="max-w-xs! flex-1! bg-surface! text-xs!"
          @change="onSystemPromptSelected"
        >
          <template #item="{ item }">
            {{ item === '' ? t('noSystemPrompt') : systemPromptPresets.find(p => p.id === item)?.name || item }}
          </template>
        </SingleSelect>
      </div>

      <!-- Chat Messages Container -->
      <div
        ref="messagesContainer"
        :style="{ height: messagesHeight + '%', minHeight: '100px', maxHeight: 'calc(100% - 180px)' }"
        class="flex flex-col gap-1 overflow-y-auto rounded-md border border-border-secondary bg-surface p-2 shadow-sm"
      >
        <div
          v-if="history.length === 0"
          class="flex h-full flex-col items-center justify-center gap-4 p-8 text-center text-accent"
        >
          <Sparkles :size="32" />
          <p class="font-semibold text-main">
            {{ $t('emptyTitle') }}
          </p>
          <p class="text-xs font-semibold text-secondary">
            {{ $t('emptySubtitle') }}
          </p>
        </div>

        <template v-for="(entry, gIdx) in groupedDisplayHistory" :key="'g-' + gIdx">
          <!-- Tool Call Group: consecutive tool calls rendered together -->
          <div v-if="entry.kind === 'tool-group'" class="flex flex-col items-start gap-1">
            <div v-if="shouldShowBotHeader(entry.items[0].displayIndex)" class="mb-1 flex items-center gap-2">
              <div
                class="flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold"
                :class="getBotStyles(getBotMetadata(entry.items[0].displayIndex)!.botType, getBotMetadata(entry.items[0].displayIndex)!.botName).header"
              >
                <span>{{ getBotMetadata(entry.items[0].displayIndex)!.emoji }}</span>
                <span>{{ getBotMetadata(entry.items[0].displayIndex)!.botName }}</span>
              </div>
              <span v-if="getBotMetadata(entry.items[0].displayIndex)!.roundNumber" class="text-xs text-secondary">
                Round {{ getBotMetadata(entry.items[0].displayIndex)!.roundNumber }}
              </span>
            </div>
            <div
              class="flex items-start gap-1"
              :class="settingForm.horizontalToolCalls ? 'flex-row flex-wrap' : 'flex-col'"
            >
              <div
                v-for="item in entry.items"
                :key="item.displayIndex"
                class="tool-call-bubble border"
                :class="
                  getBotMetadata(item.displayIndex)
                    ? getBotStyles(getBotMetadata(item.displayIndex)!.botType, getBotMetadata(item.displayIndex)!.botName).bubble
                    : 'border-border-secondary bg-bg-tertiary'
                "
              >
                <span class="tool-icon">🔧</span>
                <span class="tool-name">{{ item.msg.toolName }}</span>
              </div>
            </div>
          </div>

          <!-- Regular user/assistant messages -->
          <div
            v-else
            v-show="!(entry.msg instanceof AIMessage) || cleanMessageText(entry.msg).length > 0"
            class="group flex items-end gap-4 [.user]:flex-row-reverse"
            :class="{
              assistant: entry.msg instanceof AIMessage,
              user: entry.msg instanceof HumanMessage,
              'mt-2': entry.displayIndex > 0,
            }"
          >
            <div
              class="flex min-w-0 flex-1 flex-col gap-1 group-[.assistant]:items-start group-[.assistant]:text-left group-[.user]:items-end group-[.user]:text-left"
            >
              <!-- Bot header for multiagent messages (skip for decision-only messages) -->
              <template v-if="shouldShowBotHeader(entry.displayIndex)">
                <div class="mb-1 flex items-center gap-2">
                  <div
                    class="flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold"
                    :class="getBotStyles(getBotMetadata(entry.displayIndex)!.botType, getBotMetadata(entry.displayIndex)!.botName).header"
                  >
                    <span>{{ getBotMetadata(entry.displayIndex)!.emoji }}</span>
                    <span>{{ getBotMetadata(entry.displayIndex)!.botName }}</span>
                  </div>
                  <span v-if="getBotMetadata(entry.displayIndex)!.roundNumber" class="text-xs text-secondary">
                    Round {{ getBotMetadata(entry.displayIndex)!.roundNumber }}
                  </span>
                </div>
              </template>
              <!-- Message bubble (hidden during edit) -->
              <div
                v-if="!(entry.msg instanceof HumanMessage && editingMessageIndex === entry.displayIndex)"
                class="group max-w-[95%] rounded-md border p-1 text-sm leading-[1.4] wrap-break-word text-main/90 shadow-sm group-[.assistant]:text-left group-[.user]:bg-accent/10"
                :class="[
                  entry.msg instanceof AIMessage && !getBotMetadata(entry.displayIndex) ? 'group-[.assistant]:bg-bg-tertiary' : '',
                  entry.msg instanceof AIMessage ? '' : 'border-border-secondary',
                  entry.msg instanceof AIMessage && getBotMetadata(entry.displayIndex)
                    ? getBotStyles(getBotMetadata(entry.displayIndex)!.botType, getBotMetadata(entry.displayIndex)!.botName).bubble
                    : 'border-border-secondary',
                  settingForm.enableMarkdown ? 'markdown-body' : 'whitespace-pre-wrap',
                ]"
              >
                <template v-for="(segment, idx) in renderSegments(entry.msg)" :key="idx">
                  <template v-if="segment.type === 'text'">
                    <div v-if="settingForm.enableMarkdown" v-html="renderMarkdown(segment.text.trim())" />
                    <span v-else>{{ segment.text.trim() }}</span>
                  </template>
                  <details v-else class="mb-1 rounded-sm border border-border-secondary bg-bg-secondary">
                    <summary class="cursor-pointer list-none p-1 text-sm font-semibold text-secondary">
                      Thought process
                    </summary>
                    <pre class="m-0 p-1 text-xs wrap-break-word whitespace-pre-wrap text-secondary">{{
                      segment.text.trim()
                    }}</pre>
                  </details>
                </template>
              </div>
              <!-- Edit textarea (shown during edit) -->
              <textarea
                v-if="entry.msg instanceof HumanMessage && editingMessageIndex === entry.displayIndex"
                v-model="editText"
                :ref="(el: any) => { editTextareaEl = el as HTMLTextAreaElement | null }"
                class="w-full max-w-[95%] resize-none overflow-y-hidden rounded-md border border-accent/30 bg-bg-secondary p-1 text-sm text-main"
                @keydown.ctrl.enter="submitEdit"
                @input="(e) => resizeEditTextarea(e.target as HTMLTextAreaElement)"
              />
              <!-- Attachment indicators for user messages -->
              <div
                v-if="entry.msg instanceof HumanMessage && getMessageAttachments(entry.displayIndex)?.length"
                class="flex flex-wrap gap-1"
              >
                <div
                  v-for="(att, aidx) in getMessageAttachments(entry.displayIndex)"
                  :key="aidx"
                  class="flex items-center gap-1 rounded bg-accent/10 px-1.5 py-0.5 text-[10px] text-accent"
                >
                  <Paperclip :size="10" />
                  <span class="max-w-20 truncate">{{ att.filename }}</span>
                </div>
              </div>
              <!-- User message action buttons -->
              <div v-if="entry.msg instanceof HumanMessage" class="flex gap-1">
                <template v-if="editingMessageIndex === entry.displayIndex">
                  <CustomButton
                    :title="t('confirm')"
                    text=""
                    :icon="CheckCircle"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    @click="submitEdit"
                  />
                  <CustomButton
                    :title="t('cancel')"
                    text=""
                    :icon="X"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    @click="cancelEdit"
                  />
                </template>
                <template v-else>
                  <CustomButton
                    :title="t('edit')"
                    text=""
                    :icon="Pencil"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    :disabled="loading"
                    @click="startEdit(entry.displayIndex)"
                  />
                  <CustomButton
                    :title="t('fork')"
                    text=""
                    :icon="GitFork"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    :disabled="loading"
                    @click="forkFromMessage(entry.displayIndex)"
                  />
                  <CustomButton
                    v-if="isLastHumanMessage(entry.displayIndex)"
                    :title="t('retry')"
                    text=""
                    :icon="RotateCcw"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    :disabled="loading"
                    @click="retryLastMessage"
                  />
                  <CustomButton
                    :title="t('copyToClipboard')"
                    text=""
                    :icon="Copy"
                    type="secondary"
                    class="bg-surface! p-1.5! text-secondary!"
                    :icon-size="12"
                    @click="copyToClipboard(cleanMessageText(entry.msg))"
                  />
                </template>
              </div>
              <div v-if="entry.msg instanceof AIMessage" class="flex w-full max-w-[95%] items-center gap-1">
                <CustomButton
                  :title="t('replaceSelectedText')"
                  text=""
                  :icon="FileText"
                  type="secondary"
                  class="bg-surface! p-1.5! text-secondary!"
                  :icon-size="12"
                  @click="insertToDocument(cleanMessageText(entry.msg), 'replace')"
                />
                <CustomButton
                  :title="t('appendToSelection')"
                  text=""
                  :icon="Plus"
                  type="secondary"
                  class="bg-surface! p-1.5! text-secondary!"
                  :icon-size="12"
                  @click="insertToDocument(cleanMessageText(entry.msg), 'append')"
                />
                <CustomButton
                  :title="t('copyToClipboard')"
                  text=""
                  :icon="Copy"
                  type="secondary"
                  class="bg-surface! p-1.5! text-secondary!"
                  :icon-size="12"
                  @click="copyToClipboard(cleanMessageText(entry.msg))"
                />
                <!-- API cost of the full response (bottom-right, shown on the last bubble only) -->
                <span
                  v-if="getMessageCost(entry.displayIndex)"
                  class="ml-auto text-[11px] leading-none text-secondary/70"
                  :title="getMessageCost(entry.displayIndex)!.model + (getMessageCost(entry.displayIndex)!.estimated ? ' (estimated)' : '')"
                >
                  {{ formatCost(getMessageCost(entry.displayIndex)!) }}
                </span>
              </div>
            </div>
          </div>
        </template>
        <!-- Processing spinner -->
        <div v-if="loading" class="flex items-center gap-2 py-1 pl-1">
          <div class="h-4 w-4 animate-spin rounded-full border-2 border-accent border-t-white"></div>
          <span class="text-xs text-secondary">Processing... ({{ loadingTimeDisplay }}s)</span>
        </div>
      </div>
      <div class="text-right text-xs" :class="contextStatsWarning ? 'font-semibold text-red-500' : 'text-secondary'">{{ contextStatsDisplay }}</div>

      <!-- Draggable Separator -->
      <div
        class="separator-handle group relative z-10 flex h-2 w-full cursor-row-resize items-center justify-center"
        :class="{ 'separator-active': isDragging }"
        @mousedown="startDrag"
        @touchstart="startDrag"
      >
        <div class="h-1 w-12 rounded-full bg-border transition-colors group-hover:bg-accent"></div>
      </div>

      <!-- Input Area -->
      <div
        ref="inputAreaContainer"
        :style="{ height: 100 - messagesHeight + '%', minHeight: '80px' }"
        class="flex flex-col gap-1 overflow-hidden rounded-md"
      >
        <div class="flex items-center justify-between gap-2 overflow-hidden">
          <div class="flex shrink-0 gap-1 rounded-sm border border-border bg-surface p-0.5">
            <button
              class="cursor-po flex h-7 w-7 items-center justify-center rounded-md border-none text-secondary hover:bg-accent/30 hover:text-white! [.active]:text-accent"
              :class="{ active: mode === 'ask' }"
              title="Ask Mode"
              @click="mode = 'ask'"
            >
              <MessageSquare :size="14" />
            </button>
            <button
              class="cursor-po flex h-7 w-7 items-center justify-center rounded-md border-none text-secondary hover:bg-accent/30 hover:text-white! [.active]:text-accent"
              :class="{ active: mode === 'agent' }"
              title="Agent Mode"
              @click="mode = 'agent'"
            >
              <BotMessageSquare :size="17" />
            </button>
            <button
              class="cursor-po flex h-7 w-7 items-center justify-center rounded-md border-none text-secondary hover:bg-accent/30 hover:text-white! [.active]:text-accent"
              :class="{ active: mode === 'multiagent' }"
              title="MultiAgent Mode"
              @click="mode = 'multiagent'"
            >
              <Sparkles :size="16" />
            </button>
          </div>
          <div v-show="mode !== 'multiagent'" class="flex min-w-0 flex-1 gap-1 overflow-hidden">
            <select
              v-model="settingForm.api"
              class="h-7 max-w-full min-w-0 cursor-pointer rounded-md border border-border bg-surface p-1 text-xs text-secondary hover:border-accent focus:outline-none disabled:cursor-not-allowed disabled:bg-secondary"
            >
              <option v-for="item in settingPreset.api.optionObj" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <select
              v-show="shouldShowModelSelector"
              v-model="currentModelSelect"
              class="h-7 max-w-full min-w-0 cursor-pointer rounded-md border border-border bg-surface p-1 text-xs text-secondary hover:border-accent focus:outline-none"
            >
              <option v-for="item in currentModelOptions" :key="item" :value="item">
                {{ item }}
              </option>
            </select>
          </div>
          <div v-show="mode === 'multiagent'" class="flex min-w-0 flex-1 items-center gap-2 overflow-hidden text-xs">
            <label class="flex items-center gap-1 text-secondary">
              <span>Experts:</span>
              <select
                v-model="multiAgentExpertCount"
                class="h-7 min-w-0 cursor-pointer rounded-md border border-border bg-surface px-1 text-xs text-main hover:border-accent focus:outline-none"
              >
                <option v-for="n in availableExpertCounts" :key="n" :value="n">{{ n }}</option>
              </select>
            </label>
            <label class="flex items-center gap-1 text-secondary">
              <span>Mode:</span>
              <select
                v-model="multiAgentMode"
                class="h-7 min-w-0 cursor-pointer rounded-md border border-border bg-surface px-1 text-xs text-main hover:border-accent focus:outline-none"
              >
                <option value="parallel">Parallel</option>
                <option value="collaborative">Collaborative</option>
              </select>
            </label>
          </div>
        </div>
        <div v-if="incompleteResponse" class="flex items-center gap-2 rounded-md border border-warning/30 bg-warning/10 px-3 py-1.5 text-xs text-warning">
          <AlertTriangle :size="14" class="shrink-0" />
          <span class="flex-1">{{ $t('responseIncomplete') }}</span>
          <button
            class="shrink-0 cursor-pointer rounded border-none bg-warning/20 px-2 py-0.5 text-xs text-warning hover:bg-warning/30"
            @click="retryLastMessage"
          >
            <RotateCcw :size="12" class="mr-1 inline-block align-middle" />
            {{ $t('retry') }}
          </button>
          <button
            class="shrink-0 cursor-pointer rounded border-none bg-warning/20 px-2 py-0.5 text-xs text-warning hover:bg-warning/30"
            :title="$t('dismissIncompleteHint')"
            @click="incompleteResponse = false"
          >
            {{ $t('dismiss') }}
          </button>
        </div>
        <div
          class="flex min-w-12 flex-1 min-h-0 flex-col gap-1 rounded-md border border-border bg-surface p-2 focus-within:border-accent"
          @dragover="handleDragOver"
          @drop="handleDrop"
        >
          <input
            ref="fileInputRef"
            type="file"
            multiple
            class="hidden"
            accept=".txt,.md,.pdf,.docx,.pptx,.csv,.xlsx,.xls,.json,.xml,.yaml,.yml,.html,.htm,.epub,.py,.js,.ts,.tsx,.jsx,.css,.scss,.sql,.sh,.bat,.c,.cpp,.h,.hpp,.java,.go,.rs,.rb,.php,.toml,.ini,.log,.png,.jpg,.jpeg,.gif,.webp"
            @change="handleFileSelect"
          />
          <div v-if="pendingAttachments.length" class="flex flex-wrap gap-1">
            <div
              v-for="(att, idx) in pendingAttachments"
              :key="att.filename + idx"
              class="flex items-center gap-1 rounded bg-accent/10 px-1.5 py-0.5 text-[10px] text-accent"
            >
              <Paperclip :size="10" />
              <span class="max-w-20 truncate">{{ att.filename }}</span>
              <button
                class="flex h-3.5 w-3.5 items-center justify-center rounded-full border-none bg-transparent p-0 text-secondary hover:text-danger"
                @click="removeAttachment(idx)"
              >
                <X :size="10" />
              </button>
            </div>
          </div>
          <div class="flex flex-1 min-h-0 items-start gap-2">
            <textarea
              ref="inputTextarea"
              v-model="userInput"
              class="placeholder::text-secondary block flex-1 self-stretch resize-none overflow-y-auto border-none bg-transparent py-2 text-sm leading-[1.4] text-main outline-none placeholder:text-sm"
              :placeholder="
                mode === 'ask'
                  ? $t('askAnything')
                  : mode === 'multiagent'
                    ? $t('directTheMultiagent')
                    : $t('directTheAgent')
              "
              @keydown.enter.exact.prevent="sendMessage"
            />
            <button
              class="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-sm border-none bg-transparent text-secondary hover:text-accent"
              :title="$t('attachFiles')"
              @click="openFileSelector"
            >
              <Paperclip :size="16" />
            </button>
            <button
              v-if="loading"
              class="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-sm border-none bg-danger text-white"
              title="Stop"
              @click="stopGeneration"
            >
              <Square :size="18" />
            </button>
            <button
              v-else
              class="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-sm border-none bg-accent text-white disabled:cursor-not-allowed disabled:bg-accent/50"
              title="Send"
              :disabled="!userInput.trim() || incompleteResponse"
              @click="sendMessage"
            >
              <Send :size="18" />
            </button>
          </div>
        </div>
        <div class="flex items-center gap-3 px-1">
          <label class="flex h-3.5 w-3.5 flex-1 cursor-pointer items-center gap-1 text-xs text-secondary">
            <input v-model="useWordFormatting" type="checkbox" />
            <span>{{ $t('useWordFormattingLabel') }}</span>
          </label>
          <label class="flex h-3.5 w-3.5 flex-1 cursor-pointer items-center gap-1 text-xs text-secondary">
            <input v-model="useSelectedText" type="checkbox" :checked="useSelectedText" />
            <span>{{ $t('includeSelectionLabel') }}</span>
          </label>
          <label
            v-show="mode !== 'ask'"
            class="flex h-3.5 w-3.5 flex-1 cursor-pointer items-center gap-1 text-xs text-secondary"
          >
            <input v-model="readOnlyMode" type="checkbox" />
            <span>{{ $t('readOnlyLabel') }}</span>
          </label>
          <label
            v-show="mode === 'ask'"
            class="flex h-3.5 w-3.5 flex-1 cursor-pointer items-center gap-1 text-xs text-secondary"
          >
            <input v-model="includeDocument" type="checkbox" />
            <span>{{ $t('includeDocumentLabel') }}</span>
          </label>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts" setup>
import { AIMessage, HumanMessage, Message, SystemMessage } from '@langchain/core/messages'
import { useStorage } from '@vueuse/core'
import {
  AlertTriangle,
  BotMessageSquare,
  CheckCircle,
  Copy,
  FileText,
  GitFork,
  History,
  Lock,
  MessageSquare,
  Paperclip,
  Pencil,
  Plus,
  RotateCcw,
  Send,
  Settings,
  Sparkles,
  Square,
  X,
} from 'lucide-vue-next'
import { v4 as uuidv4 } from 'uuid'
import { computed, nextTick, onActivated, onBeforeMount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import {
  type BackendThread,
  type CostInfo,
  editConversationMessage,
  fetchContextStats,
  fetchThread,
  forkConversation,
  saveThreadToBackend,
  type SerializedMessage,
  truncateConversation,
  uploadAttachments,
} from '@/api/backend'
import { insertFormattedResult, insertResult } from '@/api/common'
import { activeStreams } from '@/api/profile'
import { fetchToolManifest, type ToolManifestEntry } from '@/api/toolManifest'
import { toFrontendName } from '@/api/toolNames'
import type { BotMetadata, MultiAgentConfig, MultiAgentExpertConfig } from '@/api/types'
import { getAgentResponse, getChatResponse, getMultiAgentResponse } from '@/api/union'
import CustomButton from '@/components/CustomButton.vue'
import SingleSelect from '@/components/SingleSelect.vue'
import CheckPointsPage from '@/pages/checkPointsPage.vue'
import { checkAuth } from '@/utils/common'
import {
  getQuickActionSlots,
  getSystemPromptPresets,
  ICON_OPTIONS,
  type QuickActionSlot,
  type SystemPromptPreset,
} from '@/utils/constant'
import { getDocumentThreadId, setDocumentThreadId } from '@/utils/documentSettings'
import { localStorageKey } from '@/utils/enum'
import { GeneralToolName } from '@/utils/generalTools'
import { renderMarkdown } from '@/utils/markdown'
import { message as messageUtil } from '@/utils/message'
import { ToolCallMessage } from '@/utils/messageTypes'
import useSettingForm from '@/utils/settingForm'
import { settingPreset } from '@/utils/settingPreset'
import { getCleanSelectedText, wordToolExecutors, WordToolName } from '@/utils/wordTools'

defineOptions({ name: 'Home' })

const router = useRouter()
const { t } = useI18n()

const settingForm = useSettingForm()

// Quick action slots (configurable buttons)
const quickActionSlots = ref<QuickActionSlot[]>(getQuickActionSlots())
const enabledQuickActionSlots = computed(() => quickActionSlots.value.filter(s => s.enabled && s.name.trim()))

// System prompt presets (persistent behavioral instructions)
const systemPromptPresets = ref<SystemPromptPreset[]>(getSystemPromptPresets())
const activeSystemPromptId = ref<string>(localStorage.getItem('activeSystemPromptId') || '')
const additionalSystemPrompt = ref<string>('')

const activeSystemPromptDisplayName = computed(() => {
  if (!activeSystemPromptId.value) return ''
  return systemPromptPresets.value.find(p => p.id === activeSystemPromptId.value)?.name || ''
})


const allWordToolNames = Object.keys(wordToolExecutors) as WordToolName[]

const allGeneralToolNames: GeneralToolName[] = ['webSearch', 'fetchWebContent', 'getCurrentDate', 'calculateMath']

// Tool state
const enabledWordTools = ref<WordToolName[]>(loadEnabledWordTools())
const enabledGeneralTools = ref<GeneralToolName[]>(loadEnabledGeneralTools())
const enabledMcpTools = ref<string[]>(loadEnabledMcpTools())

function loadEnabledWordTools(): WordToolName[] {
  const stored = localStorage.getItem('enabledWordTools')
  if (stored) {
    try {
      const parsed = JSON.parse(stored)
      return parsed.filter((name: string) => allWordToolNames.includes(name as WordToolName))
    } catch {
      return [...allWordToolNames]
    }
  }
  return [...allWordToolNames]
}

function loadEnabledGeneralTools(): GeneralToolName[] {
  const stored = localStorage.getItem('enabledGeneralTools')
  if (stored) {
    try {
      const parsed = JSON.parse(stored)
      return parsed.filter((name: string) => allGeneralToolNames.includes(name as GeneralToolName))
    } catch {
      return [...allGeneralToolNames]
    }
  }
  return [...allGeneralToolNames]
}

function loadEnabledMcpTools(): string[] {
  const stored = localStorage.getItem('enabledMcpTools')
  if (!stored) return []
  try {
    const parsed = JSON.parse(stored)
    // Corrupt/legacy shapes must not poison every subsequent request.
    if (!Array.isArray(parsed)) return []
    return parsed.filter((name: unknown): name is string => typeof name === 'string' && name.length > 0)
  } catch {
    return []
  }
}

// Reload settings when returning from Settings (keep-alive reactivation)
onActivated(() => {
  enabledWordTools.value = loadEnabledWordTools()
  enabledGeneralTools.value = loadEnabledGeneralTools()
  enabledMcpTools.value = loadEnabledMcpTools()
  quickActionSlots.value = getQuickActionSlots()
  systemPromptPresets.value = getSystemPromptPresets()
  resolveActiveSystemPrompt()
  multiAgentConfig.value = loadMultiAgentConfig()
  // Retry a manifest fetch that failed earlier (e.g. backend not yet up at
  // first mount). This page is kept alive, so onMounted never fires again.
  if (!toolManifest.value) void loadToolManifest()
})

// Tool manifest (fetched once, cached in api/toolManifest.ts and shared with
// SettingsPage). Stays null if the fetch fails — never falls back to a
// default list, since that would silently defeat read-only mode below.
const toolManifest = ref<ToolManifestEntry[] | null>(null)

let manifestInFlight = false

async function loadToolManifest(): Promise<void> {
  // onActivated also fires on the initial mount, so guard against a duplicate
  // concurrent fetch (and a duplicate error toast) on first load.
  if (manifestInFlight) return
  manifestInFlight = true
  try {
    toolManifest.value = await fetchToolManifest()
  } catch (error) {
    console.error('[HomePage] Failed to load tool manifest:', error)
    messageUtil.error(String(error))
  } finally {
    manifestInFlight = false
  }
}

onMounted(loadToolManifest)

function getActiveWordToolNames(): WordToolName[] {
  if (!readOnlyMode.value) return enabledWordTools.value
  if (!toolManifest.value) {
    throw new Error('Tool manifest unavailable — cannot apply read-only mode safely. Check the backend connection.')
  }
  const writeNames = new Set(
    toolManifest.value.filter(t => t.category === 'write').map(t => toFrontendName(t.name)),
  )
  return enabledWordTools.value.filter(n => !writeNames.has(n))
}

function resolveActiveSystemPrompt() {
  if (!activeSystemPromptId.value) {
    additionalSystemPrompt.value = ''
    return
  }
  const preset = systemPromptPresets.value.find(p => p.id === activeSystemPromptId.value)
  if (preset) {
    additionalSystemPrompt.value = preset.systemPrompt
  } else {
    // Preset was deleted — clear selection
    activeSystemPromptId.value = ''
    additionalSystemPrompt.value = ''
    localStorage.removeItem('activeSystemPromptId')
  }
}

function onSystemPromptSelected() {
  if (activeSystemPromptId.value) {
    localStorage.setItem('activeSystemPromptId', activeSystemPromptId.value)
  } else {
    localStorage.removeItem('activeSystemPromptId')
  }
  resolveActiveSystemPrompt()
}

async function applyQuickActionSlot(slot: QuickActionSlot) {
  const lang = settingForm.value.replyLanguage
  userInput.value = slot.userPrompt.replace(/\$\{language\}/g, lang)
  await nextTick()
  adjustTextareaHeight()
  inputTextarea.value?.focus()
}

// Chat state
const mode = useStorage(localStorageKey.chatMode, 'ask' as 'ask' | 'agent' | 'multiagent')
const history = ref<Message[]>([])
const messageMetadata = new Map<number, BotMetadata>() // Bot metadata for multiagent display
const messageAttachmentsMap = new Map<number, { id: string; filename: string }[]>() // Attachment refs per message — {id, filename} only; content lives server-side
const messageCostMap = ref<Record<number, CostInfo>>({}) // API cost per response, keyed by last-bubble index
const messageTurnMap = ref<Record<number, number>>({}) // Backend ConversationStore turn per user message, keyed by history index — authoritative for edit/fork/retry
const currentBotMessageIndex = ref<number | null>(null) // Track current bot message being streamed
const userInput = ref('')
const loading = ref(false)
const loadingElapsed = ref(0)
let loadingTimer: ReturnType<typeof setInterval> | null = null
const messagesContainer = ref<HTMLElement>()
const inputTextarea = ref<HTMLTextAreaElement>()
const inputAreaContainer = ref<HTMLDivElement>()
const abortController = ref<AbortController | null>(null)
// Scoped to the open Word document itself (Office.context.document.settings), not
// localStorage — separate document windows share one localStorage origin, so a
// localStorage-backed pointer would leak the active conversation between documents.
const threadId = ref(getDocumentThreadId() ?? uuidv4())
const editingMessageIndex = ref<number | null>(null)
const editText = ref('')
let editTextareaEl: HTMLTextAreaElement | null = null
const showCheckpoints = ref(false)
// LangGraph checkpoint persistence has been removed alongside browser-mode.
// Thread restoration now uses the backend /api/threads endpoints.
const currentCheckpointId = ref<string>('')

// Context size tracking
const contextStats = ref({ chars: 0, tokens: 0 })
const liveCharsDelta = ref(0)
const currentTokenEstimate = computed(() => {
  let { tokens } = contextStats.value
  if (loading.value && liveCharsDelta.value > 0) {
    tokens += Math.round(liveCharsDelta.value / 4)
  }
  return tokens
})
const contextStatsDisplay = computed(() => {
  const fmt = (n: number) => (n < 1000 ? '<1k' : Math.round(n / 1000) + 'k')
  let { chars } = contextStats.value
  if (loading.value && liveCharsDelta.value > 0) {
    chars += liveCharsDelta.value
  }
  const tokens = currentTokenEstimate.value
  const charsStr = fmt(chars)
  const tokensStr = fmt(tokens)
  return `${charsStr} / ${tokensStr === '<1k' ? tokensStr : '~' + tokensStr}`
})
const contextStatsWarning = computed(() => {
  const provider = mode.value === 'multiagent'
    ? (multiAgentConfig.value?.overseer.provider ?? settingForm.value.api)
    : settingForm.value.api
  const providerPrefix = provider
  const maxKey = `${providerPrefix}MaxContextTokens` as keyof typeof settingForm.value
  const max = Number(settingForm.value[maxKey]) || 128000
  return currentTokenEstimate.value > max * 0.7
})
async function refreshContextStats() {
  try {
    contextStats.value = await fetchContextStats(threadId.value)
    liveCharsDelta.value = 0
  } catch {
    /* counter is informational — don't disrupt the user */
  }
}

// Attachment state
const MAX_TOTAL_ATTACHMENT_BYTES = 150 * 1024 * 1024 // 150 MB
// A pending attachment is either a freshly picked file awaiting upload ({filename, data})
// or an already-uploaded server-side ref ({filename, id}) — the latter is what Fork restores.
type PendingAttachment = { filename: string; data: string } | { filename: string; id: string }
const pendingAttachments = ref<PendingAttachment[]>([])
const fileInputRef = ref<HTMLInputElement>()

function openFileSelector() {
  fileInputRef.value?.click()
}

async function handleFileSelect(event: Event) {
  const input = event.target as HTMLInputElement
  if (!input.files?.length) return
  await addFiles(Array.from(input.files))
  input.value = '' // Reset so same file can be re-selected
}

async function addFiles(files: File[]) {
  for (const file of files) {
    const currentTotal = pendingAttachments.value.reduce(
      (sum, a) => sum + ('data' in a ? Math.ceil(a.data.length * 0.75) : 0),
      0,
    )
    if (currentTotal + file.size > MAX_TOTAL_ATTACHMENT_BYTES) {
      messageUtil.error(t('filesTooLarge'))
      return
    }
    const data = await fileToBase64(file)
    pendingAttachments.value.push({ filename: file.name, data })
  }
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = reader.result as string
      resolve(result.split(',')[1]) // Strip "data:type;base64," prefix
    }
    reader.onerror = reject
    reader.readAsDataURL(file)
  })
}

function removeAttachment(index: number) {
  pendingAttachments.value.splice(index, 1)
}

function handleDragOver(e: DragEvent) {
  e.preventDefault()
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
}

async function handleDrop(e: DragEvent) {
  e.preventDefault()
  const files = e.dataTransfer?.files
  if (files?.length) {
    await addFiles(Array.from(files))
  }
}

// MultiAgent state
const multiAgentExpertCount = useStorage('multiAgentExpertCount', 2)

// Load multiagent configuration from localStorage
const loadMultiAgentConfig = (): MultiAgentConfig | null => {
  const stored = localStorage.getItem('multiAgentConfig')
  if (stored) {
    try {
      const parsed = JSON.parse(stored) as MultiAgentConfig
      // Migrate: ensure operatingMode exists
      if (!parsed.operatingMode) {
        parsed.operatingMode = 'combined'
      }
      // Migrate: ensure exactly 4 expert slots
      while (parsed.experts.length < 4) {
        const idx = parsed.experts.length + 1
        parsed.experts.push({
          id: `expert_${idx}`,
          name: `Expert_${idx}`,
          provider: 'openai',
          model: '',
        })
      }
      return parsed
    } catch {
      return null
    }
  }
  return null
}

const multiAgentConfig = ref<MultiAgentConfig | null>(loadMultiAgentConfig())

// Mode stored in multiAgentConfig (single source of truth)
const multiAgentMode = computed({
  get: () => multiAgentConfig.value?.mode ?? 'parallel',
  set: (val: 'parallel' | 'collaborative') => {
    if (multiAgentConfig.value) {
      multiAgentConfig.value.mode = val
      localStorage.setItem('multiAgentConfig', JSON.stringify(multiAgentConfig.value))
    }
  },
})

const availableExpertCounts = computed(() => {
  const max = multiAgentConfig.value?.experts.filter(e => e.model?.trim()).length ?? 2
  const counts = []
  for (let i = 2; i <= Math.max(2, max); i++) counts.push(i)
  return counts
})

// Speaker color palette for multi-agent responses
const SPEAKER_COLORS: Record<string, string> = {
  Expert_1: '#3B82F6', // Blue
  Expert_2: '#10B981', // Green
  Expert_3: '#F59E0B', // Amber
  Expert_4: '#EF4444', // Red
  Expert_5: '#8B5CF6', // Purple
  Synthesizer: '#6366F1', // Indigo
  Collaborator: '#EC4899', // Pink
  Overseer: '#14B8A6', // Teal
  'Final Answer': '#6366F1', // Indigo
}

function getSpeakerColor(speaker: string | undefined): string {
  if (!speaker) return '#6B7280' // Default gray
  return SPEAKER_COLORS[speaker] || '#6B7280'
}

// Agent state - tracks which message should receive the response
const agentResponseMessageIndex = ref<number | null>(null)

// Resizable separator state
const messagesHeight = useStorage('messagesContainerHeight', 60) // Percentage
const isDragging = ref(false)
const startY = ref(0)
const startHeight = ref(0)

// Settings
const useWordFormatting = useStorage(localStorageKey.useWordFormatting, true)
const useSelectedText = useStorage(localStorageKey.useSelectedText, true)
const readOnlyMode = useStorage('readOnlyMode', false)
const includeDocument = useStorage(localStorageKey.includeDocument, false)
const insertType = ref<insertTypes>('replace')

const errorIssue = ref<boolean | string | null>(false)
const incompleteResponse = ref(false)

const displayHistory = computed(() => {
  return history.value.filter(msg => !(msg instanceof SystemMessage))
})

type DisplayEntry =
  | { kind: 'message'; msg: Message; displayIndex: number }
  | { kind: 'tool-group'; items: { msg: ToolCallMessage; displayIndex: number }[] }

const groupedDisplayHistory = computed((): DisplayEntry[] => {
  const result: DisplayEntry[] = []
  const items = displayHistory.value
  let i = 0
  while (i < items.length) {
    if (items[i] instanceof ToolCallMessage) {
      const group: DisplayEntry & { kind: 'tool-group' } = {
        kind: 'tool-group',
        items: [{ msg: items[i] as ToolCallMessage, displayIndex: i }],
      }
      i++
      while (i < items.length && items[i] instanceof ToolCallMessage) {
        if (shouldShowBotHeader(i)) break // different bot boundary
        group.items.push({ msg: items[i] as ToolCallMessage, displayIndex: i })
        i++
      }
      result.push(group)
    } else {
      result.push({ kind: 'message', msg: items[i], displayIndex: i })
      i++
    }
  }
  return result
})

watch(loading, isLoading => {
  if (isLoading) {
    scrollToBottom()
    loadingElapsed.value = 0
    loadingTimer = setInterval(() => loadingElapsed.value++, 1000)
  } else {
    if (loadingTimer) {
      clearInterval(loadingTimer)
      loadingTimer = null
    }
  }
})


const loadingTimeDisplay = computed(() => {
  const m = Math.floor(loadingElapsed.value / 60)
  const s = loadingElapsed.value % 60
  return m > 0 ? `${m}:${s.toString().padStart(2, '0')}` : `${s}`
})

// (Quick actions are now driven by enabledQuickActionSlots computed property)

// Custom models are read from the shared reactive settingForm singleton (key
// `${provider}CustomModels`), so additions/removals made in Settings appear here
// immediately without a restart. Legacy single-model keys are migrated once at
// startup by initializeSettings() in utils/settingForm.ts.
const currentModelOptions = computed(() => {
  let presetOptions: string[] = []
  let customModels: string[] = []

  switch (settingForm.value.api) {
    case 'openai':
      presetOptions = settingPreset.openaiModelSelect.optionList || []
      customModels = settingForm.value.openaiCustomModels as string[]
      break
    case 'anthropic':
      presetOptions = settingPreset.anthropicModelSelect.optionList || []
      customModels = settingForm.value.anthropicCustomModels as string[]
      break
    case 'gemini':
      presetOptions = settingPreset.geminiModelSelect.optionList || []
      customModels = settingForm.value.geminiCustomModels as string[]
      break
    case 'ollama':
      presetOptions = settingPreset.ollamaModelSelect.optionList || []
      customModels = settingForm.value.ollamaCustomModels as string[]
      break
    case 'groq':
      presetOptions = settingPreset.groqModelSelect.optionList || []
      customModels = settingForm.value.groqCustomModels as string[]
      break
    case 'azure':
      presetOptions = settingPreset.azureModelSelect.optionList || []
      customModels = settingForm.value.azureCustomModels as string[]
      break
    case 'lmstudio':
      customModels = settingForm.value.lmstudioCustomModels as string[]
      break
    case 'togetherai':
      presetOptions = settingPreset.togetheraiModelSelect.optionList || []
      customModels = settingForm.value.togetheraiCustomModels as string[]
      break
    default:
      return []
  }

  return [...presetOptions, ...(customModels ?? [])]
})

const shouldShowModelSelector = computed(() => {
  const isMultiagent = mode.value === 'multiagent'
  const hasOptions = currentModelOptions.value && currentModelOptions.value.length > 0
  console.log('[HomePage] Model selector visibility check:', {
    mode: mode.value,
    isMultiagent,
    hasOptions,
    shouldShow: !isMultiagent && hasOptions,
  })
  return !isMultiagent && hasOptions
})

const currentModelSelect = computed({
  get() {
    switch (settingForm.value.api) {
      case 'openai':
        return settingForm.value.openaiModelSelect
      case 'anthropic':
        return settingForm.value.anthropicModelSelect
      case 'gemini':
        return settingForm.value.geminiModelSelect
      case 'ollama':
        return settingForm.value.ollamaModelSelect
      case 'groq':
        return settingForm.value.groqModelSelect
      case 'azure':
        return settingForm.value.azureModelSelect
      case 'lmstudio':
        return settingForm.value.lmstudioModelSelect
      case 'togetherai':
        return settingForm.value.togetheraiModelSelect
      default:
        return ''
    }
  },
  set(value) {
    switch (settingForm.value.api) {
      case 'openai':
        settingForm.value.openaiModelSelect = value
        localStorage.setItem(localStorageKey.model, value)
        break
      case 'anthropic':
        settingForm.value.anthropicModelSelect = value
        localStorage.setItem(localStorageKey.anthropicModel, value)
        break
      case 'gemini':
        settingForm.value.geminiModelSelect = value
        localStorage.setItem(localStorageKey.geminiModel, value)
        break
      case 'ollama':
        settingForm.value.ollamaModelSelect = value
        localStorage.setItem(localStorageKey.ollamaModel, value)
        break
      case 'groq':
        settingForm.value.groqModelSelect = value
        localStorage.setItem(localStorageKey.groqModel, value)
        break
      case 'azure':
        settingForm.value.azureModelSelect = value
        localStorage.setItem(localStorageKey.azureModel, value)
        break
      case 'lmstudio':
        settingForm.value.lmstudioModelSelect = value
        localStorage.setItem(localStorageKey.lmstudioModel, value)
        break
      case 'togetherai':
        settingForm.value.togetheraiModelSelect = value
        localStorage.setItem(localStorageKey.togetheraiModel, value)
        break
    }
  },
})

function settings() {
  // FIXME: 使用路由方式会改变当前的threadID,进而重置页面
  router.push('/settings')
}

function checkPoints() {
  showCheckpoints.value = true
}

async function startNewChat() {
  if (loading.value) {
    stopGeneration()
  }
  userInput.value = ''
  history.value = []
  messageMetadata.clear()
  messageAttachmentsMap.clear()
  messageCostMap.value = {}
  messageTurnMap.value = {}
  currentBotMessageIndex.value = null
  agentResponseMessageIndex.value = null
  threadId.value = uuidv4()
  void setDocumentThreadId(threadId.value)
  incompleteResponse.value = false
  contextStats.value = { chars: 0, tokens: 0 }
  liveCharsDelta.value = 0

  console.log('[HomePage] New chat started, thread:', threadId.value)

  await nextTick()
  adjustTextareaHeight()
}

function stopGeneration() {
  if (abortController.value) {
    abortController.value.abort()
    abortController.value = null
  }
  loading.value = false
}

function adjustTextareaHeight() {}

async function scrollToBottom() {
  await nextTick()
  if (messagesContainer.value) {
    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
  }
}

// Resizable separator drag handlers
function startDrag(e: MouseEvent | TouchEvent) {
  isDragging.value = true
  const clientY = 'touches' in e ? e.touches[0].clientY : e.clientY
  startY.value = clientY
  startHeight.value = messagesHeight.value

  // Add event listeners
  if ('touches' in e) {
    document.addEventListener('touchmove', onDrag)
    document.addEventListener('touchend', stopDrag)
  } else {
    document.addEventListener('mousemove', onDrag)
    document.addEventListener('mouseup', stopDrag)
  }

  // Prevent text selection during drag
  e.preventDefault()
}

function onDrag(e: MouseEvent | TouchEvent) {
  if (!isDragging.value) return

  const clientY = 'touches' in e ? e.touches[0].clientY : e.clientY
  const container = messagesContainer.value?.$el || messagesContainer.value
  if (!container) return

  // Get container dimensions
  const containerRect = container.parentElement?.getBoundingClientRect()
  if (!containerRect) return

  // Calculate delta and new height percentage
  const deltaY = clientY - startY.value
  const deltaPercent = (deltaY / containerRect.height) * 100
  const newHeight = startHeight.value + deltaPercent

  // Apply constraints (min 15%, max 85%)
  messagesHeight.value = Math.max(15, Math.min(85, newHeight))
}

function stopDrag() {
  isDragging.value = false

  // Remove event listeners
  document.removeEventListener('mousemove', onDrag)
  document.removeEventListener('mouseup', stopDrag)
  document.removeEventListener('touchmove', onDrag)
  document.removeEventListener('touchend', stopDrag)
}

/**
 * Put a failed send's text and attachments back into the composer. A send must
 * never destroy what the user typed — whatever the failure was (backend down,
 * unusable MCP tool, bad config), the message has to remain sendable.
 *
 * Attachments are restored as refs only: they were already uploaded, so no
 * re-upload happens. Skipped if the user started typing something new in the
 * meantime — their newer text wins.
 */
async function restoreDraft(text: string, attachments: { id: string; filename: string }[]) {
  if (!text || userInput.value.trim()) return
  userInput.value = text
  if (attachments.length > 0 && pendingAttachments.value.length === 0) {
    pendingAttachments.value = attachments.map(a => ({ id: a.id, filename: a.filename }))
  }
  await nextTick()
  adjustTextareaHeight()
}

async function sendMessage() {
  if (!userInput.value.trim() || loading.value || incompleteResponse.value) return
  if (!checkApiKey()) return

  // Enter processing mode immediately on click, before any await — otherwise
  // a slow attachment upload leaves the user with no visual feedback and they
  // may press Send again.
  loading.value = true
  abortController.value = new AbortController()

  // Kept outside the try so the catch block can put the draft back.
  let messageAttachments: { id: string; filename: string }[] = []
  let draftText = ''
  const historyLenBeforeSend = history.value.length

  try {
    // Upload any not-yet-uploaded attachments first — base64 crosses the wire
    // exactly once, here. Everything downstream (map, thread records, request
    // bodies) only ever carries {id, filename}. On failure: abort the send and
    // keep the typed message + pending attachments intact so the user can retry.
    if (pendingAttachments.value.length > 0) {
      try {
        const toUpload = pendingAttachments.value.filter((a): a is { filename: string; data: string } => 'data' in a)
        const uploaded = toUpload.length > 0
          ? await uploadAttachments(threadId.value, toUpload.map(a => ({ filename: a.filename, data: a.data })))
          : []
        const uploadedQueue = [...uploaded]
        messageAttachments = pendingAttachments.value.map(a => {
          if ('data' in a) {
            const ref = uploadedQueue.shift()!
            return { id: ref.id, filename: ref.filename }
          }
          return { id: a.id, filename: a.filename }
        })
      } catch (error: any) {
        messageUtil.error(t('attachmentUploadFailed', { error: error.message || String(error) }))
        return
      }
    }

    // User hit Stop while attachments were still uploading — bail out cleanly.
    if (!loading.value) return

    const userMessage = userInput.value.trim()
    draftText = userMessage
    userInput.value = ''
    pendingAttachments.value = []

    await nextTick()
    adjustTextareaHeight()

    // Get selected text from Word (clean: tracked-change deletions stripped)
    let selectedText = ''
    if (useSelectedText.value) {
      try {
        selectedText = await getCleanSelectedText()
      } catch (error) {
        console.warn('Could not read selection:', error)
      }
    }

    // Add user message
    const fullMessage = new HumanMessage(
      selectedText ? `${userMessage}\n\n[Selected text: "${selectedText}"]` : userMessage,
    )

    // Track attachment refs for this user message (will be at current history length after processChat pushes it)
    if (messageAttachments.length > 0) {
      const userMsgIndex = history.value.length // processChat will push user msg at this index
      messageAttachmentsMap.set(userMsgIndex, messageAttachments)
    }

    scrollToBottom()

    const ok = await processChat(
      fullMessage,
      undefined,
      messageAttachments.length ? messageAttachments : undefined,
    )
    // The turn failed and the user bubble was rolled back (nothing reached the
    // backend) — put the draft back so the user never loses what they typed.
    // If the bubble survived, the turn did reach the backend and Retry is the
    // correct affordance; restoring here would duplicate the message.
    if (!ok && history.value.length <= historyLenBeforeSend) {
      await restoreDraft(draftText, messageAttachments)
    }
  } catch (error: any) {
    if (error.name === 'AbortError') {
      // Stopped before anything was stored: the bubble goes away, so the text
      // has to come back to the composer rather than vanish entirely.
      if (rollbackUnstoredUserMessage()) {
        await restoreDraft(draftText, messageAttachments)
      }
      messageUtil.info(t('generationStop'))
      await saveConversationToThread()
      refreshContextStats()
    } else {
      console.error(error)
      messageUtil.error(t('failedToResponse'))
      if (!rollbackUnstoredUserMessage()) {
        incompleteResponse.value = true
      } else {
        await restoreDraft(draftText, messageAttachments)
      }
      await saveConversationToThread()
    }
  } finally {
    loading.value = false
    abortController.value = null
    liveCharsDelta.value = 0
  }
}

/**
 * Runs one turn. Returns false when the turn failed, so the caller can decide
 * whether to put the user's draft back in the composer (see sendMessage).
 */
async function processChat(
  userMessage: HumanMessage,
  systemMessage?: string,
  attachments?: { id: string; filename: string }[],
): Promise<boolean> {
  const settings = settingForm.value
  const { replyLanguage: lang, api: provider } = settings

  const isAgentMode = mode.value === 'agent'
  const isMultiAgentMode = mode.value === 'multiagent'

  // Reset streaming index trackers for new request
  agentResponseMessageIndex.value = null
  currentBotMessageIndex.value = null

  // Seed live token estimate with user message length
  const userMsgLength = getMessageText(userMessage).length
  liveCharsDelta.value = userMsgLength

  // Add user message to GUI history (display-only — backend manages its own history)
  history.value.push(userMessage)
  const userMsgIndex = history.value.length - 1

  // All modes: send only the new user message (+ system message if custom prompt).
  // Backend ConversationStore handles cross-mode consigliere history.
  let finalMessages: any[]
  let languageParam: string | undefined

  if (systemMessage) {
    finalMessages = [new SystemMessage(systemMessage), userMessage]
    languageParam = undefined // Don't send language, backend uses custom prompt
  } else {
    finalMessages = [userMessage]
    languageParam = lang // Backend will generate prompt for this language
  }
  // Build provider configuration
  const providerConfigs: Record<string, any> = {
    openai: {
      provider: 'openai',
      config: {
        apiKey: settings.openaiAPIKey,
        baseURL: settings.openaiBasePath,
        dangerouslyAllowBrowser: true,
      },
      maxContextTokens: settings.openaiMaxContextTokens,
      temperature: settings.openaiTemperature,
      reasoningEffort: settings.openaiReasoningEffort,
      model: settings.openaiModelSelect,
    },
    anthropic: {
      provider: 'anthropic',
      anthropicAPIKey: settings.anthropicAPIKey,
      anthropicModel: settings.anthropicModelSelect,
      temperature: settings.anthropicTemperature,
      reasoningEffort: settings.anthropicReasoningEffort,
      maxContextTokens: settings.anthropicMaxContextTokens,
    },
    groq: {
      provider: 'groq',
      groqAPIKey: settings.groqAPIKey,
      groqModel: settings.groqModelSelect,
      maxContextTokens: settings.groqMaxContextTokens,
      temperature: settings.groqTemperature,
    },
    azure: {
      provider: 'azure',
      azureAPIKey: settings.azureAPIKey,
      azureAPIEndpoint: settings.azureAPIEndpoint,
      azureDeploymentName: settings.azureModelSelect,
      azureAPIVersion: settings.azureAPIVersion,
      maxContextTokens: settings.azureMaxContextTokens,
      temperature: settings.azureTemperature,
      reasoningEffort: settings.azureReasoningEffort,
    },
    gemini: {
      provider: 'gemini',
      geminiAPIKey: settings.geminiAPIKey,
      maxContextTokens: settings.geminiMaxContextTokens,
      temperature: settings.geminiTemperature,
      reasoningEffort: settings.geminiReasoningEffort,
      geminiModel: settings.geminiModelSelect,
    },
    ollama: {
      provider: 'ollama',
      ollamaEndpoint: settings.ollamaEndpoint,
      ollamaModel: settings.ollamaModelSelect,
      temperature: settings.ollamaTemperature,
      maxContextTokens: settings.ollamaMaxContextTokens,
    },
    lmstudio: {
      provider: 'lmstudio',
      lmstudioEndpoint: settings.lmstudioEndpoint,
      lmstudioFilterThinking: settings.lmstudioFilterThinking,
      lmstudioModel: (settings.lmstudioModelSelect as string) || undefined,
      temperature: settings.lmstudioTemperature,
      maxContextTokens: settings.lmstudioMaxContextTokens,
    },
    togetherai: {
      provider: 'togetherai',
      togetheraiAPIKey: settings.togetheraiAPIKey,
      togetheraiModel: settings.togetheraiModelSelect,
      temperature: settings.togetheraiTemperature,
      reasoningEffort: settings.togetheraiReasoningEffort,
      maxContextTokens: settings.togetheraiMaxContextTokens,
    },
  }

  const currentConfig = providerConfigs[provider]
  if (!currentConfig) {
    messageUtil.error(t('notSupportedProvider'))
    history.value.pop() // Remove the user message we just added
    return false
  }

  // Validate that a model is selected (lmstudio auto-detects its model)
  if (!currentModelSelect.value && provider !== 'lmstudio') {
    messageUtil.error('No model selected. Please select a model in Settings.')
    loading.value = false
    history.value.pop() // Remove the user message we just added
    return false
  }

  // For agent mode, don't create response message yet (tool calls come first)
  // For multiagent mode, callbacks create their own messages
  // For ask mode, create empty message now (response writes into it)
  if (!isAgentMode && !isMultiAgentMode) {
    history.value.push(new AIMessage(''))
  }

  // Helper function to build provider config for multiagent roles
  const buildProviderConfigForRole = (
    provider: string,
    model: string,
    effortOverride?: string,
  ): MultiAgentExpertConfig => {
    const baseConfig = providerConfigs[provider]
    if (!baseConfig) {
      throw new Error(`Unsupported provider: ${provider}`)
    }

    // Clone the config and update the model field
    const config = { ...baseConfig }

    // Per-role reasoning effort from the Multi-Agent sheet. Empty/absent means
    // inherit the provider sheet's tier, which is already in baseConfig. The
    // backend clamps whatever we send against the role's actual model, so a
    // stale value can never produce an API error.
    if (effortOverride) {
      config.reasoningEffort = effortOverride
    }

    // Update model based on provider type
    if (provider === 'openai') {
      config.model = model
    } else if (provider === 'anthropic') {
      config.anthropicModel = model
    } else if (provider === 'gemini') {
      config.geminiModel = model
    } else if (provider === 'groq') {
      config.groqModel = model
    } else if (provider === 'ollama') {
      config.ollamaModel = model
    } else if (provider === 'azure') {
      config.azureDeploymentName = model
    } else if (provider === 'lmstudio') {
      config.lmstudioModel = model
    } else if (provider === 'togetherai') {
      config.togetheraiModel = model
    }

    return config
  }

  activeStreams.value++
  try {
  // Use multiagent mode if enabled
  if (isMultiAgentMode) {
    // Validate that multiagent configuration exists
    const config = multiAgentConfig.value
    if (!config) {
      messageUtil.error('Multi-agent configuration not found. Please configure models in Settings → Multi-Agent.')
      loading.value = false
      history.value.pop() // Remove the user message we just added
      return false
    }

    // Use the dropdown selection, capped by how many experts are actually configured
    const expertCount = Math.min(multiAgentExpertCount.value, config.experts.length)

    // Validate that selected experts have models configured
    for (let i = 0; i < expertCount; i++) {
      const expert = config.experts[i]
      if (!expert.model || expert.model.trim() === '') {
        messageUtil.error(
          `Expert ${i + 1} (${expert.name}) has no model configured. Please set models in Settings → Multi-Agent.`,
        )
        loading.value = false
        history.value.pop()
        return false
      }
    }

    // Validate overseer has model configured
    if (!config.overseer.model || config.overseer.model.trim() === '') {
      messageUtil.error('Overseer has no model configured. Please set models in Settings → Multi-Agent.')
      loading.value = false
      history.value.pop()
      return false
    }

    // Build expert configs from multiAgentConfig (only the selected count)
    const experts: MultiAgentExpertConfig[] = []

    for (let i = 0; i < expertCount; i++) {
      const expert = config.experts[i]
      experts.push(buildProviderConfigForRole(expert.provider, expert.model, expert.reasoningEffort))
    }

    // Build overseer and synthesizer configs (use overseer for both)
    const overseerConfig = buildProviderConfigForRole(
      config.overseer.provider, config.overseer.model, config.overseer.reasoningEffort,
    )
    const synthesizerConfig = buildProviderConfigForRole(
      config.overseer.provider, config.overseer.model, config.overseer.reasoningEffort,
    )

    // Build formatter config if configured (legacy mode only)
    const formatterConfig = config.formatter?.model?.trim()
      ? buildProviderConfigForRole(
          config.formatter.provider, config.formatter.model, config.formatter.reasoningEffort,
        )
      : undefined

    await getMultiAgentResponse({
      mode: multiAgentMode.value,
      operatingMode: multiAgentConfig.value?.operatingMode ?? 'combined',
      maxRounds: multiAgentConfig.value?.maxRounds ?? 3,
      useExpertMemory: true,
      expertFullHistory: multiAgentConfig.value?.expertFullHistory ?? false,
      useExpertParallelization: multiAgentConfig.value?.useExpertParallelization ?? true,
      experts,
      overseer: overseerConfig,
      synthesizer: synthesizerConfig,
      formatter: formatterConfig,
      recursionLimit: settings.agentMaxIterations,
      llmTimeout: settings.llmTimeout,
      language: languageParam,
      additionalSystemPrompt: additionalSystemPrompt.value || undefined,
      tools: [...enabledGeneralTools.value, ...getActiveWordToolNames()],
      mcpTools: enabledMcpTools.value,
      messages: finalMessages,
      errorIssue,
      loading,
      abortSignal: abortController.value?.signal,
      threadId: threadId.value,
      conversationId: threadId.value,
      attachments,
      attachmentCharLimit: settings.attachmentCharLimit,
      onStream: (text: string, speaker?: string) => {
        if (!speaker) throw new Error('[MultiAgent] BUG: Received stream event without speaker identity')
        console.error('[MultiAgent] Unexpected text event - multiagent should only emit message events')
        const newMsg = new AIMessage(text)
        history.value.push(newMsg)
        currentBotMessageIndex.value = history.value.length - 1
        const botType = speaker === 'Synthesizer' ? 'synthesizer' : speaker === 'Overseer' ? 'overseer' : 'expert'
        const emoji = botType === 'synthesizer' ? '🔮' : botType === 'overseer' ? '🎯' : '👤'
        messageMetadata.set(currentBotMessageIndex.value, { botType, botName: speaker, emoji })
        scrollToBottom()
      },
      onMessage: (content: string, speaker?: string, round?: number, cost?: CostInfo) => {
        if (!speaker) throw new Error('[MultiAgent] BUG: Received message without speaker identity')
        const newMsg = new AIMessage(content)
        history.value.push(newMsg)
        currentBotMessageIndex.value = history.value.length - 1
        const botType = speaker === 'Synthesizer' ? 'synthesizer' : speaker === 'Overseer' ? 'overseer' : 'expert'
        const emoji = botType === 'synthesizer' ? '🔮' : botType === 'overseer' ? '🎯' : '👤'
        messageMetadata.set(currentBotMessageIndex.value, {
          botType,
          botName: speaker,
          emoji,
          roundNumber: round,
        })
        if (cost) messageCostMap.value[currentBotMessageIndex.value] = cost
        liveCharsDelta.value += content.length
        scrollToBottom()
      },
      onToolCall: (toolName: string, _args: any, speaker?: string) => {
        if (!speaker) throw new Error('[MultiAgent] BUG: Received tool_call without speaker identity')
        const msg = new ToolCallMessage(toolName)
        history.value.push(msg)
        const botType = speaker === 'Synthesizer' ? 'synthesizer' : speaker === 'Overseer' ? 'overseer' : 'expert'
        messageMetadata.set(history.value.length - 1, {
          botType,
          botName: speaker,
          emoji: botType === 'synthesizer' ? '🔮' : botType === 'overseer' ? '🎯' : '👤',
        })
        liveCharsDelta.value += toolName.length + 20
        scrollToBottom()
      },
      onToolResult: (_toolName: string, _result: string, _speaker?: string) => {
        // No-op: tool completion is implicit
      },
      onOverseerDecision: (decision: string, cost?: CostInfo) => {
        const decisionText = `**Decision: ${decision} discussion**`
        const decisionMsg = new AIMessage(decisionText)
        history.value.push(decisionMsg)
        const newIndex = history.value.length - 1
        messageMetadata.set(newIndex, {
          botType: 'overseer',
          botName: 'Overseer',
          emoji: '🎯',
          isDecisionOnly: true,
        })
        if (cost) messageCostMap.value[newIndex] = cost
        currentBotMessageIndex.value = null
        scrollToBottom()
      },
      // Multiagent's "done" event no longer carries a summed cost — every
      // expert/overseer/synthesizer bubble now prices itself above, via
      // onMessage/onOverseerDecision. No onCost handler needed here.
      onTurn: (turn: number) => {
        messageTurnMap.value[userMsgIndex] = turn
      },
    })
    if (
      multiAgentMode.value === 'collaborative' &&
      localStorage.getItem(localStorageKey.autoSwitchModeAfterCollaborative) !== 'false'
    ) {
      mode.value = 'agent'
    }
  } else if (isAgentMode) {
    await getAgentResponse(
      {
        ...currentConfig,
        recursionLimit: settings.agentMaxIterations,
        enableTodos: settings.enableAgentTodos,
        llmTimeout: settings.llmTimeout,
        additionalSystemPrompt: additionalSystemPrompt.value || undefined,
        messages: finalMessages,
        tools: [...enabledGeneralTools.value, ...getActiveWordToolNames()],
        mcpTools: enabledMcpTools.value,
        errorIssue,
        loading,
        abortSignal: abortController.value?.signal,
        threadId: threadId.value,
        conversationId: threadId.value,
        checkpointId: currentCheckpointId.value,
        attachments,
        attachmentCharLimit: settings.attachmentCharLimit,
        onStream: (text: string) => {
          console.log('[HomePage] onStream received:', text.length, 'chars')
          console.log('[HomePage] Preview:', text.substring(0, 50))

          // Create response message on first stream (after tool calls have been added)
          if (agentResponseMessageIndex.value === null) {
            history.value.push(new AIMessage(text))
            agentResponseMessageIndex.value = history.value.length - 1
          } else {
            // Update existing response message
            history.value[agentResponseMessageIndex.value] = new AIMessage(text)
          }

          liveCharsDelta.value = userMsgLength + text.length
          scrollToBottom()
        },
        onToolCall: (toolName: string, _args: any) => {
          history.value.push(new ToolCallMessage(toolName))
          agentResponseMessageIndex.value = null // Next text creates a new bubble
          liveCharsDelta.value += toolName.length + 20
          scrollToBottom()
        },
        onToolResult: (_toolName: string, _result: string) => {
          // No-op: tool completion is implicit, no need to show separate completion message
        },
        onNewBlock: () => {
          agentResponseMessageIndex.value = null
        },
        onCost: (cost: CostInfo) => {
          const idx = agentResponseMessageIndex.value ?? history.value.length - 1
          messageCostMap.value[idx] = cost
        },
        onTurn: (turn: number) => {
          messageTurnMap.value[userMsgIndex] = turn
        },
      },
      languageParam,
    )
  } else {
    let documentContent: string | undefined
    if (includeDocument.value) {
      documentContent = await Word.run(async (context) => {
        const body = context.document.body
        body.load('text')
        await context.sync()
        return body.text ?? ''
      })
    }

    await getChatResponse(
      {
        ...currentConfig,
        llmTimeout: settings.llmTimeout,
        additionalSystemPrompt: additionalSystemPrompt.value || undefined,
        documentContent,
        messages: finalMessages,
        errorIssue,
        loading,
        abortSignal: abortController.value?.signal,
        threadId: threadId.value,
        conversationId: threadId.value,
        attachments,
        attachmentCharLimit: settings.attachmentCharLimit,
        onStream: (text: string) => {
          console.log('[HomePage] onStream received:', text.length, 'chars')
          console.log('[HomePage] Preview:', text.substring(0, 50))
          const lastIndex = history.value.length - 1
          history.value[lastIndex] = new AIMessage(text)
          liveCharsDelta.value = userMsgLength + text.length
          scrollToBottom()
        },
        onCost: (cost: CostInfo) => {
          messageCostMap.value[history.value.length - 1] = cost
        },
        onTurn: (turn: number) => {
          messageTurnMap.value[userMsgIndex] = turn
        },
      },
      languageParam,
    )
  }

  if (errorIssue.value) {
    if (typeof errorIssue.value === 'string') {
      messageUtil.error(t(errorIssue.value))
    } else {
      messageUtil.error(t('somethingWentWrong'))
    }
    errorIssue.value = null
    if (!rollbackUnstoredUserMessage()) {
      incompleteResponse.value = true
    }
    await saveConversationToThread()
    return false
  }

  await saveConversationToThread()
  refreshContextStats()

  scrollToBottom()
  return true
  } finally {
    activeStreams.value--
  }
}

async function insertToDocument(content: string, type: insertTypes) {
  insertType.value = type

  if (useWordFormatting.value) {
    await insertFormattedResult(content, insertType)
  } else {
    insertResult(content, insertType)
  }
}

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text)
  messageUtil.success(t('copied'))
}

// ---------------------------------------------------------------------------
// Edit / Fork / Retry helpers
// ---------------------------------------------------------------------------

/**
 * Resolve the backend ConversationStore turn for a HumanMessage at historyIndex.
 * Prefers the authoritative turn number the backend reported via the "turn" SSE
 * event (messageTurnMap); falls back to counting HumanMessages for threads/messages
 * that predate that plumbing (a best-effort guess that can drift after a failed send).
 */
function getTurnForHumanMessageIndex(historyIndex: number): number {
  const known = messageTurnMap.value[historyIndex]
  if (known !== undefined) return known

  let turnCount = 0
  for (let i = 0; i <= historyIndex; i++) {
    if (history.value[i] instanceof HumanMessage) turnCount++
  }
  if (turnCount === 0) throw new Error(`No HumanMessage at or before index ${historyIndex}`)
  return turnCount
}

function isLastHumanMessage(index: number): boolean {
  for (let i = history.value.length - 1; i >= 0; i--) {
    if (history.value[i] instanceof HumanMessage) return i === index
  }
  return false
}

/** Truncate frontend history + metadata/attachments maps from a given index onward. */
function truncateHistoryAndMaps(fromIndex: number) {
  history.value = history.value.slice(0, fromIndex)
  for (const key of [...messageMetadata.keys()]) {
    if (key >= fromIndex) messageMetadata.delete(key)
  }
  for (const key of [...messageAttachmentsMap.keys()]) {
    if (key >= fromIndex) messageAttachmentsMap.delete(key)
  }
  for (const key of Object.keys(messageCostMap.value)) {
    if (Number(key) >= fromIndex) delete messageCostMap.value[Number(key)]
  }
  for (const key of Object.keys(messageTurnMap.value)) {
    if (Number(key) >= fromIndex) delete messageTurnMap.value[Number(key)]
  }
}

/**
 * If the newest HumanMessage never got a backend turn (the "turn" SSE event never
 * arrived — the send failed before ConversationStore stored anything for it), drop
 * it from frontend history so it doesn't permanently desync getTurnForHumanMessageIndex's
 * fallback counting. Returns true if it rolled something back.
 */
function rollbackUnstoredUserMessage(): boolean {
  let lastHumanIndex = -1
  for (let i = history.value.length - 1; i >= 0; i--) {
    if (history.value[i] instanceof HumanMessage) {
      lastHumanIndex = i
      break
    }
  }
  if (lastHumanIndex === -1) return false
  if (messageTurnMap.value[lastHumanIndex] !== undefined) return false
  truncateHistoryAndMaps(lastHumanIndex)
  return true
}

/** Remove partial AI/tool responses after the last user message and persist thread. */
async function cleanupFailedResponseAndSave() {
  for (let i = history.value.length - 1; i >= 0; i--) {
    if (history.value[i] instanceof HumanMessage) {
      truncateHistoryAndMaps(i + 1)
      break
    }
  }
  await saveConversationToThread()
}

function resizeEditTextarea(el: HTMLTextAreaElement) {
  el.style.height = 'auto'
  el.style.height = el.scrollHeight + 'px'
}

async function startEdit(index: number) {
  if (loading.value) return
  editingMessageIndex.value = index
  editText.value = getMessageText(history.value[index])
  await nextTick()
  if (editTextareaEl) resizeEditTextarea(editTextareaEl)
}

function cancelEdit() {
  editingMessageIndex.value = null
  editText.value = ''
}

async function submitEdit() {
  const editedText = editText.value.trim()
  if (!editedText || loading.value || incompleteResponse.value) return
  const index = editingMessageIndex.value
  if (index === null) return

  const turn = getTurnForHumanMessageIndex(index)
  const attachments = messageAttachmentsMap.get(index)

  try {
    // Update backend ConversationStore entry in-place — re-inject the same
    // attachment refs so the edited turn keeps its files.
    await editConversationMessage(threadId.value, turn, editedText, attachments, settingForm.value.attachmentCharLimit)
  } catch (error) {
    console.error('[HomePage] Failed to edit message:', error)
    messageUtil.error(String(error))
    return
  }

  // Update frontend history in-place — all other messages remain
  history.value[index] = new HumanMessage(editedText)
  cancelEdit()

  // Persist the updated thread
  await saveConversationToThread()
  refreshContextStats()
}

async function forkFromMessage(index: number) {
  if (loading.value || incompleteResponse.value) return

  const turn = getTurnForHumanMessageIndex(index)
  const newThreadId = uuidv4()

  try {
    await forkConversation(threadId.value, newThreadId, turn)
  } catch (error) {
    console.error('[HomePage] Failed to fork conversation:', error)
    messageUtil.error(String(error))
    return
  }

  // Pop fork-point user message out of history and return it to the input box.
  // History keeps everything BEFORE the fork-point message (no consecutive user messages).
  const forkPointText = getMessageText(history.value[index])
  const forkPointAttachments = messageAttachmentsMap.get(index)

  const forkedHistory = history.value.slice(0, index)
  const forkedMetadata = new Map<number, BotMetadata>()
  const forkedAttachments = new Map<number, { id: string; filename: string }[]>()
  const forkedCosts: Record<number, CostInfo> = {}
  const forkedTurns: Record<number, number> = {}
  for (let i = 0; i < index; i++) {
    if (messageMetadata.has(i)) forkedMetadata.set(i, messageMetadata.get(i)!)
    if (messageAttachmentsMap.has(i)) forkedAttachments.set(i, messageAttachmentsMap.get(i)!)
    if (messageCostMap.value[i]) forkedCosts[i] = messageCostMap.value[i]
    if (messageTurnMap.value[i] !== undefined) forkedTurns[i] = messageTurnMap.value[i]
  }

  history.value = forkedHistory
  messageMetadata.clear()
  messageAttachmentsMap.clear()
  forkedMetadata.forEach((v, k) => messageMetadata.set(k, v))
  forkedAttachments.forEach((v, k) => messageAttachmentsMap.set(k, v))
  messageCostMap.value = forkedCosts
  messageTurnMap.value = forkedTurns
  threadId.value = newThreadId
  void setDocumentThreadId(newThreadId)
  incompleteResponse.value = false

  // Return fork-point message to input box for re-editing. Refs stay refs —
  // fork already copied the attachment folder server-side, so no re-upload.
  userInput.value = forkPointText
  pendingAttachments.value = forkPointAttachments?.map(a => ({ filename: a.filename, id: a.id })) ?? []

  await saveConversationToThread()
  refreshContextStats()
  messageUtil.success(t('fork'))
  console.log('[HomePage] Forked conversation to new thread:', newThreadId)

  await nextTick()
  adjustTextareaHeight()
}

async function retryLastMessage() {
  if (loading.value) return

  let lastHumanIndex = -1
  for (let i = history.value.length - 1; i >= 0; i--) {
    if (history.value[i] instanceof HumanMessage) {
      lastHumanIndex = i
      break
    }
  }
  if (lastHumanIndex === -1) return

  const turn = getTurnForHumanMessageIndex(lastHumanIndex)
  const originalText = getMessageText(history.value[lastHumanIndex])

  // Capture attachment refs BEFORE truncation destroys the map entry
  const savedAttachments = messageAttachmentsMap.get(lastHumanIndex)

  try {
    await truncateConversation(threadId.value, turn)
  } catch (error) {
    console.error('[HomePage] Failed to truncate conversation for retry:', error)
    messageUtil.error(String(error))
    return
  }

  truncateHistoryAndMaps(lastHumanIndex)
  incompleteResponse.value = false

  // Re-register attachments for the retried message (processChat pushes user msg at this index)
  if (savedAttachments?.length) {
    messageAttachmentsMap.set(history.value.length, savedAttachments)
  }

  const userMessage = new HumanMessage(originalText)

  loading.value = true
  abortController.value = new AbortController()
  try {
    // A retry that fails again must not swallow the message: history was already
    // truncated, so if the bubble is rolled back the text lives nowhere else.
    const ok = await processChat(userMessage, undefined, savedAttachments)
    if (!ok && history.value.length <= lastHumanIndex) {
      await restoreDraft(originalText, savedAttachments ?? [])
    }
  } catch (error: any) {
    if (error.name === 'AbortError') {
      if (rollbackUnstoredUserMessage()) {
        await restoreDraft(originalText, savedAttachments ?? [])
      }
      messageUtil.info(t('generationStop'))
      await saveConversationToThread()
      refreshContextStats()
    } else {
      console.error(error)
      messageUtil.error(t('failedToResponse'))
      if (!rollbackUnstoredUserMessage()) {
        incompleteResponse.value = true
      } else {
        await restoreDraft(originalText, savedAttachments ?? [])
      }
      await saveConversationToThread()
    }
  } finally {
    loading.value = false
    abortController.value = null
    liveCharsDelta.value = 0
  }
}

// Auto-cancel edit mode if loading starts from elsewhere
watch(loading, val => {
  if (val && editingMessageIndex.value !== null) cancelEdit()
})

function checkApiKey() {
  const baseAuth = {
    apiKey: settingForm.value.openaiAPIKey,
    azureAPIKey: settingForm.value.azureAPIKey,
    geminiAPIKey: settingForm.value.geminiAPIKey,
    groqAPIKey: settingForm.value.groqAPIKey,
    anthropicAPIKey: settingForm.value.anthropicAPIKey,
    togetheraiAPIKey: settingForm.value.togetheraiAPIKey,
  }

  // In multi-agent mode, validate keys for every provider actually used by
  // experts / overseer / (legacy) formatter — the top-bar provider dropdown
  // is irrelevant to multi-agent routing.
  if (mode.value === 'multiagent') {
    const config = multiAgentConfig.value
    if (!config) {
      messageUtil.error(t('noAPIKey'))
      return false
    }
    const expertCount = Math.min(multiAgentExpertCount.value, config.experts.length)
    const usedProviders = new Set<supportedPlatforms>()
    for (let i = 0; i < expertCount; i++) {
      usedProviders.add(config.experts[i].provider as supportedPlatforms)
    }
    usedProviders.add(config.overseer.provider as supportedPlatforms)
    if (config.operatingMode === 'legacy' && config.formatter?.model?.trim()) {
      usedProviders.add(config.formatter.provider as supportedPlatforms)
    }
    for (const provider of usedProviders) {
      if (!checkAuth({ ...baseAuth, type: provider })) {
        messageUtil.error(`${t('noAPIKey')} (${provider})`)
        return false
      }
    }
    return true
  }

  if (!checkAuth({ ...baseAuth, type: settingForm.value.api as supportedPlatforms })) {
    messageUtil.error(t('noAPIKey'))
    return false
  }
  return true
}

const THINK_TAG = '<think>'
const THINK_TAG_END = '</think>'

interface RenderSegment {
  type: 'text' | 'think'
  text: string
}

const flattenContentArray = (content: any[]): string =>
  content
    .map((part: any) => {
      if (typeof part === 'string') return part
      if (part?.text && typeof part.text === 'string') return part.text
      if (part?.data && typeof part.data === 'string') return part.data
      return ''
    })
    .join('')

const getMessageText = (msg: Message): string => {
  const content: any = (msg as any).content
  if (typeof content === 'string') return content
  if (Array.isArray(content)) return flattenContentArray(content)
  return ''
}

const cleanMessageText = (msg: Message): string => {
  let raw = getMessageText(msg)
  // Remove standard <think>...</think> blocks
  raw = raw.replace(new RegExp(`${THINK_TAG}[\\s\\S]*?${THINK_TAG_END}`, 'g'), '')
  // Remove orphan content ending with </think> at start (no preceding <think>)
  raw = raw.replace(new RegExp(`^[\\s\\S]*?${THINK_TAG_END}`, ''), '')
  return raw.trim()
}

const splitThinkSegments = (text: string): RenderSegment[] => {
  if (!text) return []

  const segments: RenderSegment[] = []
  let cursor = 0

  while (cursor < text.length) {
    const start = text.indexOf(THINK_TAG, cursor)
    if (start === -1) {
      segments.push({ type: 'text', text: text.slice(cursor) })
      break
    }

    if (start > cursor) {
      segments.push({ type: 'text', text: text.slice(cursor, start) })
    }

    const end = text.indexOf(THINK_TAG_END, start + THINK_TAG.length)
    if (end === -1) {
      segments.push({
        type: 'think',
        text: text.slice(start + THINK_TAG.length),
      })
      break
    }

    segments.push({
      type: 'think',
      text: text.slice(start + THINK_TAG.length, end),
    })
    cursor = end + THINK_TAG_END.length
  }

  return segments.filter(segment => segment.text)
}

const renderSegments = (msg: Message): RenderSegment[] => {
  const raw = getMessageText(msg)
  const segments = splitThinkSegments(raw)
  // When filter_thinking is ON (default), hide thinking segments from display.
  // When OFF, show them in collapsible <details> sections.
  if (settingForm.value.lmstudioFilterThinking) {
    return segments.filter(s => s.type === 'text')
  }
  return segments
}

// Bot metadata helpers for multiagent display
const getBotMetadata = (index: number): BotMetadata | undefined => {
  return messageMetadata.get(index)
}

// API cost shown on the last bubble of a response.
const getMessageCost = (index: number): CostInfo | undefined => messageCostMap.value[index]

/**
 * Format a response cost for display. Backend amounts are USD; convert to the
 * user's chosen currency (USD or EUR) via the conversion coefficient. Unknown
 * price (amount === null) renders "-"; estimated counts are prefixed with "≈".
 */
const formatCost = (cost: CostInfo): string => {
  const displayCurrency = (settingForm.value.costDisplayCurrency as string) || 'USD'
  const symbol = displayCurrency === 'EUR' ? '€' : '$'
  if (cost.amount === null || cost.amount === undefined) return '-'
  const rate = Number(settingForm.value.costCurrencyRate) || 1
  // Normalize the native amount to USD, then to the display currency.
  const usd = cost.currency === 'EUR' ? cost.amount / rate : cost.amount
  const shown = displayCurrency === 'EUR' ? usd * rate : usd
  const digits = shown > 0 && shown < 0.01 ? 4 : 2
  const effortSuffix = cost.effort ? ` (${cost.effort})` : ''
  return `${cost.estimated ? '≈ ' : ''}${shown.toFixed(digits)}${symbol}${effortSuffix}`
}

const shouldShowBotHeader = (index: number): boolean => {
  const meta = getBotMetadata(index)
  if (!meta || meta.isDecisionOnly) return false

  // Scan backward through all messages in this turn/round
  for (let i = index - 1; i >= 0; i--) {
    const prevMsg = displayHistory.value[i]
    if (prevMsg instanceof HumanMessage) return true // Turn boundary — show header

    const prevMeta = getBotMetadata(i)
    if (!prevMeta) continue
    if (prevMeta.isDecisionOnly) return true // Round boundary — show header

    if (prevMeta.botName === meta.botName) {
      return false // Same bot already has a header in this turn/round
    }
    // Different bot — keep scanning backward (don't stop here)
  }
  return true
}

const getMessageAttachments = (index: number): { id: string; filename: string }[] | undefined => {
  return messageAttachmentsMap.get(index)
}

const getBotStyles = (botType: string, botName?: string) => {
  // Expert color assignment based on bot name
  if (botType === 'expert' && botName) {
    // Extract expert number from botName (e.g., "Expert_1" -> 1)
    const expertMatch = botName.match(/Expert_(\d+)/)
    const expertNum = expertMatch ? parseInt(expertMatch[1], 10) : 1

    // Define 5 distinct expert colors (cycle if more than 5 experts)
    const expertColors = [
      {
        // Expert 1: Orange
        header: 'bg-orange-500/10 text-orange-600 dark:text-orange-400 border border-orange-500/20',
        bubble: 'border-orange-500/30 bg-orange-500/5',
      },
      {
        // Expert 2: Cyan
        header: 'bg-cyan-500/10 text-cyan-600 dark:text-cyan-400 border border-cyan-500/20',
        bubble: 'border-cyan-500/30 bg-cyan-500/5',
      },
      {
        // Expert 3: Pink
        header: 'bg-pink-500/10 text-pink-600 dark:text-pink-400 border border-pink-500/20',
        bubble: 'border-pink-500/30 bg-pink-500/5',
      },
      {
        // Expert 4: Amber
        header: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20',
        bubble: 'border-amber-500/30 bg-amber-500/5',
      },
      {
        // Expert 5: Indigo
        header: 'bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 border border-indigo-500/20',
        bubble: 'border-indigo-500/30 bg-indigo-500/5',
      },
    ]

    const colorIndex = (expertNum - 1) % expertColors.length
    return expertColors[colorIndex]
  }

  // Consigliere styling: overseer, synthesizer, and fallback all use neutral grey
  // (only experts get distinct colors — consigliere is one persistent persona)
  const consigliereStyle = {
    header: 'bg-bg-secondary text-secondary border border-border-secondary',
    bubble: 'border-border-secondary bg-bg-tertiary',
  }

  if (botType === 'overseer' || botType === 'synthesizer') {
    return consigliereStyle
  }

  return consigliereStyle
}

const addWatch = () => {
  watch(
    () => settingForm.value.replyLanguage,
    () => {
      localStorage.setItem(localStorageKey.replyLanguage, settingForm.value.replyLanguage)
    },
  )
  watch(
    () => settingForm.value.api,
    () => {
      localStorage.setItem(localStorageKey.api, settingForm.value.api)
    },
  )
}

async function initData() {
  insertType.value = (localStorage.getItem(localStorageKey.insertType) as insertTypes) || 'replace'
}

// LangGraph mid-thread checkpoint restoration is no longer supported.
// CheckPointsPage emits 'select-thread' for full-thread loading instead.

async function getThreadCreatedAt(targetThreadId: string): Promise<string> {
  const existing = await fetchThread(targetThreadId)
  return existing?.createdAt || new Date().toISOString()
}

function generateThreadTitle(messages: SerializedMessage[]): string {
  const firstUserMsg = messages.find(m => m.role === 'user')
  if (!firstUserMsg) {
    return t('newConversation')
  }

  let title = firstUserMsg.content.trim()
  title = title.replace(/^(please|can you|could you|help me|i need|i want)\s+/i, '')

  const firstSentence = title.split(/[.!?]/)[0]
  title = firstSentence.slice(0, 50)

  if (firstSentence.length > 50 || title !== firstUserMsg.content.trim()) {
    title += '...'
  }

  return title
}

async function saveConversationToThread() {
  if (!threadId.value || history.value.length === 0) {
    return
  }

  try {
    const serializedMessages: SerializedMessage[] = []
    for (let i = 0; i < history.value.length; i++) {
      const msg = history.value[i]
      const content = getMessageText(msg)
      if (!content || content.trim().length === 0) continue

      const attachments = messageAttachmentsMap.get(i)?.map(a => ({ id: a.id, filename: a.filename }))
      if (msg instanceof ToolCallMessage) {
        serializedMessages.push({
          role: 'tool_call' as const,
          content: msg.content,
          timestamp: Date.now(),
          metadata: messageMetadata.get(i),
          toolName: msg.toolName,
          attachments,
        })
      } else {
        serializedMessages.push({
          role: msg._getType() === 'human' ? 'user' : msg._getType() === 'ai' ? 'assistant' : 'system',
          content: getMessageText(msg),
          timestamp: Date.now(),
          metadata: messageMetadata.get(i),
          attachments,
          cost: messageCostMap.value[i],
          turn: messageTurnMap.value[i],
        })
      }
    }

    const title = generateThreadTitle(serializedMessages)

    const thread: BackendThread = {
      id: threadId.value,
      title,
      createdAt: await getThreadCreatedAt(threadId.value),
      updatedAt: new Date().toISOString(),
      messages: serializedMessages,
      mode: mode.value,
      provider: settingForm.value.api,
      model: currentModelSelect.value,
      messageCount: serializedMessages.length,
    }

    await saveThreadToBackend(thread)
    console.log('[HomePage] Conversation saved to thread:', threadId.value)
  } catch (error) {
    console.error('[HomePage] CRITICAL: Failed to save conversation:', error)
    messageUtil.error(t('failedToSaveHistory'))
    throw error
  }
}

async function loadThreadHistory(targetThreadId: string) {
  incompleteResponse.value = false
  try {
    const thread = await fetchThread(targetThreadId)

    if (!thread || !thread.messages || thread.messages.length === 0) {
      console.log('[HomePage] No history found for thread:', targetThreadId)
      history.value = []
      messageMetadata.clear()
      messageAttachmentsMap.clear()
      messageCostMap.value = {}
      messageTurnMap.value = {}
      currentCheckpointId.value = ''
      contextStats.value = { chars: 0, tokens: 0 }
      liveCharsDelta.value = 0
      return
    }

    history.value = thread.messages.map((msg: any) => {
      if (msg.role === 'user') {
        return new HumanMessage(msg.content)
      } else if (msg.role === 'assistant') {
        return new AIMessage(msg.content)
      } else if (msg.role === 'tool_call' && msg.toolName) {
        return new ToolCallMessage(msg.toolName)
      } else {
        return new SystemMessage(msg.content)
      }
    })

    messageMetadata.clear()
    messageAttachmentsMap.clear()
    messageCostMap.value = {}
    messageTurnMap.value = {}
    let droppedAttachments = false
    thread.messages.forEach((msg: any, index: number) => {
      if (msg.metadata) {
        messageMetadata.set(index, msg.metadata)
      }
      if (msg.attachments?.length) {
        // A chip with no content must be impossible by construction — drop
        // any ref the server can no longer resolve (legacy filename-only
        // records, or files explicitly marked unavailable).
        const available = msg.attachments.filter((a: any) => a.id && a.available !== false)
        if (available.length !== msg.attachments.length) droppedAttachments = true
        if (available.length > 0) {
          messageAttachmentsMap.set(index, available.map((a: any) => ({ id: a.id, filename: a.filename })))
        }
      }
      if (msg.cost) {
        messageCostMap.value[index] = msg.cost
      }
      if (typeof msg.turn === 'number') {
        messageTurnMap.value[index] = msg.turn
      }
    })
    if (droppedAttachments) {
      messageUtil.warning(t('attachmentsUnavailable'))
    }

    if (thread.mode) {
      mode.value = thread.mode as 'ask' | 'agent' | 'multiagent'
    }

    console.log('[HomePage] Loaded thread history:', {
      threadId: targetThreadId,
      messageCount: thread.messages.length,
      mode: thread.mode,
    })

    await scrollToBottom()
    refreshContextStats()
  } catch (error) {
    console.error('[HomePage] CRITICAL: Failed to load thread history:', error)
    messageUtil.error(t('failedToLoadHistory'))
    throw error
  }
}

async function handleSelectThread(newThreadId: string) {
  threadId.value = newThreadId
  void setDocumentThreadId(newThreadId)
  showCheckpoints.value = false
  await loadThreadHistory(newThreadId)
}

onBeforeMount(async () => {
  addWatch()
  initData()
  resolveActiveSystemPrompt()

  // Profile folder is owned by the backend and hydrated at bootstrap
  // (see api/profile.ts). No per-component sync needed here.

  // Watch for multiAgentConfig changes in localStorage
  window.addEventListener('storage', e => {
    if (e.key === 'multiAgentConfig' && e.newValue) {
      try {
        multiAgentConfig.value = JSON.parse(e.newValue)
      } catch (error) {
        console.error('Failed to parse multiAgentConfig from storage:', error)
      }
    }
  })

  if (threadId.value) {
    loading.value = true
    try {
      await loadThreadHistory(threadId.value)
    } catch (e) {
      console.error('Auto reload history failed:', e)
    } finally {
      loading.value = false
    }
  }
})
</script>

<style scoped>
.separator-handle {
  touch-action: none;
  user-select: none;
}

.separator-active {
  opacity: 0.8;
}

.separator-handle:hover {
  background-color: rgba(var(--accent-rgb), 0.1);
}

.tool-call-bubble {
  display: flex;
  align-items: center;
  gap: 0.375rem;
  padding: 0.25rem 0.5rem;
  border-radius: 0.375rem;
  font-size: 0.75rem;
  color: var(--color-text-secondary);
  width: fit-content;
}

.tool-icon {
  font-size: 0.8rem;
}

.tool-name {
  font-weight: 500;
}
</style>

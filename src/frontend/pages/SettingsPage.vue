<template>
  <div class="relative flex h-full w-full items-center justify-center bg-bg-secondary">
    <!-- Header with back button -->
    <div class="relative z-1 flex h-full w-full flex-col items-center justify-start gap-2 rounded-xl border-none p-2">
      <div
        class="flex w-full items-center justify-between gap-1 overflow-visible rounded-2xl border border-border-secondary p-0 shadow-sm"
      >
        <div class="flex flex-wrap items-center gap-4 p-1">
          <CustomButton
            :icon="ArrowLeft"
            type="secondary"
            class="border-none p-1!"
            text=""
            :title="t('back')"
            @click="backToHome"
          />
        </div>
        <div class="flex-1">
          <h2 class="text-sm font-semibold text-main">
            {{ $t('settings') || 'Settings' }}
          </h2>
        </div>
      </div>

      <!-- Tab Navigation -->
      <div class="flex w-full justify-between rounded-2xl border border-border-secondary p-0">
        <CustomButton
          v-for="tab in tabs"
          :key="tab.id"
          text=""
          :type="currentTab === tab.id ? 'primary' : 'secondary'"
          :title="$t(tab.label) || tab.defaultLabel"
          :icon="tab.icon"
          :icon-size="16"
          class="flex-1 rounded-sm border-none! p-1!"
          @click="currentTab = tab.id"
        />
      </div>

      <!-- Main Content -->
      <div class="w-full flex-1 overflow-hidden">
        <div class="h-full w-full overflow-auto rounded-md shadow-md">
          <!-- General Settings -->
          <div
            v-show="currentTab === 'general'"
            class="flex h-full w-full flex-col items-center gap-2 bg-bg-secondary p-1"
          >
            <SettingCard v-if="optionLists.localLanguageList.length > 1">
              <SingleSelect
                v-model="settingForm.localLanguage"
                :tight="false"
                :key-list="settingPreset.localLanguage.optionObj.map(item => item.value)"
                :title="$t('localLanguageLabel')"
                :fronticon="false"
                :placeholder="
                  settingPreset.localLanguage.optionObj.find(option => option.value === settingForm.localLanguage)
                    ?.label || settingForm.localLanguage
                "
              >
                <template #item="{ item }">
                  {{ settingPreset.localLanguage.optionObj.find(option => option.value === item)?.label || item }}
                </template>
              </SingleSelect>
            </SettingCard>

            <SettingCard>
              <SingleSelect
                v-model="settingForm.replyLanguage"
                :tight="false"
                :key-list="settingPreset.replyLanguage.optionObj.map(item => item.value)"
                :title="$t('replyLanguageLabel')"
                :fronticon="false"
                :placeholder="
                  settingPreset.replyLanguage.optionObj.find(option => option.value === settingForm.replyLanguage)
                    ?.label || settingForm.replyLanguage
                "
              >
                <template #item="{ item }">
                  {{ settingPreset.replyLanguage.optionObj.find(option => option.value === item)?.label || item }}
                </template>
              </SingleSelect>
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model.number="settingForm.agentMaxIterations"
                :title="$t('agentMaxIterationsLabel')"
                placeholder="25"
                type="number"
                :min="1"
                :max="500"
                :step="1"
              />
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model.number="settingForm.llmTimeout"
                :title="$t('llmTimeoutLabel')"
                placeholder="60"
                type="number"
                :min="5"
                :max="300"
                :step="5"
              />
            </SettingCard>
            <SettingCard>
              <SingleSelect
                v-model="settingForm.costDisplayCurrency"
                :tight="false"
                :key-list="['USD', 'EUR']"
                :title="$t('costDisplayCurrencyLabel')"
                :fronticon="false"
                :placeholder="settingForm.costDisplayCurrency"
              />
              <div class="mt-1 text-xs text-secondary/70">{{ $t('costDisplayCurrencyPlaceholder') }}</div>
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model.number="settingForm.costCurrencyRate"
                :title="$t('costCurrencyRateLabel')"
                :placeholder="$t('costCurrencyRatePlaceholder')"
                type="number"
                :min="0"
                :step="0.01"
              />
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model="profilePathInput"
                :title="$t('profilePathLabel')"
                :placeholder="$t('profilePathPlaceholder')"
                :disabled="activeStreams > 0"
              >
                <template #input-extra>
                  <CustomButton
                    :icon="FolderOpen"
                    text=""
                    class="bg-surface p-2!"
                    type="secondary"
                    :disabled="activeStreams > 0"
                    @click="browseDbFile"
                  />
                  <CustomButton
                    :text="$t('profileSwitchButton')"
                    type="primary"
                    class="ml-1"
                    :disabled="activeStreams > 0 || !profilePathInput.trim() || toContainerPath(profilePathInput.trim()) === profilePath"
                    @click="applyProfileSwitch"
                  />
                </template>
              </CustomInput>
              <div class="mt-1 text-xs text-secondary">
                <span>{{ $t('profileActiveLabel') }}: </span>
                <span class="text-main">{{ toHostPath(profilePath) || '\u2014' }}</span>
                <span v-if="activeStreams > 0" class="ml-2 text-amber-500">
                  {{ $t('profileSwitchBusy') }}
                </span>
              </div>
              <!-- Server-side directory browser -->
              <div v-show="fileBrowser.isOpen" class="mt-2 rounded-md border border-border bg-bg-tertiary p-2 text-sm">
                <div class="mb-1.5 flex items-center gap-2">
                  <button
                    v-if="fileBrowser.parentPath"
                    class="shrink-0 text-accent hover:underline"
                    @click="navigateDir(fileBrowser.parentPath!)"
                  >
                    &uarr; Up
                  </button>
                  <span class="flex-1 truncate text-xs text-tertiary">{{ fileBrowser.currentDisplay }}</span>
                  <button
                    class="shrink-0 text-secondary hover:text-main"
                    @click="selectDbFile(fileBrowser.currentPath)"
                  >
                    {{ $t('profilePickCurrent') }}
                  </button>
                  <button class="shrink-0 text-secondary hover:text-main" @click="fileBrowser.isOpen = false">
                    &times;
                  </button>
                </div>
                <div class="max-h-48 overflow-y-auto">
                  <div
                    v-for="entry in fileBrowser.entries"
                    :key="entry.path"
                    class="flex cursor-pointer items-center gap-1.5 rounded px-1.5 py-1 hover:bg-bg-secondary"
                    @click="navigateDir(entry.path)"
                  >
                    <span class="shrink-0 text-xs">&#128193;</span>
                    <span class="truncate">{{ entry.name }}</span>
                  </div>
                  <div v-if="fileBrowser.entries.length === 0" class="px-1.5 py-1 text-tertiary">
                    {{ $t('profileBrowseEmpty') }}
                  </div>
                </div>
              </div>
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model.number="settingForm.attachmentCharLimit"
                :title="$t('attachmentCharLimitLabel')"
                :placeholder="$t('attachmentCharLimitPlaceholder')"
                type="number"
                :min="500"
                :step="1000"
              />
            </SettingCard>
            <SettingCard>
              <CustomInput
                v-model="settingForm.tavilyApiKey"
                :title="$t('tavilyApiKeyLabel')"
                :placeholder="$t('tavilyApiKeyPlaceholder')"
              />
            </SettingCard>
            <SettingCard>
              <div class="flex items-center justify-between gap-3 p-2">
                <div class="flex flex-col gap-1">
                  <label for="check-enableMarkdown" class="cursor-pointer text-xs font-semibold text-secondary">
                    {{ t('enableMarkdownLabel') }}
                  </label>
                  <span class="text-xs text-secondary/70">
                    {{ t('enableMarkdownPlaceholder') }}
                  </span>
                </div>
                <input
                  id="check-enableMarkdown"
                  v-model="settingForm.enableMarkdown"
                  type="checkbox"
                  class="h-4 w-4 cursor-pointer"
                />
              </div>
            </SettingCard>
            <SettingCard>
              <div class="flex items-center justify-between gap-3 p-2">
                <div class="flex flex-col gap-1">
                  <label for="check-horizontalToolCalls" class="cursor-pointer text-xs font-semibold text-secondary">
                    {{ t('horizontalToolCallsLabel') }}
                  </label>
                  <span class="text-xs text-secondary/70">
                    {{ t('horizontalToolCallsPlaceholder') }}
                  </span>
                </div>
                <input
                  id="check-horizontalToolCalls"
                  v-model="settingForm.horizontalToolCalls"
                  type="checkbox"
                  class="h-4 w-4 cursor-pointer"
                />
              </div>
            </SettingCard>
            <SettingCard>
              <div class="flex items-center justify-between gap-3 p-2">
                <div class="flex flex-col gap-1">
                  <label for="check-enableAgentTodos" class="cursor-pointer text-xs font-semibold text-secondary">
                    {{ t('enableAgentTodosLabel') }}
                  </label>
                  <span class="text-xs text-secondary/70">
                    {{ t('enableAgentTodosPlaceholder') }}
                  </span>
                </div>
                <input
                  id="check-enableAgentTodos"
                  v-model="settingForm.enableAgentTodos"
                  type="checkbox"
                  class="h-4 w-4 cursor-pointer"
                />
              </div>
            </SettingCard>
            <SettingCard>
              <div class="flex items-center justify-between gap-3 p-2">
                <div class="flex flex-col gap-1">
                  <label for="check-autoSwitchModeAfterCollaborative" class="cursor-pointer text-xs font-semibold text-secondary">
                    {{ t('autoSwitchModeAfterCollaborativeLabel') }}
                  </label>
                  <span class="text-xs text-secondary/70">
                    {{ t('autoSwitchModeAfterCollaborativePlaceholder') }}
                  </span>
                </div>
                <input
                  id="check-autoSwitchModeAfterCollaborative"
                  v-model="settingForm.autoSwitchModeAfterCollaborative"
                  type="checkbox"
                  class="h-4 w-4 cursor-pointer"
                />
              </div>
            </SettingCard>
          </div>

          <!-- API Provider Settings -->
          <div
            v-show="currentTab === 'provider'"
            class="flex h-full w-full flex-col items-center gap-2 bg-bg-secondary p-1"
          >
            <SettingCard>
              <SingleSelect
                v-model="settingsProvider"
                :tight="false"
                :key-list="settingPreset.api.optionObj.map(item => item.value)"
                :title="$t('providerLabel')"
                :fronticon="false"
                :placeholder="
                  settingPreset.api.optionObj
                    .find(option => option.value === settingsProvider)
                    ?.label || settingsProvider
                "
              >
                <template #item="{ item }">
                  {{
                    settingPreset.api.optionObj
                      .find(option => option.value === item)
                      ?.label || item
                  }}
                </template>
              </SingleSelect>
            </SettingCard>

            <!-- Dynamic API Configuration -->
            <SettingSection
              v-for="platform in Object.values(availableAPIs)"
              v-show="settingsProvider === platform"
              :key="platform"
            >
              <SettingCard v-for="item in getApiInputSettings(platform)" :key="item">
                <CustomInput
                  v-model="settingForm[item as SettingNames]"
                  :title="t(getLabel(item))"
                  :placeholder="t(getPlaceholder(item))"
                />
              </SettingCard>

              <SettingCard v-if="hasCustomModelsSupport(platform)" p1>
                <div class="flex flex-col items-start gap-2 p-3">
                  <CustomInput
                    v-model="newCustomModel[platform]"
                    :title="t('customModelsLabel')"
                    :placeholder="t('customModelPlaceholder')"
                    @keyup.enter="addCustomModel(platform)"
                  >
                    <template #input-extra>
                      <CustomButton
                        :icon="Plus"
                        text=""
                        class="bg-surface p-2!"
                        type="secondary"
                        @click="addCustomModel(platform)"
                      />
                    </template>
                  </CustomInput>
                  <span class="text-xs font-semibold text-secondary">{{ t('availableModelsLabel') }}</span>
                  <div
                    v-if="getMergedModelOptions(platform).length > 0"
                    class="flex flex-wrap gap-1.5"
                  >
                    <span
                      v-for="model in getMergedModelOptions(platform)"
                      :key="model"
                      class="inline-flex items-center gap-1 rounded-sm border border-border p-1 text-xs text-secondary hover:bg-accent/20"
                    >
                      {{ model }}
                      <button
                        v-if="getCustomModelsList(platform).includes(model)"
                        class="inline-flex items-center justify-center rounded-sm p-1 text-danger hover:bg-danger/10"
                        @click="removeCustomModel(platform, model)"
                      >
                        <component :is="X" :size="12" />
                      </button>
                    </span>
                  </div>
                </div>
              </SettingCard>
              <SettingCard v-for="item in getApiEnumSettings(platform)" v-show="!isEffortHidden(item)" :key="item">
                <SingleSelect
                  v-model="settingForm[item as SettingNames]"
                  :key-list="getEnumSettingOptions(item)"
                  :title="t(getLabel(item))"
                  :fronticon="false"
                  :placeholder="settingForm[item as SettingNames] || t(getPlaceholder(item))"
                />
                <div
                  v-if="getEffortNotice(item)"
                  class="mt-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-700 dark:border-amber-700 dark:bg-amber-900/20 dark:text-amber-400"
                >
                  {{ getEffortNotice(item) }}
                </div>
              </SettingCard>
              <SettingCard v-for="item in getApiNumSettings(platform)" :key="item">
                <CustomInput
                  v-model.number="settingForm[item as SettingNames]"
                  :title="t(getLabel(item))"
                  :placeholder="t(getPlaceholder(item))"
                  type="number"
                  :min="getNumericConstraints(item).min"
                  :max="getNumericConstraints(item).max"
                  :step="getNumericConstraints(item).step"
                />
              </SettingCard>
              <SettingCard v-for="item in getApiCheckboxSettings(platform)" :key="item">
                <div class="flex items-center justify-between gap-3 p-2">
                  <div class="flex flex-col gap-1">
                    <label :for="'check-' + item" class="cursor-pointer text-xs font-semibold text-secondary">
                      {{ t(getLabel(item)) }}
                    </label>
                    <span class="text-xs text-secondary/70">
                      {{ t(getPlaceholder(item)) }}
                    </span>
                  </div>
                  <input
                    :id="'check-' + item"
                    v-model="settingForm[item as SettingNames]"
                    type="checkbox"
                    class="h-4 w-4 cursor-pointer"
                  />
                </div>
              </SettingCard>
            </SettingSection>
          </div>

          <!-- MultiAgent Settings -->
          <div
            v-show="currentTab === 'multiagent'"
            class="flex w-full flex-1 flex-col items-center gap-2 bg-bg-secondary p-1"
          >
            <div
              class="flex h-full w-full flex-col gap-2 overflow-auto rounded-md border border-border-secondary p-2 shadow-sm"
            >
              <MultiAgentSettings v-model="multiAgentConfig" />
            </div>
          </div>

          <!-- Quick Actions Settings -->
          <div
            v-show="currentTab === 'quickActions'"
            class="flex w-full flex-1 flex-col items-center gap-2 bg-bg-secondary p-1"
          >
            <div
              class="flex h-full w-full flex-col gap-2 overflow-auto rounded-md border border-border-secondary p-2 shadow-sm"
            >
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <h3 class="text-center text-sm font-semibold text-accent/70">
                  {{ t('quickActions') }}
                </h3>
              </div>
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <p class="text-xs leading-normal font-medium wrap-break-word text-secondary">
                  {{ t('quickActionsDescription') }}
                </p>
              </div>

              <div
                v-for="(slot, idx) in quickActionSlots"
                :key="slot.id"
                class="flex flex-col gap-2 rounded-md border border-border bg-surface p-2 hover:border-accent"
              >
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <input
                      type="checkbox"
                      :checked="slot.enabled"
                      class="h-4 w-4 cursor-pointer"
                      @change="toggleSlotEnabled(slot)"
                    />
                    <component
                      :is="ICON_OPTIONS[slot.icon] || ICON_OPTIONS['Sparkle']"
                      :size="16"
                      class="text-accent"
                    />
                    <span class="text-xs font-semibold text-secondary">
                      {{ slot.name || t('quickActionSlot', { n: idx + 1 }) }}
                    </span>
                  </div>
                  <div class="flex shrink-0 gap-1">
                    <CustomButton
                      :icon="editingSlotId === slot.id ? Save : Edit2"
                      text=""
                      :title="editingSlotId === slot.id ? t('save') : t('edit')"
                      class="border-none bg-surface! p-1.5!"
                      type="secondary"
                      :icon-size="14"
                      @click="toggleEditSlot(slot)"
                    />
                    <CustomButton
                      v-if="isSlotModified(slot)"
                      :icon="RotateCcwIcon"
                      text=""
                      :title="t('reset')"
                      class="border-none bg-surface! p-1.5!"
                      type="secondary"
                      :icon-size="14"
                      @click="resetSlot(slot)"
                    />
                  </div>
                </div>

                <div v-if="editingSlotId === slot.id" class="flex flex-col gap-2 border-t border-t-border pt-2">
                  <label class="text-xs font-semibold text-secondary">{{ t('quickActionName') }}</label>
                  <input
                    v-model="slot.name"
                    class="w-full rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs text-main focus:border-accent focus:outline-none"
                    @input="onSlotFieldChange"
                  />

                  <label class="text-xs font-semibold text-secondary">Icon</label>
                  <div class="flex flex-wrap gap-1.5">
                    <button
                      v-for="(iconComp, iconKey) in ICON_OPTIONS"
                      :key="iconKey"
                      class="rounded-md border p-1.5 transition-all duration-fast"
                      :class="
                        slot.icon === iconKey ? 'border-accent bg-accent/20' : 'border-border hover:border-accent-hover'
                      "
                      @click="setSlotIcon(slot, iconKey)"
                    >
                      <component :is="iconComp" :size="16" class="text-secondary" />
                    </button>
                  </div>

                  <label class="text-xs font-semibold text-secondary">{{ $t('userPrompt') }}</label>
                  <textarea
                    v-model="slot.userPrompt"
                    class="min-h-16 w-full rounded-md border border-border bg-bg-secondary p-2 text-xs text-main focus:border-accent focus:outline-none"
                    rows="3"
                    :placeholder="$t('userPromptPlaceholder')"
                    @input="onSlotFieldChange"
                  />
                </div>

              </div>
            </div>
          </div>

          <!-- Tools Settings -->
          <div
            v-show="currentTab === 'tools'"
            class="w-full flex-1 items-center gap-2 overflow-hidden bg-bg-secondary p-1"
          >
            <!-- Word Tools Section -->
            <div
              class="flex h-full w-full flex-col gap-2 overflow-auto rounded-md border border-border-secondary p-2 shadow-sm"
            >
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <h3 class="text-center text-sm font-semibold text-accent/70">
                  {{ t('wordTools') }}
                </h3>
              </div>
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <p class="bord text-xs leading-normal font-medium wrap-break-word text-secondary">
                  {{ t('wordToolsDescription') }}
                </p>
              </div>
              <!-- Error display -->
              <div
                v-if="toolManifestError"
                class="rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-700 dark:border-red-700 dark:bg-red-900/20 dark:text-red-400"
              >
                {{ toolManifestError }}
                <button class="ml-2 underline" @click="toolManifestError = ''">dismiss</button>
              </div>
              <div class="flex flex-col gap-2">
                <!-- The whole row is one <label>: a single activation path, so
                     clicking the name toggles once instead of twice (which
                     cancelled itself out and made the checkboxes look dead). -->
                <label
                  v-for="tool in wordToolsList"
                  :key="tool.name"
                  class="flex cursor-pointer items-center gap-2 rounded-md border border-border bg-surface p-2 hover:border-accent"
                >
                  <input
                    type="checkbox"
                    :checked="isToolEnabled(tool.name, !tool.isGeneral)"
                    class="h-4 w-4 cursor-pointer"
                    @change="toggleTool(tool.name, !tool.isGeneral)"
                  />
                  <span class="flex flex-col">
                    <span class="text-xs font-semibold text-secondary">{{ tool.name }}</span>
                    <span class="text-xs text-secondary/90">
                      {{ tool.description }}
                    </span>
                  </span>
                </label>
              </div>
            </div>
          </div>

          <!-- MCP Servers Settings -->
          <div
            v-show="currentTab === 'mcp'"
            class="w-full flex-1 items-center gap-2 overflow-hidden bg-bg-secondary p-1"
          >
            <div
              class="flex h-full w-full flex-col gap-2 overflow-auto rounded-md border border-border-secondary p-2 shadow-sm"
            >
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <h3 class="text-center text-sm font-semibold text-accent/70">
                  {{ t('mcpServers') }}
                </h3>
              </div>
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <p class="text-xs leading-normal font-medium wrap-break-word text-secondary">
                  {{ t('mcpServersDescription') }}
                </p>
              </div>

              <!-- Error display -->
              <div
                v-if="mcpError"
                class="rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-700 dark:border-red-700 dark:bg-red-900/20 dark:text-red-400"
              >
                {{ mcpError }}
                <button class="ml-2 underline" @click="mcpError = ''">dismiss</button>
              </div>

              <!-- Add Server Form -->
              <div class="flex flex-col gap-1.5 rounded-md border border-border bg-surface p-2">
                <span class="text-xs font-semibold text-secondary">{{ t('mcpAddServer') }}</span>
                <input
                  v-model="mcpNewName"
                  :placeholder="t('mcpServerName')"
                  class="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs text-main focus:border-accent focus:outline-none"
                />
                <input
                  v-model="mcpNewCommand"
                  :placeholder="t('mcpServerCommand')"
                  class="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs font-mono text-main focus:border-accent focus:outline-none"
                />
                <input
                  v-model="mcpNewArgs"
                  :placeholder="t('mcpServerArgs')"
                  class="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs font-mono text-main focus:border-accent focus:outline-none"
                />
                <input
                  v-model="mcpNewEnv"
                  :placeholder="t('mcpServerEnv')"
                  class="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs font-mono text-main focus:border-accent focus:outline-none"
                />
                <CustomButton
                  :icon="Plus"
                  :text="t('mcpAddServer')"
                  type="primary"
                  class="self-end p-1! text-xs"
                  @click="handleAddMcpServer"
                />
              </div>

              <!-- Server List -->
              <div v-for="server in mcpServers" :key="server.id" class="flex flex-col gap-1.5 rounded-md border border-border bg-surface p-2">
                <div class="flex items-center justify-between">
                  <div class="flex items-center gap-2">
                    <span
                      class="inline-block h-2 w-2 rounded-full"
                      :class="server.status === 'connected' ? 'bg-green-500' : 'bg-gray-400'"
                    />
                    <span class="text-xs font-semibold text-main">{{ server.name }}</span>
                    <span class="text-xs text-secondary/70 font-mono">{{ server.command }} {{ server.args.join(' ') }}</span>
                  </div>
                  <div class="flex gap-1">
                    <CustomButton
                      v-if="server.status === 'disconnected'"
                      :text="t('mcpConnect')"
                      type="primary"
                      class="p-1! text-xs"
                      :disabled="mcpLoading[server.id]"
                      @click="handleConnectMcp(server.id)"
                    />
                    <CustomButton
                      v-else
                      :text="t('mcpDisconnect')"
                      type="secondary"
                      class="p-1! text-xs"
                      :disabled="mcpLoading[server.id]"
                      @click="handleDisconnectMcp(server.id)"
                    />
                    <CustomButton
                      :icon="Trash2"
                      text=""
                      type="secondary"
                      class="border-none! p-1!"
                      :icon-size="14"
                      @click="handleDeleteMcpServer(server.id)"
                    />
                  </div>
                </div>

                <!-- Why the server is down, straight from the backend -->
                <div
                  v-if="server.status !== 'connected' && server.last_error"
                  class="ml-4 rounded-md border border-red-300 bg-red-50 p-1.5 text-xs wrap-break-word text-red-700 dark:border-red-700 dark:bg-red-900/20 dark:text-red-400"
                >
                  {{ t('mcpLastError') }}: {{ server.last_error }}
                </div>

                <!-- Tools list (when connected) -->
                <div v-if="server.status === 'connected' && server.tools.length > 0" class="flex flex-col gap-1 pl-4">
                  <div class="flex items-center justify-between gap-2">
                    <span class="text-xs text-secondary">{{ server.tools.length }} {{ t('mcpToolsDiscovered') }}</span>
                    <div class="flex gap-1">
                      <button
                        class="cursor-pointer rounded border border-border bg-bg-secondary px-1.5 py-0.5 text-xs text-secondary hover:border-accent"
                        @click="setServerToolsEnabled(server, true)"
                      >
                        {{ t('mcpEnableAll') }}
                      </button>
                      <button
                        class="cursor-pointer rounded border border-border bg-bg-secondary px-1.5 py-0.5 text-xs text-secondary hover:border-accent"
                        @click="setServerToolsEnabled(server, false)"
                      >
                        {{ t('mcpDisableAll') }}
                      </button>
                    </div>
                  </div>
                  <label
                    v-for="tool in server.tools"
                    :key="tool.name"
                    class="flex cursor-pointer items-center gap-2 rounded-md border border-border bg-bg-secondary p-1.5 hover:border-accent"
                  >
                    <input
                      type="checkbox"
                      :checked="enabledMcpTools.has(tool.name)"
                      class="h-3.5 w-3.5 cursor-pointer"
                      @change="toggleMcpTool(tool.name)"
                    />
                    <span class="flex flex-col">
                      <span class="text-xs font-semibold text-secondary">{{ tool.original_name }}</span>
                      <span v-if="tool.description" class="text-xs text-secondary/80">{{ tool.description }}</span>
                    </span>
                  </label>
                </div>
                <div v-else-if="server.status === 'connected'" class="pl-4 text-xs text-secondary/70 italic">
                  {{ t('mcpNoTools') }}
                </div>
              </div>

              <!-- Enabled tools no connected server offers. Harmless now (the
                   backend skips them with a warning) but this is where they get
                   cleaned up for good. -->
              <div
                v-if="unavailableMcpTools.length > 0"
                class="flex flex-col gap-1.5 rounded-md border border-border bg-surface p-2"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="text-xs font-semibold text-secondary">
                    {{ t('mcpUnavailableTools') }} ({{ unavailableMcpTools.length }})
                  </span>
                  <button
                    class="cursor-pointer rounded border border-border bg-bg-secondary px-1.5 py-0.5 text-xs text-secondary hover:border-accent"
                    @click="removeAllUnavailableMcpTools"
                  >
                    {{ t('mcpRemoveAllStale') }}
                  </button>
                </div>
                <p class="text-xs leading-normal text-secondary/80">{{ t('mcpUnavailableToolsDescription') }}</p>
                <div
                  v-for="name in unavailableMcpTools"
                  :key="name"
                  class="flex items-center justify-between gap-2 rounded-md border border-border bg-bg-secondary p-1.5"
                >
                  <span class="flex flex-col">
                    <span class="font-mono text-xs text-secondary">{{ name }}</span>
                    <span v-if="ownerOfMcpTool(name)" class="text-xs text-secondary/70">{{ ownerOfMcpTool(name) }}</span>
                  </span>
                  <button
                    class="shrink-0 cursor-pointer rounded border border-border bg-surface px-1.5 py-0.5 text-xs text-secondary hover:border-accent"
                    @click="removeMcpToolFromEnabled(name)"
                  >
                    {{ t('mcpRemoveStale') }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- System Prompts Settings -->
          <div
            v-show="currentTab === 'systemPrompts'"
            class="flex w-full flex-1 flex-col items-center gap-2 bg-bg-secondary p-1"
          >
            <div
              class="flex h-full w-full flex-col gap-2 overflow-auto rounded-md border border-border-secondary p-2 shadow-sm"
            >
              <div class="flex items-center justify-between">
                <h3 class="text-center text-sm font-semibold text-main">
                  {{ t('systemPrompts') }}
                </h3>
                <CustomButton
                  :icon="Plus"
                  text=""
                  :title="t('addSystemPrompt')"
                  class="p-1!"
                  type="secondary"
                  @click="addNewPreset"
                />
              </div>
              <div class="rounded-md border border-border-secondary p-1 shadow-sm">
                <p class="text-xs leading-normal font-medium wrap-break-word text-secondary">
                  {{ t('systemPromptsDescription') }}
                </p>
              </div>

              <div
                v-for="preset in systemPromptPresets"
                :key="preset.id"
                class="rounded-md border border-border bg-surface p-3"
              >
                <div class="flex items-start justify-between">
                  <div class="flex flex-1 flex-wrap items-center gap-2">
                    <input
                      v-if="editingPresetId === preset.id"
                      v-model="editingPreset.name"
                      class="max-w-37.5 min-w-25 flex-1 rounded-md border border-border px-2 py-1 text-sm font-semibold text-secondary focus:border-accent focus:outline-none"
                      @keyup.enter="savePresetEdit"
                    />
                    <span v-else class="text-sm font-semibold text-main">{{ preset.name }}</span>
                  </div>
                  <div class="flex shrink-0 gap-1">
                    <CustomButton
                      type="secondary"
                      :title="t('edit')"
                      :icon="Edit2"
                      class="border-none! bg-surface! p-1.5!"
                      :icon-size="14"
                      text=""
                      @click="startEditPreset(preset)"
                    />
                    <CustomButton
                      class="border-none! bg-surface! p-1.5!"
                      :title="t('delete')"
                      type="secondary"
                      :icon="Trash2"
                      text=""
                      :icon-size="14"
                      @click="deletePreset(preset.id)"
                    />
                  </div>
                </div>

                <div v-if="editingPresetId === preset.id" class="mt-3 border-t border-t-border pt-3">
                  <label class="mb-1 block text-xs font-semibold text-secondary">{{ $t('systemPrompt') }}</label>
                  <textarea
                    v-model="editingPreset.systemPrompt"
                    class="w-full rounded-sm border border-border bg-bg-secondary px-2 py-1 text-sm leading-normal text-main transition-all duration-200 ease-apple focus:border-accent focus:outline-none"
                    rows="4"
                    :placeholder="$t('systemPromptPlaceholder')"
                  />

                  <div class="mt-3 flex gap-2">
                    <CustomButton type="primary" class="flex-1" :text="t('save')" @click="savePresetEdit" />
                    <CustomButton type="secondary" class="flex-1" :text="t('cancel')" @click="cancelPresetEdit" />
                  </div>
                </div>

                <div v-else class="mt-2">
                  <p class="overflow-hidden text-xs font-semibold text-ellipsis text-secondary">
                    {{ preset.systemPrompt.substring(0, 100) }}{{ preset.systemPrompt.length > 100 ? '...' : '' }}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts" setup>
import {
  ArrowLeft,
  Cpu,
  Edit2,
  FolderOpen,
  Globe,
  MessageSquare,
  Plug2,
  Plus,
  RotateCcwIcon,
  Save,
  Trash2,
  Users,
  Wrench,
  X,
  Zap,
} from 'lucide-vue-next'
import { computed, onBeforeMount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import {
  addMcpServer,
  connectMcpServer,
  deleteMcpServer,
  disconnectMcpServer,
  fetchMcpServers,
  type McpServerInfo,
  type McpToolInfo,
} from '@/api/backend'
import {
  CONSERVATIVE_EFFORTS,
  EFFORT_PLATFORMS,
  EFFORT_TIER_ORDER,
  fetchEffortCapability,
  type ModelCapability,
} from '@/api/modelCapabilities'
import {
  activeStreams,
  browseProfileDir,
  profileHostPath,
  profilePath,
  switchProfile,
  toContainerPath,
  toHostPath,
} from '@/api/profile'
import { fetchToolManifest, type ToolManifestEntry } from '@/api/toolManifest'
import { toFrontendName } from '@/api/toolNames'
import type { MultiAgentConfig } from '@/api/types'
import CustomButton from '@/components/CustomButton.vue'
import CustomInput from '@/components/CustomInput.vue'
import MultiAgentSettings from '@/components/MultiAgentSettings.vue'
import SettingCard from '@/components/SettingCard.vue'
import SettingSection from '@/components/SettingSection.vue'
import SingleSelect from '@/components/SingleSelect.vue'
import { getLabel, getPlaceholder, optionLists } from '@/utils/common'
import {
  availableAPIs,
  DEFAULT_QUICK_ACTION_SLOTS,
  getQuickActionSlots,
  getSystemPromptPresets,
  ICON_OPTIONS,
  type QuickActionSlot,
  type SystemPromptPreset,
} from '@/utils/constant'
import { localStorageKey } from '@/utils/enum'
import useSettingForm from '@/utils/settingForm'
import { Setting_Names, SettingNames, settingPreset } from '@/utils/settingPreset'
const { t } = useI18n()
const router = useRouter()
const settingForm = useSettingForm()

const currentTab = ref('provider')

// Local-only ref for navigating provider config panels in Settings.
// This must NOT be tied to settingForm.api, which controls the active
// provider on the main page. Changing this only selects which panel to show.
const settingsProvider = ref(localStorage.getItem(localStorageKey.api) || 'openai')

// Word + general tools list, sourced from the backend tool manifest (`/api/tools`).
// Stays null until fetched; failures surface via toolManifestError in the template
// rather than rendering an empty (and misleading) list.
const toolManifest = ref<ToolManifestEntry[] | null>(null)
const toolManifestError = ref<string>('')
const wordToolsList = computed(() =>
  (toolManifest.value ?? []).map(t => ({
    name: toFrontendName(t.name), // camelCase — the localStorage vocabulary
    description: t.description,
    isGeneral: t.kind === 'server',
  })),
)

const newCustomModel = ref<Record<string, string>>({})

// Quick action slots management
const quickActionSlots = ref<QuickActionSlot[]>(getQuickActionSlots())
const editingSlotId = ref<string>('')

// System prompt presets management
const systemPromptPresets = ref<SystemPromptPreset[]>(getSystemPromptPresets())
const editingPresetId = ref<string>('')
const editingPreset = ref<SystemPromptPreset>({ id: '', name: '', systemPrompt: '' })

// MultiAgent configuration state
const multiAgentConfig = ref<MultiAgentConfig>({
  mode: 'parallel',
  operatingMode: 'combined',
  maxRounds: 3,
  expertFullHistory: false,
  useExpertParallelization: true,
  experts: [
    {
      id: 'expert_1',
      name: 'Expert_1',
      provider: 'openai',
      model: '',
    },
    {
      id: 'expert_2',
      name: 'Expert_2',
      provider: 'anthropic',
      model: '',
    },
    {
      id: 'expert_3',
      name: 'Expert_3',
      provider: 'gemini',
      model: '',
    },
    {
      id: 'expert_4',
      name: 'Expert_4',
      provider: 'openai',
      model: '',
    },
  ],
  overseer: {
    id: 'overseer',
    name: 'Overseer',
    provider: 'anthropic',
    model: '',
  },
})

// Tool enable/disable state
const enabledWordTools = ref<Set<string>>(new Set())
const enabledGeneralTools = ref<Set<string>>(new Set())

// MCP state
const mcpServers = ref<McpServerInfo[]>([])
const enabledMcpTools = ref<Set<string>>(new Set())
// Every MCP tool name ever discovered. Lets Connect auto-enable genuinely new
// tools without resurrecting the ones the user switched off.
const knownMcpTools = ref<Set<string>>(new Set())
const mcpNewName = ref('')
const mcpNewCommand = ref('')
const mcpNewArgs = ref('')
const mcpNewEnv = ref('')
const mcpLoading = ref<Record<string, boolean>>({})
const mcpError = ref<string>('')

const tabs = [
  { id: 'general', label: 'general', defaultLabel: 'General', icon: Globe },
  {
    id: 'provider',
    label: 'apiProvider',
    defaultLabel: 'API Provider',
    icon: Cpu,
  },
  {
    id: 'multiagent',
    label: 'multiAgent',
    defaultLabel: 'Multi-Agent',
    icon: Users,
  },
  {
    id: 'quickActions',
    label: 'quickActions',
    defaultLabel: 'Quick Actions',
    icon: Zap,
  },
  {
    id: 'systemPrompts',
    label: 'systemPrompts',
    defaultLabel: 'System Prompts',
    icon: MessageSquare,
  },
  {
    id: 'tools',
    label: 'tools',
    defaultLabel: 'Tools',
    icon: Wrench,
  },
  {
    id: 'mcp',
    label: 'mcpServers',
    defaultLabel: 'MCP',
    icon: Plug2,
  },
]

const getApiInputSettings = (platform: string) => {
  return Object.keys(settingForm.value).filter(
    key =>
      key.startsWith(platform) && settingPreset[key as SettingNames].type === 'input' && !key.endsWith('CustomModel'),
  )
}

const getNumericConstraints = (item: string): { min: number; max?: number; step: number } => {
  if (item.includes('Temperature')) return { min: 0, max: 2, step: 0.1 }
  if (item.includes('MaxContextTokens')) return { min: 4000, step: 1000 }
  if (item.includes('attachmentCharLimit')) return { min: 500, step: 1000 }
  return { min: 0, step: 1 }
}

const getApiNumSettings = (platform: string) => {
  return Object.keys(settingForm.value).filter(
    key => key.startsWith(platform) && settingPreset[key as SettingNames].type === 'inputNum',
  )
}

const getApiCheckboxSettings = (platform: string) => {
  return Object.keys(settingForm.value).filter(
    key => key.startsWith(platform) && settingPreset[key as SettingNames].type === 'checkbox',
  )
}

const getApiEnumSettings = (platform: string) => {
  return Object.keys(settingForm.value).filter(
    key => key.startsWith(platform) && settingPreset[key as SettingNames].type === 'select' && !key.endsWith('ModelSelect'),
  )
}

// --- Reasoning effort capability (GET /api/model-capabilities) ---
//
// EFFORT_PLATFORMS and EFFORT_TIER_ORDER are imported from @/api/modelCapabilities
// so SettingsPage and MultiAgentSettings stay aligned with providers/effort.py.
// Keyed by platform (not by model), so switching models on the same platform re-fetches.

// null after a fetch failure — a missing entry (undefined) just means "not
// fetched yet", so the dropdown quietly shows the conservative list rather
// than an error banner during the brief window before the first fetch lands.
const modelCapabilities = ref<Record<string, ModelCapability | null>>({})

const effortPlatformFromItem = (item: string): string => item.replace(/ReasoningEffort$/, '')

// Snap a stale stored value (e.g. `max` saved while on Sonnet, model switched
// to Haiku which caps at `high`) to the nearest tier the new ladder actually
// supports, so the form never holds a value the dropdown can't render.
const coerceEffortValue = (platform: string, capability: ModelCapability) => {
  const key = `${platform}ReasoningEffort` as SettingNames
  const ladder = capability.supported_efforts
  if (ladder.length === 0) return // control is hidden entirely; nothing to coerce
  const current = settingForm.value[key] as string
  if (ladder.includes(current)) return

  // Nearest LOWER supported tier first (so `max` -> `high`), then nearest
  // higher, then the model's default. This deliberately mirrors the backend
  // clamp in providers/effort.py, so the value shown here is the value that
  // will actually be sent.
  const idx = EFFORT_TIER_ORDER.indexOf(current)
  let next = ''
  if (idx !== -1) {
    for (let i = idx - 1; i >= 0 && !next; i--) {
      if (ladder.includes(EFFORT_TIER_ORDER[i])) next = EFFORT_TIER_ORDER[i]
    }
    for (let i = idx + 1; i < EFFORT_TIER_ORDER.length && !next; i++) {
      if (ladder.includes(EFFORT_TIER_ORDER[i])) next = EFFORT_TIER_ORDER[i]
    }
  }
  if (!next) next = ladder.includes(capability.default_effort) ? capability.default_effort : ladder[0]
  ;(settingForm.value as any)[key] = next
}

// A failed fetch must degrade to the conservative ladder + a notice — it must
// NOT throw out of a watcher/lifecycle hook and break the rest of Settings.
const loadEffortCapability = async (platform: string) => {
  const model = (settingForm.value[`${platform}ModelSelect` as SettingNames] as string) || ''
  if (!model) return
  try {
    const capability = await fetchEffortCapability(platform, model)
    modelCapabilities.value[platform] = capability
    coerceEffortValue(platform, capability)
  } catch (error) {
    console.error(`[Settings] Failed to load model capabilities for ${platform}:`, error)
    modelCapabilities.value[platform] = null
  }
}

const getEnumSettingOptions = (item: string): string[] => {
  if (item.endsWith('ReasoningEffort')) {
    const capability = modelCapabilities.value[effortPlatformFromItem(item)]
    return capability?.supported_efforts.length ? capability.supported_efforts : CONSERVATIVE_EFFORTS
  }
  return (settingPreset[item as SettingNames] as any).optionList || []
}

// Hides the effort dropdown entirely when the confirmed ladder is empty
// (model has no reasoning tiers at all, e.g. gpt-4.1).
const isEffortHidden = (item: string): boolean => {
  if (!item.endsWith('ReasoningEffort')) return false
  const capability = modelCapabilities.value[effortPlatformFromItem(item)]
  return capability?.supported_efforts.length === 0
}

// Notice shown under the dropdown when we couldn't confirm the model's real
// capabilities (inferred/fallback source, or a fetch failure), or when the
// user's hand-edited model_efforts.json has a malformed entry for this model.
const getEffortNotice = (item: string): string => {
  if (!item.endsWith('ReasoningEffort')) return ''
  const capability = modelCapabilities.value[effortPlatformFromItem(item)]
  if (capability === null) return t('modelCapabilitiesNotice')
  if (!capability) return ''
  if (capability.warnings.length) return capability.warnings.join(' ')
  if (capability.source === 'inferred' || capability.source === 'fallback') return t('modelCapabilitiesNotice')
  return ''
}

const getCustomModelsKey = (platform: string): SettingNames | null => {
  const key = `${platform}CustomModels` as SettingNames
  return settingPreset[key] ? key : null
}

// Custom models live on the shared reactive settingForm singleton (key
// `${platform}CustomModels`). Reading/writing through it means add/remove
// propagates instantly to HomePage and MultiAgentSettings without a restart.
// The deep watcher in addWatch() persists settingForm changes via saveFunc.
const getCustomModelsList = (platform: string): string[] => {
  const key = getCustomModelsKey(platform)
  return key ? ((settingForm.value[key] as string[]) ?? []) : []
}

const addCustomModel = (platform: string) => {
  const model = newCustomModel.value[platform]?.trim()
  if (!model) return

  const key = getCustomModelsKey(platform)
  if (!key) return

  const current = (settingForm.value[key] as string[]) ?? []
  if (!current.includes(model)) {
    ;(settingForm.value as any)[key] = [...current, model]
    newCustomModel.value[platform] = ''
  }
}

const removeCustomModel = (platform: string, model: string) => {
  const key = getCustomModelsKey(platform)
  if (!key) return

  ;(settingForm.value as any)[key] = ((settingForm.value[key] as string[]) ?? []).filter(m => m !== model)

  // If the removed model was selected, switch to first available
  const selectKey = `${platform}ModelSelect` as SettingNames
  if (settingForm.value[selectKey] === model) {
    const options = getMergedModelOptions(platform)
    if (options.length > 0) {
      ;(settingForm.value as any)[selectKey] = options[0]
    }
  }
}

const getMergedModelOptions = (platform: string) => {
  const selectKey = `${platform}ModelSelect` as SettingNames
  const presetOptions = settingPreset[selectKey]?.optionList || []
  const customModels = getCustomModelsList(platform)

  return [...customModels, ...presetOptions]
}

const hasCustomModelsSupport = (platform: string) => {
  return getCustomModelsKey(platform) !== null
}

const addWatch = () => {
  Setting_Names.forEach(key => {
    watch(
      () => settingForm.value[key],
      () => {
        if (settingPreset[key].saveFunc) {
          ;(settingPreset[key] as any).saveFunc(settingForm.value[key])
          console.log(`Saved setting ${key} via custom saveFunc with value: ${settingForm.value[key]}`)
          return
        }
        localStorage.setItem(settingPreset[key].saveKey || key, settingForm.value[key] as string)
        console.log(`Saved setting ${key} to localStorage with value: ${settingForm.value[key]}`)
      },
      { deep: true },
    )
  })
}

// --- Quick Action Slots ---

const saveQuickActionSlots = () => {
  localStorage.setItem('quickActionSlots', JSON.stringify(quickActionSlots.value))
}

const toggleSlotEnabled = (slot: QuickActionSlot) => {
  slot.enabled = !slot.enabled
  saveQuickActionSlots()
}

const toggleEditSlot = (slot: QuickActionSlot) => {
  editingSlotId.value = editingSlotId.value === slot.id ? '' : slot.id
}

const onSlotFieldChange = () => {
  saveQuickActionSlots()
}

const setSlotIcon = (slot: QuickActionSlot, iconKey: string) => {
  slot.icon = iconKey
  saveQuickActionSlots()
}

const isSlotModified = (slot: QuickActionSlot): boolean => {
  const def = DEFAULT_QUICK_ACTION_SLOTS.find(d => d.id === slot.id)
  if (!def) return slot.name.trim() !== '' || slot.userPrompt.trim() !== ''
  return (
    slot.name !== def.name ||
    slot.icon !== def.icon ||
    slot.userPrompt !== def.userPrompt ||
    slot.enabled !== def.enabled
  )
}

const resetSlot = (slot: QuickActionSlot) => {
  const def = DEFAULT_QUICK_ACTION_SLOTS.find(d => d.id === slot.id)
  if (def) {
    Object.assign(slot, { ...def })
  } else {
    slot.name = ''
    slot.userPrompt = ''
    slot.icon = 'Sparkle'
    slot.enabled = false
  }
  saveQuickActionSlots()
  editingSlotId.value = ''
}

// --- System Prompt Presets ---

const saveSystemPromptPresets = () => {
  localStorage.setItem('systemPromptPresets', JSON.stringify(systemPromptPresets.value))
}

const addNewPreset = () => {
  const preset: SystemPromptPreset = {
    id: `sp_${Date.now()}`,
    name: `Preset ${systemPromptPresets.value.length + 1}`,
    systemPrompt: '',
  }
  systemPromptPresets.value.push(preset)
  saveSystemPromptPresets()
  startEditPreset(preset)
}

const startEditPreset = (preset: SystemPromptPreset) => {
  editingPresetId.value = preset.id
  editingPreset.value = { ...preset }
}

const savePresetEdit = () => {
  const index = systemPromptPresets.value.findIndex(p => p.id === editingPresetId.value)
  if (index !== -1) {
    systemPromptPresets.value[index] = { ...editingPreset.value }
    saveSystemPromptPresets()
  }
  editingPresetId.value = ''
}

const cancelPresetEdit = () => {
  editingPresetId.value = ''
}

const deletePreset = (id: string) => {
  const index = systemPromptPresets.value.findIndex(p => p.id === id)
  if (index !== -1) {
    systemPromptPresets.value.splice(index, 1)
    saveSystemPromptPresets()
  }
  // If deleted preset was active, clear the selection
  if (localStorage.getItem('activeSystemPromptId') === id) {
    localStorage.removeItem('activeSystemPromptId')
  }
}

// Whether each set still needs its "enable everything" default applied. Set
// synchronously by loadToolPreferences() when there's no usable stored value;
// resolved once the manifest arrives (applyManifestDefaults), never before —
// populating from an empty/unavailable manifest would silently wipe out a
// pre-existing selection or persist an empty set.
let wordToolsNeedDefault = false
let generalToolsNeedDefault = false

const loadToolPreferences = () => {
  const wordTools = localStorage.getItem('enabledWordTools')
  const generalTools = localStorage.getItem('enabledGeneralTools')

  if (wordTools) {
    try {
      enabledWordTools.value = new Set(JSON.parse(wordTools))
    } catch {
      wordToolsNeedDefault = true
    }
  } else {
    wordToolsNeedDefault = true
  }

  if (generalTools) {
    try {
      enabledGeneralTools.value = new Set(JSON.parse(generalTools))
    } catch {
      generalToolsNeedDefault = true
    }
  } else {
    generalToolsNeedDefault = true
  }
}

// Applies the "enable everything" default from the manifest, but only for
// whichever set(s) had no usable stored value. Runs after fetchToolManifest()
// resolves in onBeforeMount; never runs at all if the fetch fails, so a
// missing manifest leaves stored preferences untouched (see task spec).
const applyManifestDefaults = (manifest: ToolManifestEntry[]) => {
  let changed = false
  if (wordToolsNeedDefault) {
    enabledWordTools.value = new Set(manifest.filter(t => t.kind === 'client').map(t => toFrontendName(t.name)))
    wordToolsNeedDefault = false
    changed = true
  }
  if (generalToolsNeedDefault) {
    enabledGeneralTools.value = new Set(manifest.filter(t => t.kind === 'server').map(t => toFrontendName(t.name)))
    generalToolsNeedDefault = false
    changed = true
  }
  if (changed) saveToolPreferences()
}

const saveToolPreferences = () => {
  localStorage.setItem('enabledWordTools', JSON.stringify([...enabledWordTools.value]))
  localStorage.setItem('enabledGeneralTools', JSON.stringify([...enabledGeneralTools.value]))
}

const toggleTool = (toolName: string, isWordTool: boolean) => {
  if (isWordTool) {
    if (enabledWordTools.value.has(toolName)) {
      enabledWordTools.value.delete(toolName)
    } else {
      enabledWordTools.value.add(toolName)
    }
  } else {
    if (enabledGeneralTools.value.has(toolName)) {
      enabledGeneralTools.value.delete(toolName)
    } else {
      enabledGeneralTools.value.add(toolName)
    }
  }
  saveToolPreferences()
}

const isToolEnabled = (toolName: string, isWordTool: boolean): boolean => {
  return isWordTool ? enabledWordTools.value.has(toolName) : enabledGeneralTools.value.has(toolName)
}

// --- MCP Server Management ---

/** Read a localStorage key holding a JSON array of strings; [] on anything else. */
const readStringSet = (key: string): Set<string> => {
  const stored = localStorage.getItem(key)
  if (!stored) return new Set()
  try {
    const parsed = JSON.parse(stored)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(parsed.filter((n: unknown): n is string => typeof n === 'string' && n.length > 0))
  } catch {
    return new Set()
  }
}

const loadMcpToolPreferences = () => {
  enabledMcpTools.value = readStringSet('enabledMcpTools')
  knownMcpTools.value = readStringSet('knownMcpTools')
}

const saveMcpToolPreferences = () => {
  localStorage.setItem('enabledMcpTools', JSON.stringify([...enabledMcpTools.value]))
  localStorage.setItem('knownMcpTools', JSON.stringify([...knownMcpTools.value]))
}

const toggleMcpTool = (toolName: string) => {
  if (enabledMcpTools.value.has(toolName)) {
    enabledMcpTools.value.delete(toolName)
  } else {
    enabledMcpTools.value.add(toolName)
  }
  knownMcpTools.value.add(toolName)
  saveMcpToolPreferences()
}

/** Enable or disable every tool of one server in a single click. */
const setServerToolsEnabled = (server: McpServerInfo, enabled: boolean) => {
  for (const tool of server.tools) {
    if (enabled) {
      enabledMcpTools.value.add(tool.name)
    } else {
      enabledMcpTools.value.delete(tool.name)
    }
    knownMcpTools.value.add(tool.name)
  }
  saveMcpToolPreferences()
}

/**
 * Enabled tool names no connected server currently offers. These are what used
 * to wedge every request (the backend raised on them); they are now skipped with
 * a warning, and this list is the UI escape hatch to clear them for good.
 */
const unavailableMcpTools = computed(() => {
  const available = new Set<string>()
  for (const server of mcpServers.value) {
    if (server.status !== 'connected') continue
    for (const tool of server.tools) available.add(tool.name)
  }
  return [...enabledMcpTools.value].filter(name => !available.has(name)).sort()
})

/** Server this stale tool name came from, by tool prefix — '' when unknown. */
const ownerOfMcpTool = (toolName: string): string => {
  const owner = mcpServers.value.find(s => s.tool_prefix && toolName.startsWith(s.tool_prefix))
  return owner ? owner.name : ''
}

const removeMcpToolFromEnabled = (toolName: string) => {
  enabledMcpTools.value.delete(toolName)
  knownMcpTools.value.delete(toolName)
  saveMcpToolPreferences()
}

const removeAllUnavailableMcpTools = () => {
  for (const name of unavailableMcpTools.value) {
    enabledMcpTools.value.delete(name)
    knownMcpTools.value.delete(name)
  }
  saveMcpToolPreferences()
}

const loadMcpServers = async () => {
  try {
    mcpServers.value = await fetchMcpServers()
  } catch (e: any) {
    mcpError.value = e.message
  }
}

const handleAddMcpServer = async () => {
  if (!mcpNewName.value.trim() || !mcpNewCommand.value.trim()) return
  mcpError.value = ''

  // Parse env vars from "KEY=VALUE" lines
  const env: Record<string, string> = {}
  for (const line of mcpNewEnv.value.split('\n').concat(mcpNewEnv.value.split(','))) {
    const trimmed = line.trim()
    if (!trimmed || !trimmed.includes('=')) continue
    const eqIdx = trimmed.indexOf('=')
    env[trimmed.slice(0, eqIdx).trim()] = trimmed.slice(eqIdx + 1).trim()
  }

  try {
    await addMcpServer({
      name: mcpNewName.value.trim(),
      command: mcpNewCommand.value.trim(),
      args: mcpNewArgs.value.trim() ? mcpNewArgs.value.trim().split(/\s+/) : [],
      env,
    })
    mcpNewName.value = ''
    mcpNewCommand.value = ''
    mcpNewArgs.value = ''
    mcpNewEnv.value = ''
    await loadMcpServers()
  } catch (e: any) {
    mcpError.value = e.message
  }
}

const handleDeleteMcpServer = async (serverId: string) => {
  mcpError.value = ''
  try {
    // The delete endpoint reports the server's tool-name prefix, so stale names
    // can be pruned even when the server was never connected in this session
    // (server.tools is empty then, which is why deletion used to leave the
    // enabled names behind and break every subsequent request).
    const toolPrefix = await deleteMcpServer(serverId)
    if (toolPrefix) {
      for (const name of [...enabledMcpTools.value]) {
        if (name.startsWith(toolPrefix)) enabledMcpTools.value.delete(name)
      }
      for (const name of [...knownMcpTools.value]) {
        if (name.startsWith(toolPrefix)) knownMcpTools.value.delete(name)
      }
      saveMcpToolPreferences()
    }
  } catch (e: any) {
    mcpError.value = e.message
  } finally {
    // Always refresh — on failure the list must show what the backend really has.
    await loadMcpServers()
  }
}

const handleConnectMcp = async (serverId: string) => {
  mcpError.value = ''
  mcpLoading.value[serverId] = true
  try {
    const tools = await connectMcpServer(serverId)
    // Auto-enable tools we have never seen before; a tool the user deliberately
    // switched off stays off across reconnects.
    for (const tool of tools) {
      if (!knownMcpTools.value.has(tool.name)) enabledMcpTools.value.add(tool.name)
      knownMcpTools.value.add(tool.name)
    }
    saveMcpToolPreferences()
  } catch (e: any) {
    mcpError.value = e.message
  } finally {
    mcpLoading.value[serverId] = false
    await loadMcpServers()
  }
}

const handleDisconnectMcp = async (serverId: string) => {
  mcpError.value = ''
  mcpLoading.value[serverId] = true
  try {
    // Enabled tools are left alone: disconnecting is temporary, and the backend
    // now skips unavailable tools with a warning instead of failing the request.
    // Reconnecting restores exactly the selection the user had.
    await disconnectMcpServer(serverId)
  } catch (e: any) {
    mcpError.value = e.message
  } finally {
    mcpLoading.value[serverId] = false
    await loadMcpServers()
  }
}

// MultiAgent configuration persistence
const loadMultiAgentConfig = () => {
  const stored = localStorage.getItem('multiAgentConfig')
  if (stored) {
    try {
      const parsed = JSON.parse(stored)
      // Migrate: ensure operatingMode and boolean flags exist
      if (!parsed.operatingMode) {
        parsed.operatingMode = 'combined'
      }
      if (parsed.useExpertParallelization === undefined) {
        parsed.useExpertParallelization = true
      }
      if (parsed.expertFullHistory === undefined) {
        parsed.expertFullHistory = false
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
      multiAgentConfig.value = parsed
    } catch (error) {
      console.error('Error loading multi-agent config:', error)
    }
  }
}

const saveMultiAgentConfig = () => {
  localStorage.setItem('multiAgentConfig', JSON.stringify(multiAgentConfig.value))
}

// Watch for config changes
watch(
  multiAgentConfig,
  () => {
    saveMultiAgentConfig()
  },
  { deep: true },
)

// Profile folder picker — the input/browser show HOST paths (Windows paths
// the user understands). On submit we translate back to the container path
// before POSTing. In source mode the two are identical.
const profilePathInput = ref<string>(toHostPath(profilePath.value || ''))
watch(profilePath, newPath => {
  profilePathInput.value = toHostPath(newPath)
})

async function applyProfileSwitch() {
  const target = toContainerPath(profilePathInput.value.trim())
  if (!target || target === profilePath.value) return
  try {
    await switchProfile(target)
    // switchProfile reloads the page; no further code runs here.
  } catch (err) {
    console.error('[Settings] Profile switch failed:', err)
    alert(err instanceof Error ? err.message : String(err))
  }
}

// Server-side directory browser state. We keep CONTAINER paths internally
// (the backend works with those) but render entries with their host names.
const fileBrowser = ref({
  isOpen: false,
  currentPath: '',
  currentDisplay: '',
  parentPath: null as string | null,
  entries: [] as { name: string; path: string; is_dir: boolean }[],
})

const navigateDir = async (path: string) => {
  const result = await browseProfileDir(path)
  fileBrowser.value = {
    isOpen: true,
    currentPath: result.current_path,
    currentDisplay: toHostPath(result.current_path),
    parentPath: result.parent_path,
    entries: result.entries,
  }
}

const selectDbFile = (path: string) => {
  profilePathInput.value = toHostPath(path)
  fileBrowser.value.isOpen = false
}

const browseDbFile = async () => {
  try {
    await navigateDir(profilePath.value || '')
  } catch (err) {
    console.error('[Settings] Failed to open directory browser:', err)
    alert(err instanceof Error ? err.message : String(err))
  }
}

// Model values change discretely (custom models are added via a button then
// selected), so no debounce is needed on these watchers.
EFFORT_PLATFORMS.forEach(platform => {
  watch(
    () => settingForm.value[`${platform}ModelSelect` as SettingNames],
    () => loadEffortCapability(platform),
  )
})
watch(settingsProvider, newPlatform => {
  if (EFFORT_PLATFORMS.includes(newPlatform)) loadEffortCapability(newPlatform)
})

onBeforeMount(async () => {
  loadToolPreferences()
  loadMcpToolPreferences()
  loadMultiAgentConfig()
  loadMcpServers()

  if (EFFORT_PLATFORMS.includes(settingsProvider.value)) loadEffortCapability(settingsProvider.value)

  addWatch()

  // Manifest failure must not blank the rest of Settings — caught locally so
  // the error surfaces in the Tools tab (toolManifestError) instead of
  // propagating out of the lifecycle hook.
  try {
    const manifest = await fetchToolManifest()
    toolManifest.value = manifest
    applyManifestDefaults(manifest)
  } catch (error) {
    console.error('[Settings] Failed to load tool manifest:', error)
    toolManifestError.value = error instanceof Error ? error.message : String(error)
  }
})

function backToHome() {
  router.push('/')
}
</script>

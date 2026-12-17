/**
 * Word tool enablement reconciliation (`enabledWordTools` + `knownWordTools`).
 *
 * Mirrors the `knownMcpTools` pattern: when an app upgrade ships new built-in
 * Word tools, existing users automatically get the newly added tools enabled
 * without resurrecting older tools they deliberately switched off.
 */

export const LEGACY_28_WORD_TOOLS: readonly string[] = [
  'getSelectedText',
  'getDocumentContent',
  'getDocumentProperties',
  'getRangeInfo',
  'getTableInfo',
  'findText',
  'findAndSelectText',
  'selectBetweenText',
  'selectText',
  'goToBookmark',
  'insertText',
  'replaceSelectedText',
  'appendText',
  'insertParagraph',
  'deleteText',
  'searchAndReplace',
  'searchAndReplaceInSelection',
  'formatText',
  'clearFormatting',
  'setParagraphFormat',
  'setStyle',
  'insertTable',
  'insertList',
  'insertPageBreak',
  'insertImage',
  'insertBookmark',
  'insertContentControl',
  'insertComment',
]

function parseStringArray(raw: string | null): string[] | null {
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return null
    return parsed.filter((item: unknown): item is string => typeof item === 'string' && item.length > 0)
  } catch {
    return null
  }
}

/**
 * Resolve the active set of enabled Word tools against the full current list,
 * auto-enabling any genuinely new tools not present in `knownWordTools` while
 * preserving the user's opt-outs on previously known tools.
 */
export function reconcileEnabledWordTools(allWordTools: readonly string[]): string[] {
  const allSet = new Set(allWordTools)
  const storedEnabled = parseStringArray(localStorage.getItem('enabledWordTools'))

  if (storedEnabled === null) {
    // Fresh install or corrupt value: default everything enabled.
    localStorage.setItem('knownWordTools', JSON.stringify([...allWordTools]))
    return [...allWordTools]
  }

  const storedKnown = parseStringArray(localStorage.getItem('knownWordTools'))
  // Existing profile predating `knownWordTools`: treat the legacy 28 tools as
  // already known so user opt-outs stay off while new Tier 3 tools auto-enable.
  const knownSet = new Set<string>(storedKnown ?? LEGACY_28_WORD_TOOLS)
  const enabledSet = new Set<string>(storedEnabled.filter(name => allSet.has(name)))

  let changed = storedKnown === null
  for (const name of allWordTools) {
    if (!knownSet.has(name)) {
      enabledSet.add(name)
      knownSet.add(name)
      changed = true
    }
  }

  const result = allWordTools.filter(name => enabledSet.has(name))
  if (changed) {
    localStorage.setItem('enabledWordTools', JSON.stringify(result))
    localStorage.setItem('knownWordTools', JSON.stringify([...allWordTools]))
  }
  return result
}

import { getBackendUrl } from '@/api/config'

/**
 * Word's `body.search()` / `range.search()` hard-rejects strings longer than
 * 255 characters (`SearchStringInvalidOrTooLong`). Stay safely below that cap
 * when constructing search anchors.
 */
export const MAX_SEARCH_LEN = 200

/**
 * Check whether a Word JavaScript API requirement set is supported by the
 * current host (e.g. `WordApi 1.6`, `WordApiDesktop 1.4`). Returns `false`
 * safely outside Word or when the host does not advertise the set.
 */
export function isWordApiSupported(
  setName: 'WordApi' | 'WordApiDesktop' | 'WordApiOnline',
  version: string,
): boolean {
  try {
    return Boolean(typeof Office !== 'undefined' && Office.context?.requirements?.isSetSupported?.(setName, version))
  } catch {
    return false
  }
}

/**
 * Render an Office.js failure into a message the LLM can actually act on.
 *
 * `OfficeExtension.Error.message` is frequently just "GeneralException", which
 * tells the agent (and us) nothing. The useful detail lives in `debugInfo`:
 * `code` names the failure class, `errorLocation` names the API that rejected,
 * and `statement` / `surroundingStatements` pinpoint the failing call inside
 * the batch. Office.js documents those two as never containing document data.
 *
 * `debugInfo.fullStatements` is deliberately NOT included: the typings warn it
 * carries "any potentially-sensitive information that was specified in the
 * request" — i.e. the user's document text — and this string is sent to the LLM.
 */
export function formatOfficeError(err: any): string {
  if (!err) return 'Error: Unknown error'

  const parts: string[] = [err.message || err.name || 'Unknown error']
  const info = err.debugInfo

  if (err.code && err.code !== err.message) parts.push(`code=${err.code}`)
  if (info?.errorLocation) parts.push(`at ${info.errorLocation}`)
  if (info?.message && info.message !== err.message) parts.push(`detail: ${info.message}`)
  if (info?.statement) parts.push(`failing statement: ${info.statement}`)
  if (info?.surroundingStatements?.length) {
    parts.push(`context: ${info.surroundingStatements.join(' | ')}`)
  }
  if (typeof info?.innerError === 'string') parts.push(`inner: ${info.innerError}`)
  else if (info?.innerError?.message) parts.push(`inner: ${info.innerError.message}`)

  return `Error: ${parts.join(' — ')}`
}

/**
 * Sanitize text returned from Word's body.text / range.text.
 * Converts Word-specific control characters to standard equivalents so LLMs
 * receive clean, predictable text.
 */
function sanitizeWordText(text: string): string {
  return text
    .replace(/\u000b/g, '\n') // vertical tab (in-cell line break) -> newline
    .replace(/\r\n/g, '\n') // Windows CRLF -> LF
    .replace(/\r/g, '\n') // remaining CR -> LF
    .replace(/[\x00-\x08\x0c\x0e-\x1f\x7f]/g, '') // strip C0 controls except \t(\x09) and \n(\x0a)
}

/**
 * Strip unambiguous markdown syntax from text before Word insertion.
 * LLMs sometimes emit markdown despite explicit "no markdown" instructions.
 * Only runs on text >= 150 chars (short text is never markdown dumps).
 * Only strips patterns with near-zero false-positive risk.
 */
export function stripMarkdown(text: string): string {
  if (text.length < 150) return text

  const original = text
  const lines = text.split('\n')
  const result: string[] = []
  let inCodeFence = false

  for (const line of lines) {
    // Code fences: ```lang or ~~~ — drop fence lines, keep content
    if (/^\s*(`{3,}|~{3,})/.test(line)) {
      inCodeFence = !inCodeFence
      continue
    }
    if (inCodeFence) {
      result.push(line)
      continue
    }

    // Horizontal rules: ---, ***, ___ (3+ repeated, optionally spaced)
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) continue

    let stripped = line

    // Heading markers: ^#{1,6} text → text
    stripped = stripped.replace(/^(\s*)#{1,6}\s+/, '$1')

    // Images: ![alt](url) → alt (before links to avoid partial match)
    stripped = stripped.replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')

    // Links: [text](url) → text
    stripped = stripped.replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')

    // Strikethrough: ~~text~~ → text
    stripped = stripped.replace(/~~(.+?)~~/g, '$1')

    // Bold+italic: ***text*** or ___text___ → text (guard underscore against identifiers)
    stripped = stripped.replace(/\*{3}(.+?)\*{3}/g, '$1')
    stripped = stripped.replace(/(?<![A-Za-z0-9_])_{3}(.+?)_{3}(?![A-Za-z0-9_])/g, '$1')

    // Bold: **text** or __multi word__ → text (require space inside __...__ to protect Python __init__ / dunder identifiers)
    stripped = stripped.replace(/\*{2}(.+?)\*{2}/g, '$1')
    stripped = stripped.replace(/(?<![A-Za-z0-9_])_{2}(?!_)([^_]*\s[^_]*?)(?<!_)_{2}(?![A-Za-z0-9_])/g, '$1')

    result.push(stripped)
  }

  const cleaned = result.join('\n')
  if (cleaned !== original) {
    console.warn(
      '[WordTools] Stripped markdown from tool argument.\n  Before:',
      original.slice(0, 200),
      '\n  After:',
      cleaned.slice(0, 200),
    )
  }
  return cleaned
}

interface ProxiedImage {
  base64: string
  /** Content type actually handed to Word (always one Word can decode). */
  contentType: string
  /** Content type the origin server served, before any transcoding. */
  sourceContentType: string
  converted: boolean
}

/** Formats Word's inline-picture decoder handles. Mirrors WORD_NATIVE_TYPES in image_proxy.py. */
const WORD_NATIVE_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/tiff'])

/** Fetch a remote image through the backend proxy. Throws with the backend's own message. */
async function fetchImageViaProxy(imageUrl: string): Promise<ProxiedImage> {
  const endpoint = `${getBackendUrl()}/api/proxy/image?url=${encodeURIComponent(imageUrl)}`
  let res: Response
  try {
    res = await fetch(endpoint)
  } catch (e) {
    throw new Error(`backend image proxy unreachable at ${endpoint} (${(e as Error).message})`)
  }
  if (!res.ok) {
    let detail = await res.text()
    try {
      detail = JSON.parse(detail).detail ?? detail
    } catch {
      // Not JSON — the raw body is the best detail available.
    }
    throw new Error(detail)
  }
  return res.json()
}

async function blobToBase64(blob: Blob): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onloadend = () => resolve((reader.result as string).split(',')[1])
    reader.onerror = () => reject(reader.error ?? new Error('Could not read the image data'))
    reader.readAsDataURL(blob)
  })
}

/**
 * Resolve an image URL to base64 Word can decode, trying the browser first and
 * the backend proxy second.
 *
 * Neither route alone is sufficient, and the two fail on disjoint sets of hosts:
 *   - The browser fetch is blocked by CORS (most image hosts send no
 *     `Access-Control-Allow-Origin`) and by hotlink protection.
 *   - The backend fetch is blocked by hosts that refuse server-side clients on
 *     principle — Wikimedia answers 403 with a link to its robot policy, while
 *     serving the same file to a browser without complaint.
 * Trying the browser first also keeps the common case off the server entirely.
 *
 * The proxy is used regardless when the browser gets a format Word cannot
 * decode (WEBP, AVIF), since only the backend can transcode it to PNG.
 */
async function fetchImageAsBase64(imageUrl: string): Promise<ProxiedImage> {
  let directError = ''
  try {
    const response = await fetch(imageUrl)
    if (!response.ok) throw new Error(`HTTP ${response.status} ${response.statusText}`)
    const blob = await response.blob()
    const type = blob.type.split(';')[0].trim().toLowerCase()
    if (WORD_NATIVE_IMAGE_TYPES.has(type)) {
      return {
        base64: await blobToBase64(blob),
        contentType: type,
        sourceContentType: type,
        converted: false,
      }
    }
    directError = `direct fetch returned ${type || 'an unknown type'}, which Word cannot decode`
  } catch (e) {
    directError = (e as Error).message
  }

  console.warn(`[WordTools] Direct image fetch fell back to the backend proxy: ${directError}`)
  try {
    return await fetchImageViaProxy(imageUrl)
  } catch (e) {
    throw new Error(
      `Could not load image "${imageUrl}". Browser fetch: ${directError}. ` +
        `Backend proxy: ${(e as Error).message}`,
    )
  }
}

/**
 * Normalize line endings, including literal two-character \n sequences that
 * LLMs sometimes emit instead of real newline characters, without corrupting
 * Windows file paths (e.g. `C:\new_folder\notes.txt`).
 */
export function normalizeLineBreaks(text: string): string {
  return text
    .replace(/\r\n/g, '\n') // Windows CRLF → LF
    .replace(/\r/g, '\n') // old Mac CR → LF
    .replace(/(?<![A-Za-z]:)(?<![A-Za-z]:\\[^\s]*)(?<!\\)\\n/g, '\n') // literal \n → newline (skip Windows paths & \\n)
}

/**
 * Insert text into a Word range, splitting on \n to create proper paragraphs,
 * and return a collapsed range at the end of the inserted content so the caller
 * can park the cursor there.
 *
 * Each extra line is chained off the paragraph before it. Anchoring them all to
 * the original `range` instead — which an earlier version did — inserts every
 * new paragraph immediately after that same fixed point, so the lines come out
 * reversed and line 1 is left stranded at the far end of the run.
 *
 * keepStyle=false (default): subsequent paragraphs reset to Normal to prevent
 * heading style bleeding. keepStyle=true: style inherits from first paragraph.
 */
export async function insertTextSafe(
  context: Word.RequestContext,
  range: Word.Range,
  text: string,
  location: Word.InsertLocation,
  keepStyle = false,
): Promise<Word.Range> {
  const lines = normalizeLineBreaks(text).split('\n')
  const firstRange = range.insertText(lines[0], location)

  const created: Word.Paragraph[] = []
  let previous: Word.Paragraph | null = null
  for (let i = 1; i < lines.length; i++) {
    const para: Word.Paragraph = previous
      ? previous.insertParagraph(lines[i], 'After')
      : firstRange.insertParagraph(lines[i], 'After')
    if (!keepStyle) para.styleBuiltIn = 'Normal'
    created.push(para)
    previous = para
  }

  // Line 1 either merged into an existing paragraph (cursor sitting inside
  // text) or became a paragraph of its own (Word starts a new item when the
  // cursor is at the end of a list item). Only the second case is ours to
  // detach, and a paragraph whose entire text is the line we just wrote cannot
  // be holding anything that existed before.
  const firstParas = firstRange.paragraphs
  firstParas.load('items/text,items/isListItem')
  await context.sync()
  const ownFirst: Word.Paragraph[] = []
  const firstLine = lines[0].trim()
  if (firstLine.length > 0) {
    for (const p of firstParas.items) {
      if (sanitizeWordText(p.text).trim() === firstLine) ownFirst.push(p)
    }
  }

  await detachFromInheritedList(context, [...ownFirst, ...created])

  const last = previous ?? ownFirst[ownFirst.length - 1]
  return last ? last.getRange('End') : firstRange.getRange('End')
}

/**
 * Resolve the paragraph a block-level insertion should hang off.
 *
 * Paragraphs, lists, tables, page breaks and pictures are block content: they
 * cannot live inside another paragraph. Asking Word to put one "After" a range
 * that covers only part of a paragraph makes it split that paragraph at the
 * range end and wedge the block into the gap — select three words of a sentence
 * and insert a paragraph, and the sentence is torn in two with the new content
 * (and everything inserted after it) sitting in the middle.
 *
 * Anchoring to the containing paragraph instead is what the tool contracts
 * promise: "after the cursor" means after the paragraph the cursor is in.
 * Syncs once; the caller still owns the final sync.
 */
export async function getBlockAnchor(
  context: Word.RequestContext,
  range: Word.Range,
  location: string,
): Promise<Word.Paragraph> {
  const paragraphs = range.paragraphs
  paragraphs.load('items')
  await context.sync()
  if (paragraphs.items.length === 0) {
    throw new Error(
      'Could not resolve the cursor to a paragraph in the document. ' +
        'Click inside the document body and try again.',
    )
  }
  return location === 'Before' || location === 'Start'
    ? paragraphs.items[0]
    : paragraphs.items[paragraphs.items.length - 1]
}

/**
 * Word carries list membership onto a paragraph inserted adjacent to an existing
 * list, so plain content added right after one silently becomes its next item and
 * renumbers the list. The text and paragraph tools promise plain content, so undo
 * that: drop the membership and the indentation the list left behind (a list
 * level's indent IS the paragraph indent — see List.setLevelIndents).
 *
 * Syncs once to read `isListItem`; the caller still owns the final sync.
 */
export async function detachFromInheritedList(
  context: Word.RequestContext,
  paragraphs: Word.Paragraph[],
): Promise<void> {
  if (paragraphs.length === 0) return
  paragraphs.forEach(p => p.load('isListItem'))
  await context.sync()
  for (const p of paragraphs) {
    if (p.isListItem) {
      p.detachFromList()
      p.leftIndent = 0
      p.firstLineIndent = 0
    }
  }
}

// ═══════════════════════════════════════════════════════════
//  Track-change OOXML infrastructure
//
//  Key architecture:
//    parseOoxml()              → cleanText + boundaries[]
//    resolveAnchors()          → boundary-safe search strings
//    resolveCleanTextToRange() → single occurrence → Word.Range
//    resolveAllOccurrences()   → ALL occurrences → Word.Range[]
//    trackedReplace()          → changeTrackingMode wrapper
// ═══════════════════════════════════════════════════════════

const MIN_ANCHOR_LEN = 12

interface ParsedDocument {
  cleanText: string
  /**
   * Segment breaks: every position where a `body.search()` string must not be
   * allowed to span. This is the union of real paragraph breaks and the "soft"
   * breaks left by tracked deletions and comment anchors — Word will not match
   * a search string across either, so anchor resolution must treat them alike.
   */
  boundaries: boolean[]
  /**
   * Paragraph and line breaks only. This is what the reader tools render as
   * `\n`. Keeping it apart from `boundaries` is what stops a tracked deletion
   * or a comment from being reported to the LLM as a paragraph split that does
   * not exist in the document.
   */
  hardBreaks: boolean[]
}

interface AnchorResult {
  startAnchor: string
  endAnchor: string
  isSingle: boolean
  startOffset: number
  endOffset: number
}

interface OccurrenceInfo {
  cleanIdx: number
  end: number
  isSingle: boolean
  anchors: AnchorResult | null
  positionIndex: number
}

interface FindMatch {
  index: number
  contextBefore: string
  contextAfter: string
  hasBoundaries: boolean
}

/**
 * Locate the `<w:body>` element inside `/word/document.xml` of an OPC flat XML
 * package returned by `getOoxml()`. Scoping to `<w:body>` guarantees that
 * auxiliary parts (comments, footnotes, endnotes, headers, footers, styles)
 * never leak text into body `cleanText`. Falls back to the first `body` node
 * or `documentElement` for bare XML fragments.
 */
function findOoxmlBodyRoot(xmlDoc: Document): Element {
  const parts = Array.from(xmlDoc.getElementsByTagName('*')).filter(el => el.localName === 'part')
  for (const part of parts) {
    const name = part.getAttribute('pkg:name') ?? part.getAttribute('name')
    if (name === '/word/document.xml') {
      const body = Array.from(part.getElementsByTagName('*')).find(el => el.localName === 'body')
      if (body) return body
      return part
    }
  }
  const anyBody = Array.from(xmlDoc.getElementsByTagName('*')).find(el => el.localName === 'body')
  return anyBody ?? xmlDoc.documentElement
}

export function parseOoxml(ooxml: string): ParsedDocument {
  const parser = new DOMParser()
  const xmlDoc = parser.parseFromString(ooxml, 'application/xml')
  if (xmlDoc.getElementsByTagName('parsererror').length > 0) {
    throw new Error('Failed to parse document OOXML: malformed XML returned by Word.')
  }

  let cleanText = ''
  const boundaries: boolean[] = []
  const hardBreaks: boolean[] = []
  let pendingBreak = false
  let pendingHardBreak = false
  let inFieldInstruction = false
  let fieldDepth = 0

  function addChar(ch: string) {
    boundaries.push(pendingBreak && cleanText.length > 0)
    hardBreaks.push(pendingHardBreak && cleanText.length > 0)
    pendingBreak = false
    pendingHardBreak = false
    cleanText += ch
  }

  /** A real paragraph/line break: blocks search spanning AND renders as \n. */
  function markHardBreak() {
    if (cleanText.length > 0) {
      pendingBreak = true
      pendingHardBreak = true
    }
  }

  function walk(el: Element) {
    for (const child of Array.from(el.childNodes)) {
      if (child.nodeType !== 1) continue
      const ln = (child as Element).localName

      if (ln === 'del' || ln === 'moveFrom' || ln === 'comment') {
        // Soft break only. Word cannot match a search string across a tracked
        // deletion, tracked move-source, or comment anchor, so anchor
        // resolution stops here — while keeping surrounding text one paragraph.
        pendingBreak = true
        continue
      }

      // AlternateContent duplicates text in <mc:Choice> and <mc:Fallback>
      // (modern text boxes, shapes, equations). Skip the Fallback branch so
      // visible text is never double-counted.
      if (ln === 'Fallback') continue

      if (ln === 'fldChar') {
        const type = (child as Element).getAttribute('w:fldCharType')
        if (type === 'begin') {
          fieldDepth++
          inFieldInstruction = true
        } else if (type === 'separate') {
          inFieldInstruction = false
        } else if (type === 'end') {
          fieldDepth = Math.max(0, fieldDepth - 1)
          if (fieldDepth === 0) inFieldInstruction = false
        }
        continue
      }

      if (ln === 'instrText') continue

      if (ln === 't') {
        if (!inFieldInstruction) {
          for (const ch of child.textContent!) addChar(ch)
        }
        continue
      }

      // Paragraph boundary — mark break then recurse into runs
      if (ln === 'p') {
        markHardBreak()
        walk(child as Element)
        continue
      }

      // Explicit line break (Shift+Enter) or carriage return
      if (ln === 'br' || ln === 'cr') {
        markHardBreak()
        continue
      }

      // Tab character (would otherwise be silently dropped)
      if (ln === 'tab') {
        addChar('\t')
        continue
      }

      // Table structure — treat each cell as a separate segment so that anchor
      // resolution never builds an expandTo() range that crosses cell walls
      // (Word rejects such ranges with GeneralException on insertText).
      if (ln === 'tbl' || ln === 'tr' || ln === 'tc') {
        markHardBreak()
        walk(child as Element)
        markHardBreak()
        continue
      }

      walk(child as Element)
    }
  }

  walk(findOoxmlBodyRoot(xmlDoc))
  return { cleanText, boundaries, hardBreaks }
}

/** Convert cleanText into display text with \n at real paragraph boundaries. */
function toDisplayText(parsed: ParsedDocument): string {
  return sliceToDisplay(parsed.cleanText, parsed.hardBreaks, 0, parsed.cleanText.length)
}

/** Convert a cleanText slice [from, to) into display text with \n at hard breaks. */
function sliceToDisplay(cleanText: string, hardBreaks: boolean[], from: number, to: number): string {
  let result = ''
  for (let i = from; i < to && i < cleanText.length; i++) {
    if (hardBreaks[i]) result += '\n'
    result += cleanText[i]
  }
  return result
}

/** Prepare search text for use with Word.body.search().
 *  Strips newlines (cleanText has none) and throws on characters body.search()
 *  cannot handle, so the LLM receives a clear actionable error instead of
 *  an opaque GeneralException. */
export function prepareSearchText(raw: string, paramName = 'searchText'): string {
  if (typeof raw !== 'string' || raw.length === 0) {
    throw new Error(`${paramName} must be a non-empty string`)
  }
  // Strip all newline variants (LLM sees \n but cleanText/body.search have none)
  const noNewlines = raw.replace(/\r\n|\r|\n/g, '')
  // Reject control characters that body.search() cannot handle
  if (/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(noNewlines)) {
    throw new Error(
      `${paramName} contains unsupported control characters that Word.search cannot match. Provide a plain-text query.`,
    )
  }
  // Reject tab, NBSP and zero-width chars – they appear in cleanText (from table
  // cells, formatted content) but body.search() rejects them with GeneralException
  const m = noNewlines.match(/[\t ­​-‍﻿]/)
  if (m) {
    const char = m[0]
    const label =
      char === '\t' ? 'TAB (\\t)' :
      char === ' ' ? 'NBSP (U+00A0)' :
      char === '­' ? 'SOFT HYPHEN (U+00AD)' :
      `ZERO-WIDTH (U+${char.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0')})`
    throw new Error(
      `${paramName} contains ${label} which Word.search cannot match. ` +
      `If the text was copied from a table or formatted region, search for a ` +
      `shorter phrase from inside a single cell or paragraph.`,
    )
  }
  return noNewlines
}

function findContiguousRange(boundaries: boolean[], pos: number): { segStart: number; segEnd: number } {
  let segStart = pos
  while (segStart > 0 && !boundaries[segStart]) segStart--
  let segEnd = pos
  while (segEnd < boundaries.length - 1 && !boundaries[segEnd + 1]) segEnd++
  return { segStart, segEnd }
}

function countOccurrences(haystack: string, needle: string): number {
  let count = 0
  let pos = 0
  while (true) {
    pos = haystack.indexOf(needle, pos)
    if (pos === -1) break
    count++
    pos++
  }
  return count
}

/** Build an anchor for a single-segment occurrence that body.search() failed to
 *  match by extending the match into its containing segment until the substring
 *  is unique in cleanText (capped at MAX_SEARCH_LEN to respect Word's 255-char
 *  search limit). Long matches split into dual start/end anchors. */
export function synthesiseUniqueAnchor(
  cleanText: string,
  boundaries: boolean[],
  start: number,
  end: number,
): AnchorResult {
  if (end - start + 1 > MAX_SEARCH_LEN) {
    return {
      startAnchor: cleanText.slice(start, start + MAX_SEARCH_LEN),
      endAnchor: cleanText.slice(end - MAX_SEARCH_LEN + 1, end + 1),
      isSingle: false,
      startOffset: 0,
      endOffset: 0,
    }
  }
  const { segStart, segEnd } = findContiguousRange(boundaries, start)
  let from = start
  let to = end
  while (to - from + 1 < MAX_SEARCH_LEN && countOccurrences(cleanText, cleanText.slice(from, to + 1)) > 1) {
    if (from > segStart) from--
    else if (to < segEnd) to++
    else break
  }
  const anchor = cleanText.slice(from, to + 1)
  return {
    startAnchor: anchor,
    endAnchor: anchor,
    isSingle: true,
    startOffset: start - from,
    endOffset: to - end,
  }
}

export function resolveAnchors(cleanText: string, boundaries: boolean[], start: number, end: number): AnchorResult {
  const segments: [number, number][] = []
  let segBegin = start
  for (let i = start + 1; i <= end; i++) {
    if (boundaries[i]) {
      segments.push([segBegin, i - 1])
      segBegin = i
    }
  }
  segments.push([segBegin, end])

  if (segments.length === 1) {
    if (end - start + 1 <= MAX_SEARCH_LEN) {
      return {
        startAnchor: cleanText.slice(start, end + 1),
        endAnchor: cleanText.slice(start, end + 1),
        isSingle: true,
        startOffset: 0,
        endOffset: 0,
      }
    }
    // Single segment exceeds Word's 255-char search limit: split into two
    // <= MAX_SEARCH_LEN edge anchors and connect them with expandTo().
    return {
      startAnchor: cleanText.slice(start, start + MAX_SEARCH_LEN),
      endAnchor: cleanText.slice(end - MAX_SEARCH_LEN + 1, end + 1),
      isSingle: false,
      startOffset: 0,
      endOffset: 0,
    }
  }

  const [, sTo] = segments[0]
  let sFrom = segments[0][0]
  let startOffset = 0
  if (sTo - sFrom + 1 < MIN_ANCHOR_LEN) {
    const { segStart: cs } = findContiguousRange(boundaries, start)
    const extend = Math.min(start - cs, MIN_ANCHOR_LEN - (sTo - sFrom + 1))
    if (extend > 0) {
      sFrom = start - extend
      startOffset = extend
    }
  }
  // Clamp startAnchor from the right so it always stays <= MAX_SEARCH_LEN while
  // preserving sFrom and startOffset.
  const clampedSTo = Math.min(sTo, sFrom + MAX_SEARCH_LEN - 1)
  const startAnchor = cleanText.slice(sFrom, clampedSTo + 1)

  const [eFrom] = segments[segments.length - 1]
  let eTo = segments[segments.length - 1][1]
  let endOffset = 0
  if (eTo - eFrom + 1 < MIN_ANCHOR_LEN) {
    const { segEnd: ce } = findContiguousRange(boundaries, end)
    const extend = Math.min(ce - end, MIN_ANCHOR_LEN - (eTo - eFrom + 1))
    if (extend > 0) {
      eTo = end + extend
      endOffset = extend
    }
  }
  // Clamp endAnchor from the left so it always stays <= MAX_SEARCH_LEN while
  // preserving eTo and endOffset.
  const clampedEFrom = Math.max(eFrom, eTo - MAX_SEARCH_LEN + 1)
  const endAnchor = cleanText.slice(clampedEFrom, eTo + 1)

  return { startAnchor, endAnchor, isSingle: false, startOffset, endOffset }
}

function isOfficeError(e: unknown): boolean {
  return !!e && typeof e === 'object' && (
    (e as any).name === 'OfficeExtension.Error' ||
    typeof (e as any).code === 'string'
  )
}

function enrichOfficeError(e: unknown, operation: string, snippet: string): Error {
  const code = isOfficeError(e) ? ((e as any).code ?? 'GeneralException') : String(e)
  const err = new Error(
    `Word.${operation} failed for "${snippet.slice(0, 80)}${snippet.length > 80 ? '…' : ''}" ` +
    `(${code}). Likely cause: unsupported character, invalid range (e.g. crossing a ` +
    `table cell wall), or a concurrent document change.`,
    { cause: e },
  )
  return err
}

async function searchBody(
  context: Word.RequestContext,
  body: Word.Body,
  text: string,
  label: string,
): Promise<Word.Range[] | null> {
  if (text.length > 255) {
    console.warn(`  [WordTools] ${label}: skipped search (>255 chars)`)
    return null
  }
  try {
    const r1 = body.search(text, { matchCase: true, matchWildcards: false })
    r1.load('items')
    await context.sync()
    if (r1.items.length > 0) {
      console.log(`  [WordTools] ${label}: ${r1.items.length} match(es)`)
      return r1.items
    }

    const r2 = body.search(text, { matchCase: false, matchWildcards: false })
    r2.load('items')
    await context.sync()
    if (r2.items.length > 0) {
      console.warn(`  [WordTools] ${label}: ${r2.items.length} match(es) (case-insensitive)`)
      return r2.items
    }

    console.error(`  [WordTools] ${label}: NOT FOUND — "${text.slice(0, 60)}"`)
    return null
  } catch (e) {
    if (isOfficeError(e)) throw enrichOfficeError(e, 'search', text)
    throw e
  }
}

async function searchWithinRange(
  context: Word.RequestContext,
  range: Word.Range,
  text: string,
  label: string,
): Promise<Word.Range[] | null> {
  if (text.length > 255) {
    console.warn(`  [WordTools] ${label}: skipped range search (>255 chars)`)
    return null
  }
  try {
    const r = range.search(text, { matchCase: true, matchWildcards: false })
    r.load('items')
    await context.sync()
    if (r.items.length > 0) return r.items
    console.error(`  [WordTools] ${label}: NOT FOUND within range`)
    return null
  } catch (e) {
    if (isOfficeError(e)) throw enrichOfficeError(e, 'search', text)
    throw e
  }
}

async function trimAnchorRange(
  context: Word.RequestContext,
  range: Word.Range,
  originalSegText: string,
  offset: number,
  side: 'start' | 'end',
): Promise<Word.Range> {
  if (offset === 0) return range
  const items = await searchWithinRange(context, range, originalSegText, `trim-${side}`)
  if (!items) {
    console.warn(`  [WordTools] trim-${side}: fallback to untrimmed`)
    return range
  }
  return side === 'start' ? items[items.length - 1] : items[0]
}

async function disambiguateAnchors(
  context: Word.RequestContext,
  startItems: Word.Range[],
  endItems: Word.Range[],
): Promise<{ startRange: Word.Range; endRange: Word.Range } | null> {
  if (startItems.length === 1 && endItems.length === 1) {
    return { startRange: startItems[0], endRange: endItems[0] }
  }

  console.log(`  [WordTools] Disambiguating: ${startItems.length} start × ${endItems.length} end`)

  if (startItems.length <= endItems.length) {
    for (const sRange of startItems) {
      const cmps = endItems.map(er => sRange.compareLocationWith(er))
      await context.sync()
      for (let i = 0; i < cmps.length; i++) {
        if (cmps[i].value === 'Before' || cmps[i].value === 'AdjacentBefore') {
          return { startRange: sRange, endRange: endItems[i] }
        }
      }
    }
  } else {
    for (const eRange of endItems) {
      const cmps = startItems.map(sr => sr.compareLocationWith(eRange))
      await context.sync()
      for (let i = cmps.length - 1; i >= 0; i--) {
        if (cmps[i].value === 'Before' || cmps[i].value === 'AdjacentBefore') {
          return { startRange: startItems[i], endRange: eRange }
        }
      }
    }
  }

  console.error('  [WordTools] Failed to pair anchors.')
  return null
}

async function trimAndExpandAnchorPair(
  context: Word.RequestContext,
  pair: { startRange: Word.Range; endRange: Word.Range },
  anchors: { startAnchor: string; endAnchor: string; startOffset: number; endOffset: number },
): Promise<Word.Range> {
  let trimmedStart = pair.startRange
  let trimmedEnd = pair.endRange

  if (anchors.startOffset > 0) {
    trimmedStart = await trimAnchorRange(
      context,
      pair.startRange,
      anchors.startAnchor.slice(anchors.startOffset),
      anchors.startOffset,
      'start',
    )
  }
  if (anchors.endOffset > 0) {
    trimmedEnd = await trimAnchorRange(
      context,
      pair.endRange,
      anchors.endAnchor.slice(0, anchors.endAnchor.length - anchors.endOffset),
      anchors.endOffset,
      'end',
    )
  }
  return trimmedStart.expandTo(trimmedEnd)
}

async function resolveCleanTextToRange(
  context: Word.RequestContext,
  body: Word.Body,
  parsed: ParsedDocument,
  searchText: string,
): Promise<{ range: Word.Range; cleanIdx: number } | null> {
  const { cleanText, boundaries } = parsed
  const idx = cleanText.indexOf(searchText)
  if (idx === -1) return null

  const end = idx + searchText.length - 1
  const anchors = resolveAnchors(cleanText, boundaries, idx, end)

  if (anchors.isSingle) {
    const items = await searchBody(context, body, anchors.startAnchor, 'anchor')
    if (!items) return null
    return { range: items[0], cleanIdx: idx }
  }

  const startItems = await searchBody(context, body, anchors.startAnchor, 'startAnchor')
  if (!startItems) return null
  const endItems = await searchBody(context, body, anchors.endAnchor, 'endAnchor')
  if (!endItems) return null

  const pair = await disambiguateAnchors(context, startItems, endItems)
  if (!pair) return null

  const range = await trimAndExpandAnchorPair(context, pair, anchors)
  return { range, cleanIdx: idx }
}

async function resolveAllOccurrences(
  context: Word.RequestContext,
  body: Word.Body,
  parsed: ParsedDocument,
  searchText: string,
): Promise<Word.Range[]> {
  const { cleanText, boundaries } = parsed

  // Find all cleanText positions
  const positions: number[] = []
  let pos = 0
  while (true) {
    const idx = cleanText.indexOf(searchText, pos)
    if (idx === -1) break
    positions.push(idx)
    pos = idx + 1
  }
  if (positions.length === 0) return []
  console.log(`  [WordTools] Found ${positions.length} cleanText occurrence(s)`)

  // Classify each occurrence (matches > MAX_SEARCH_LEN cannot use single body.search)
  const occurrences: OccurrenceInfo[] = positions.map((idx, pi) => {
    const end = idx + searchText.length - 1
    let hasBoundary = false
    for (let i = idx + 1; i <= end; i++) {
      if (boundaries[i]) {
        hasBoundary = true
        break
      }
    }
    const needsAnchors = hasBoundary || searchText.length > MAX_SEARCH_LEN
    return {
      cleanIdx: idx,
      end,
      isSingle: !needsAnchors,
      anchors: needsAnchors ? resolveAnchors(cleanText, boundaries, idx, end) : null,
      positionIndex: pi,
    }
  })

  const singleOccs = occurrences.filter(o => o.isSingle)
  const multiOccs = occurrences.filter(o => !o.isSingle)
  console.log(`  [WordTools] Single-segment: ${singleOccs.length}, Multi-segment: ${multiOccs.length}`)

  // Resolve single-segment occurrences.
  // Fast path: one body.search() call. Valid ONLY when counts match exactly —
  // if counts differ the ordinal pairing would silently replace the wrong text.
  const resolved: { positionIndex: number; range: Word.Range }[] = []

  if (singleOccs.length > 0) {
    const items = await searchBody(context, body, searchText, 'single-seg-all')
    const fastPathOk = items !== null && items.length === singleOccs.length

    if (fastPathOk) {
      for (let i = 0; i < items!.length; i++) {
        resolved.push({ positionIndex: singleOccs[i].positionIndex, range: items![i] })
      }
    } else {
      // Count mismatch: body.search doesn't agree with cleanText positions.
      // Fall back to per-occurrence anchor resolution to avoid wrong-index pairing.
      const got = items?.length ?? 0
      console.warn(
        `  [WordTools] body.search returned ${got} but cleanText has ${singleOccs.length}. ` +
        `Falling back to per-occurrence anchor resolution.`,
      )
      for (const occ of singleOccs) {
        occ.isSingle = false
        occ.anchors = synthesiseUniqueAnchor(cleanText, boundaries, occ.cleanIdx, occ.end)
      }
      multiOccs.push(...singleOccs)
      multiOccs.sort((a, b) => a.positionIndex - b.positionIndex)
    }
  }

  // Resolve multi-segment: individually with anchors
  for (const occ of multiOccs) {
    const anchors = occ.anchors!

    const startItems = await searchBody(context, body, anchors.startAnchor, 'ms-start')
    if (!startItems) continue
    const endItems = await searchBody(context, body, anchors.endAnchor, 'ms-end')
    if (!endItems) continue

    // Use previously resolved range to filter candidates
    let filteredStart = startItems
    const prevResolved = resolved
      .filter(r => r.positionIndex < occ.positionIndex)
      .sort((a, b) => b.positionIndex - a.positionIndex)

    if (prevResolved.length > 0 && startItems.length > 1) {
      const prevRange = prevResolved[0].range
      const cmps = startItems.map(sr => prevRange.compareLocationWith(sr))
      await context.sync()
      const afterPrev = startItems.filter((_, i) => cmps[i].value === 'Before' || cmps[i].value === 'AdjacentBefore')
      if (afterPrev.length > 0) filteredStart = afterPrev
    }

    const pair = await disambiguateAnchors(context, filteredStart, endItems)
    if (!pair) continue

    const range = await trimAndExpandAnchorPair(context, pair, anchors)
    resolved.push({
      positionIndex: occ.positionIndex,
      range,
    })
  }

  // Return in document order
  resolved.sort((a, b) => a.positionIndex - b.positionIndex)
  console.log(`  [WordTools] Resolved ${resolved.length} of ${positions.length} occurrences to ranges`)
  return resolved.map(r => r.range)
}

async function getDocumentParsed(context: Word.RequestContext): Promise<{ body: Word.Body; parsed: ParsedDocument }> {
  const body = context.document.body
  const ooxmlResult = body.getOoxml()
  await context.sync()
  const parsed = parseOoxml(ooxmlResult.value)
  console.log(
    `[WordTools] Parsed: ${parsed.cleanText.length} chars, ` + `${parsed.boundaries.filter(Boolean).length} boundaries`,
  )
  return { body, parsed }
}

/**
 * Run `fn` with `changeTrackingMode = trackAll` and ALWAYS restore the user's
 * previous tracking mode — including `await context.sync()` — in `finally` so
 * a failing edit can never leave Track Changes stuck ON.
 */
async function withTrackChanges<T>(context: Word.RequestContext, fn: () => Promise<T>): Promise<T> {
  context.document.load('changeTrackingMode')
  await context.sync()
  const saved = context.document.changeTrackingMode
  context.document.changeTrackingMode = Word.ChangeTrackingMode.trackAll
  let result!: T
  let mainErr: unknown
  let hasErr = false
  let restoreErr: unknown
  let hasRestoreErr = false
  try {
    result = await fn()
  } catch (e) {
    mainErr = e
    hasErr = true
  } finally {
    context.document.changeTrackingMode = saved
    try {
      await context.sync()
    } catch (e) {
      console.error('[WordTools] Failed to restore changeTrackingMode:', e)
      restoreErr = e
      hasRestoreErr = true
    }
  }
  if (hasErr) throw mainErr
  if (hasRestoreErr) throw restoreErr
  return result
}

async function resetMultilineStyles(
  context: Word.RequestContext,
  ranges: Word.Range[],
): Promise<void> {
  if (ranges.length === 0) return
  const paraCollections = ranges.map(r => {
    const paras = r.paragraphs
    paras.load('items')
    return paras
  })
  await context.sync()
  let mutated = false
  for (const paras of paraCollections) {
    for (let i = 1; i < paras.items.length; i++) {
      paras.items[i].styleBuiltIn = 'Normal'
      mutated = true
    }
  }
  if (mutated) await context.sync()
}

async function trackedReplaceBatch(
  context: Word.RequestContext,
  rangesRightToLeft: Word.Range[],
  rawNewText: string,
  keepStyle = false,
): Promise<void> {
  const newText = normalizeLineBreaks(rawNewText)
  await withTrackChanges(context, async () => {
    for (const range of rangesRightToLeft) {
      try {
        range.insertText(newText, Word.InsertLocation.replace)
        await context.sync()
      } catch (e) {
        if (isOfficeError(e)) throw enrichOfficeError(e, 'insertText', newText)
        throw e
      }
    }
  })
  // Reset style on non-first paragraphs after restoring changeTrackingMode
  // to prevent heading style bleeding without spurious formatting revisions.
  if (!keepStyle && newText.includes('\n')) {
    await resetMultilineStyles(context, rangesRightToLeft)
  }
}

async function trackedReplace(
  context: Word.RequestContext,
  range: Word.Range,
  newText: string,
  keepStyle = false,
): Promise<void> {
  await trackedReplaceBatch(context, [range], newText, keepStyle)
}

/**
 * Wrapper around resolveAllOccurrences that respects the matchCase parameter.
 * When matchCase=false, finds positions via case-insensitive search on cleanText,
 * extracts actual-cased slices, groups by variant, resolves each, and merges.
 */
async function resolveAllOccurrencesCaseAware(
  context: Word.RequestContext,
  body: Word.Body,
  parsed: ParsedDocument,
  searchText: string,
  matchCase: boolean,
): Promise<Word.Range[]> {
  if (matchCase) {
    return resolveAllOccurrences(context, body, parsed, searchText)
  }

  const lower = parsed.cleanText.toLowerCase()
  const needle = searchText.toLowerCase()
  const positions: number[] = []
  let pos = 0
  while (true) {
    const idx = lower.indexOf(needle, pos)
    if (idx === -1) break
    positions.push(idx)
    pos = idx + 1
  }
  if (positions.length === 0) return []

  // Group positions by actual text (preserving original case)
  const groups = new Map<string, number[]>()
  for (const p of positions) {
    const actual = parsed.cleanText.slice(p, p + searchText.length)
    if (!groups.has(actual)) groups.set(actual, [])
    groups.get(actual)!.push(p)
  }

  // Single casing variant — resolve normally
  if (groups.size === 1) {
    const actualText = groups.keys().next().value!
    return resolveAllOccurrences(context, body, parsed, actualText)
  }

  // Multiple case variants — resolve each group and merge in document order
  const allRanges: { pos: number; range: Word.Range }[] = []
  for (const [actualText] of groups) {
    const ranges = await resolveAllOccurrences(context, body, parsed, actualText)
    const variantPositions = groups.get(actualText)!
    for (let i = 0; i < Math.min(ranges.length, variantPositions.length); i++) {
      allRanges.push({ pos: variantPositions[i], range: ranges[i] })
    }
  }
  allRanges.sort((a, b) => a.pos - b.pos)
  return allRanges.map(r => r.range)
}

const KNOWN_BUILTIN_STYLES = new Set<string>([
  'Normal',
  'Heading1',
  'Heading2',
  'Heading3',
  'Heading4',
  'Heading5',
  'Heading6',
  'Heading7',
  'Heading8',
  'Heading9',
  'Title',
  'Subtitle',
  'Quote',
  'IntenseQuote',
  'ListParagraph',
  'NoSpacing',
  'SubtleEmphasis',
  'Emphasis',
  'IntenseEmphasis',
  'Strong',
  'SubtleReference',
  'IntenseReference',
  'BookTitle',
  'Bibliography',
  'TocHeading',
  'Caption',
])

/**
 * Apply either a built-in style enum (`styleBuiltIn`) or a custom/localized
 * document style name (`style`). Using `styleBuiltIn` for known enum names
 * guarantees locale independence (e.g. "Heading1" works in German/Chinese Word),
 * while falling back to `.style` unlocks custom corporate/academic template styles.
 */
function applyStyleToTarget(target: { style: string; styleBuiltIn: Word.BuiltInStyleName | string }, style: string) {
  const trimmed = style.trim()
  if (!trimmed) throw new Error('Style name must be a non-empty string.')
  if (KNOWN_BUILTIN_STYLES.has(trimmed)) {
    target.styleBuiltIn = trimmed as Word.BuiltInStyleName
  } else {
    target.style = trimmed
  }
}

/**
 * Sanitize a bookmark name to conform to Word's native bookmark rules:
 * must begin with an ASCII letter, contain only letters/digits/underscores,
 * and be at most 40 characters long.
 */
export function sanitizeBookmarkName(raw: string): string {
  const cleaned = String(raw ?? '')
    .trim()
    .replace(/\s+/g, '_')
    .replace(/[^A-Za-z0-9_]/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_+/, '')
  if (!cleaned) {
    throw new Error('Bookmark name must contain at least one letter or digit.')
  }
  const prefixed = /^[A-Za-z]/.test(cleaned) ? cleaned : `b_${cleaned}`
  return prefixed.slice(0, 40)
}

/**
 * Normalize optional 2D table data to exact `rows x columns` strings so Word's
 * `insertTable()` never throws `InvalidArgument` on ragged or non-string input.
 */
export function normalizeTableData(rows: number, columns: number, data?: unknown[][]): string[][] {
  if (!Number.isInteger(rows) || rows < 1) {
    throw new Error(`insert_table: "rows" must be a positive integer (got ${rows}).`)
  }
  if (!Number.isInteger(columns) || columns < 1) {
    throw new Error(`insert_table: "columns" must be a positive integer (got ${columns}).`)
  }
  const result: string[][] = []
  for (let r = 0; r < rows; r++) {
    const srcRow = Array.isArray(data?.[r]) ? data![r] : []
    const outRow: string[] = []
    for (let c = 0; c < columns; c++) {
      const cell = srcRow[c]
      outRow.push(cell === null || cell === undefined ? '' : String(cell))
    }
    result.push(outRow)
  }
  return result
}

export const wordToolExecutors = {
  getSelectedText: async () => {
    return Word.run(async context => {
      const sel = context.document.getSelection()
      // Range.getOoxml() throws GeneralException on a collapsed (empty) selection
      // instead of returning empty OOXML, so emptiness must be settled in its own
      // sync round-trip before getOoxml() is ever queued into the batch.
      sel.load('text')
      await context.sync()
      // An empty string is indistinguishable from a tool that produced no
      // output, so say it in words the LLM can act on.
      if ((sel.text ?? '').length === 0) {
        return '(nothing is selected — the cursor is collapsed at a single point)'
      }

      const ooxmlResult = sel.getOoxml()
      await context.sync()
      const parsed = parseOoxml(ooxmlResult.value)
      return sanitizeWordText(toDisplayText(parsed))
    })
  },

  getDocumentContent: async () => {
    return Word.run(async context => {
      const { parsed } = await getDocumentParsed(context)
      return sanitizeWordText(toDisplayText(parsed))
    })
  },

  insertText: async (args: any) => {
    const { text: rawText, location = 'End', keepStyle = false } = args
    const text = stripMarkdown(rawText)
    return Word.run(async context => {
      const range = context.document.getSelection()
      const endOfInsert = await insertTextSafe(context, range, text, location as Word.InsertLocation, keepStyle)
      // Move cursor to end of inserted content so consecutive calls
      // insert in correct order instead of reversing
      endOfInsert.select()
      await context.sync()
      return `Successfully inserted text at ${location}`
    })
  },

  replaceSelectedText: async (args: any) => {
    const { newText: rawNewText, keepStyle = false } = args
    const newText = stripMarkdown(rawNewText)
    return Word.run(async context => {
      const selection = context.document.getSelection()
      selection.load('text')
      await context.sync()

      if (!selection.text || selection.text.length === 0) {
        throw new Error('Nothing is selected.')
      }

      await trackedReplace(context, selection, newText, keepStyle)
      return 'Successfully replaced selected text'
    })
  },

  appendText: async (args: any) => {
    const { text: rawText, keepStyle = false } = args
    const text = stripMarkdown(rawText)
    return Word.run(async context => {
      const body = context.document.body
      const paragraphs = body.paragraphs
      paragraphs.load('items/text,items/isListItem')
      await context.sync()

      // "Append to the end of the document" has to start a new block.
      // `body.getRange('End')` is a collapsed point *inside* the last
      // paragraph, so writing there extends it instead — and when that
      // paragraph is a list item, the appended text silently becomes one more
      // item of the list ("EtaAPPENDED LINE ONE"). Only a trailing empty
      // non-list paragraph is safe to write into directly; anything else gets
      // a fresh paragraph of its own.
      const last = paragraphs.items[paragraphs.items.length - 1]
      let range: Word.Range
      if (last && (last.isListItem || sanitizeWordText(last.text).trim().length > 0)) {
        const carrier = last.insertParagraph('', 'After')
        await detachFromInheritedList(context, [carrier])
        range = carrier.getRange('End')
      } else {
        range = body.getRange('End')
      }

      const endOfInsert = await insertTextSafe(context, range, text, Word.InsertLocation.end, keepStyle)
      // Leave the cursor at the end of what was appended. Anything inserted
      // next then continues from there instead of jumping back to wherever the
      // cursor happened to be before the append.
      endOfInsert.select()
      await context.sync()
      return 'Successfully appended text to document'
    })
  },

  insertParagraph: async (args: any) => {
    const { text: rawText, location = 'After', style } = args
    const text = stripMarkdown(rawText)
    return Word.run(async context => {
      // Split on \n so each line becomes its own paragraph
      const lines = normalizeLineBreaks(text).split('\n')
      let paragraph: Word.Paragraph
      if (location === 'Start' || location === 'End') {
        const body = context.document.body
        paragraph = body.insertParagraph(lines[0], location)
      } else {
        // Anchor to the whole paragraph the cursor sits in, never to the raw
        // selection — see getBlockAnchor for why a partial range splits it.
        const anchor = await getBlockAnchor(context, context.document.getSelection(), location)
        paragraph = anchor.insertParagraph(lines[0], location as 'After' | 'Before')
      }
      if (style) {
        applyStyleToTarget(paragraph, style)
      }
      const inserted: Word.Paragraph[] = [paragraph]
      for (let i = 1; i < lines.length; i++) {
        const nextPara = paragraph.insertParagraph(lines[i], 'After')
        if (style) {
          applyStyleToTarget(nextPara, style)
        }
        paragraph = nextPara
        inserted.push(nextPara)
      }

      await detachFromInheritedList(context, inserted)

      // Move cursor to end of last inserted paragraph so consecutive calls
      // insert in correct top-to-bottom order instead of reversing
      paragraph.getRange('End').select()
      await context.sync()
      return `Successfully inserted paragraph at ${location}`
    })
  },

  formatText: async (args: any) => {
    const {
      bold,
      italic,
      underline,
      strikeThrough,
      subscript,
      superscript,
      fontSize,
      fontName,
      fontColor,
      highlightColor,
    } = args
    return Word.run(async context => {
      const range = context.document.getSelection()

      if (bold !== undefined) range.font.bold = bold
      if (italic !== undefined) range.font.italic = italic
      if (underline !== undefined) range.font.underline = underline
      if (strikeThrough !== undefined) range.font.strikeThrough = strikeThrough
      if (subscript !== undefined) range.font.subscript = subscript
      if (superscript !== undefined) range.font.superscript = superscript
      if (fontSize !== undefined) range.font.size = fontSize
      if (fontName !== undefined) range.font.name = fontName
      if (fontColor !== undefined) range.font.color = fontColor
      if (highlightColor !== undefined) {
        if (highlightColor === null || highlightColor === '' || highlightColor === 'None') {
          range.font.highlightColor = null as unknown as string
        } else {
          range.font.highlightColor = highlightColor
        }
      }

      await context.sync()
      return 'Successfully applied formatting'
    })
  },

  searchAndReplace: async (args: any) => {
    const { searchText: rawSearch, replaceText: rawReplace, matchCase = false, keepStyle = false } = args
    const searchText = prepareSearchText(rawSearch)
    const replaceText = stripMarkdown(rawReplace)
    return Word.run(async context => {
      const { body, parsed } = await getDocumentParsed(context)
      const cleanPositions = matchCase
        ? countOccurrences(parsed.cleanText, searchText)
        : countOccurrences(parsed.cleanText.toLowerCase(), searchText.toLowerCase())
      const ranges = await resolveAllOccurrencesCaseAware(context, body, parsed, searchText, matchCase)

      if (ranges.length === 0) {
        if (cleanPositions === 0) {
          return `No occurrences of "${searchText}" found in document`
        }
        throw new Error(
          `Found ${cleanPositions} match(es) in document text but Word could not resolve ` +
          `any to a replaceable range. Try a more specific or shorter phrase, or use ` +
          `find_and_select_text + replace_selected_text for content inside table cells.`,
        )
      }

      // Replace right-to-left to preserve earlier range positions, saving/restoring Track Changes once.
      const reversed = [...ranges].reverse()
      await trackedReplaceBatch(context, reversed, replaceText, keepStyle)

      const unresolved = cleanPositions - ranges.length
      const suffix =
        unresolved > 0
          ? ` (${unresolved} match(es) could not be resolved and were left unchanged — ` +
            `try a shorter, more unique phrase)`
          : ''
      return `Replaced ${ranges.length} occurrence(s) of "${searchText}" with "${replaceText}"${suffix}`
    })
  },

  searchAndReplaceInSelection: async (args: any) => {
    const { searchText: rawSearch, replaceText: rawReplace, matchCase = false, keepStyle = false } = args
    const searchText = prepareSearchText(rawSearch)
    const replaceText = stripMarkdown(rawReplace)
    return Word.run(async context => {
      const selection = context.document.getSelection()
        selection.load('text')
        await context.sync()

        if (!selection.text || selection.text.length === 0) {
          throw new Error('Nothing is selected.')
        }

        // Fast path: try direct search within selection (only when within Word's 255-char search cap)
        if (searchText.length <= MAX_SEARCH_LEN) {
          const simpleResults = selection.search(searchText, {
            matchCase,
            matchWildcards: false,
          })
          simpleResults.load('items')
          await context.sync()

          if (simpleResults.items.length > 0) {
            console.log(`  [WordTools] Simple search: ${simpleResults.items.length} match(es) in selection`)
            await trackedReplaceBatch(context, [...simpleResults.items].reverse(), replaceText, keepStyle)
            return `Replaced ${simpleResults.items.length} occurrence(s) of "${searchText}" in the selection with "${replaceText}"`
          }
        }

        // Fallback: full OOXML resolution, filter to selection
        console.log('  [WordTools] Simple search failed, using OOXML fallback…')
        const { body, parsed } = await getDocumentParsed(context)
        const allRanges = await resolveAllOccurrencesCaseAware(context, body, parsed, searchText, matchCase)

        if (allRanges.length === 0) {
          return `No occurrences of "${searchText}" found in document`
        }

        // Filter: keep only ranges inside the selection
        const cmps = allRanges.map(r => selection.compareLocationWith(r))
        await context.sync()

        const inSelection: Word.Range[] = []
        for (let i = 0; i < allRanges.length; i++) {
          if (cmps[i].value === 'Contains' || cmps[i].value === 'Equal') {
            inSelection.push(allRanges[i])
          }
        }

        if (inSelection.length === 0) {
          return `No occurrences of "${searchText}" found within current selection`
        }

        // Replace right-to-left
        await trackedReplaceBatch(context, [...inSelection].reverse(), replaceText, keepStyle)

        return `Replaced ${inSelection.length} occurrence(s) of "${searchText}" in the selection with "${replaceText}"`
      })
  },

  getDocumentProperties: async () => {
    return Word.run(async context => {
      const { parsed } = await getDocumentParsed(context)
      const displayText = toDisplayText(parsed)

      const paragraphs = context.document.body.paragraphs
      paragraphs.load('items')
      const docProps = context.document.properties
      docProps.load(['title', 'author', 'subject', 'keywords'])
      await context.sync()

      const wordCount = displayText.split(/\s+/).filter(word => word.length > 0).length
      const charCount = parsed.cleanText.length
      const paragraphCount = paragraphs.items.length

      const result: Record<string, unknown> = {
        paragraphCount,
        wordCount,
        characterCount: charCount,
      }

      // Page count is available on desktop via WordApiDesktop 1.2+.
      if (isWordApiSupported('WordApiDesktop', '1.2')) {
        try {
          const pages = context.document.activeWindow.activePane.pages
          pages.load('items')
          await context.sync()
          result.pageCount = pages.items.length
        } catch {
          // Graceful degradation if activeWindow/activePane is unavailable
        }
      }

      const metadata: Record<string, string> = {}
      if (docProps.title) metadata.title = docProps.title
      if (docProps.author) metadata.author = docProps.author
      if (docProps.subject) metadata.subject = docProps.subject
      if (docProps.keywords) metadata.keywords = docProps.keywords
      if (Object.keys(metadata).length > 0) {
        result.metadata = metadata
      }

      return JSON.stringify(result, null, 2)
    })
  },

  insertTable: async (args: any) => {
    const { rows, columns, data } = args
    const tableData = normalizeTableData(rows, columns, data)
    return Word.run(async context => {
      // A table is block content: anchoring it to a partial selection makes
      // Word split the host paragraph around it. See getBlockAnchor.
      const anchor = await getBlockAnchor(context, context.document.getSelection(), 'After')

      const table = anchor.insertTable(rows, columns, 'After', tableData)
      table.styleBuiltIn = 'GridTable1Light'
      // Advance cursor past the table for correct ordering.
      // Must be 'After', not 'End': for a table 'End' is the point *before* the
      // end-of-table marker, i.e. still inside the last cell. Leaving the cursor
      // there breaks any following operation Word forbids inside a table — most
      // visibly insertPageBreak, which fails with GeneralException.
      table.getRange('After').select()

      await context.sync()
      return `Successfully inserted ${rows}x${columns} table`
    })
  },

  insertList: async (args: any) => {
    const { items, listType, levels } = args
    if (!Array.isArray(items) || items.length === 0) {
      throw new Error('insert_list: "items" must be a non-empty array of strings.')
    }
    if (listType !== 'bullet' && listType !== 'number') {
      throw new Error(`insert_list: "listType" must be "bullet" or "number" (got "${listType}").`)
    }
    const cleanItems = items.map(item =>
      normalizeLineBreaks(stripMarkdown(String(item ?? ''))).replace(/\n+/g, ' ').trim(),
    )
    const itemLevels: number[] = cleanItems.map((_, idx) => {
      const raw = Array.isArray(levels) ? Number(levels[idx]) : 0
      return Number.isInteger(raw) && raw >= 0 && raw <= 8 ? raw : 0
    })

    return Word.run(async context => {
      // A list is block content: anchoring it to a partial selection makes
      // Word split the host paragraph around it. See getBlockAnchor.
      const anchor = await getBlockAnchor(context, context.document.getSelection(), 'After')
      const firstParagraph = anchor.insertParagraph(cleanItems[0], 'After')

      // Word carries list membership onto a paragraph inserted adjacent to an
      // existing list, and startNewList() throws GeneralException on a paragraph
      // that is already a list item. Detaching + resetting indents in one pass
      // guarantees a fresh top-level list.
      firstParagraph.load('isListItem')
      await context.sync()
      if (firstParagraph.isListItem) {
        firstParagraph.detachFromList()
      }
      firstParagraph.leftIndent = 0
      firstParagraph.firstLineIndent = 0
      await context.sync()

      const list = firstParagraph.startNewList()
      const created: Word.Paragraph[] = [firstParagraph]
      for (let i = 1; i < cleanItems.length; i++) {
        created.push(list.insertParagraph(cleanItems[i], 'End'))
      }

      const maxLevel = Math.max(...itemLevels)
      const bulletStyles: Word.ListBullet[] = [
        Word.ListBullet.solid,
        Word.ListBullet.hollow,
        Word.ListBullet.square,
      ]
      const numberStyles: Word.ListNumbering[] = [
        Word.ListNumbering.arabic,
        Word.ListNumbering.lowerLetter,
        Word.ListNumbering.lowerRoman,
      ]

      for (let lvl = 0; lvl <= maxLevel; lvl++) {
        if (listType === 'bullet') {
          list.setLevelBullet(lvl, bulletStyles[lvl % bulletStyles.length])
        } else {
          list.setLevelNumbering(lvl, numberStyles[lvl % numberStyles.length], [lvl, '.'])
        }
        // 18pt (0.25") per nesting level with matching 18pt hanging indent
        list.setLevelIndents(lvl, 18 * (lvl + 1), -18)
      }

      if (maxLevel > 0) {
        await context.sync()
        for (let i = 0; i < created.length; i++) {
          if (itemLevels[i] > 0) {
            created[i].listItem.level = itemLevels[i]
          }
        }
      }

      // Advance cursor past the last item for correct top-to-bottom ordering
      created[created.length - 1].getRange('End').select()
      await context.sync()
      return `Successfully inserted ${listType} list with ${cleanItems.length} items`
    })
  },

  deleteText: async () => {
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.load('text')
      await context.sync()

      const len = (range.text ?? '').length
      if (len === 0) {
        throw new Error(
          'delete_text: nothing is selected. Select text first with find_and_select_text or select_between_text.',
        )
      }
      range.delete()
      await context.sync()
      return `Successfully deleted ${len} characters`
    })
  },

  clearFormatting: async () => {
    return Word.run(async context => {
      if (isWordApiSupported('WordApiDesktop', '1.4')) {
        // Native desktop clearFormatting resets both direct character and
        // paragraph formatting cleanly (including borders/shading/indents).
        context.document.selection.clearFormatting()
      } else {
        const range = context.document.getSelection()
        range.styleBuiltIn = 'Normal'
        range.font.bold = false
        range.font.italic = false
        range.font.underline = 'None'
        range.font.strikeThrough = false
        range.font.subscript = false
        range.font.superscript = false
        // office-js types `highlightColor` as `string`, but the Office.js docs for this
        // property state that setting it to `null` removes the highlight.
        range.font.highlightColor = null as unknown as string
      }
      await context.sync()
      return 'Successfully cleared formatting'
    })
  },

  insertPageBreak: async (args: any) => {
    const { location = 'After' } = args
      return Word.run(async context => {
        // A page break is block content — anchor it to the whole paragraph the
        // cursor is in, never to a partial selection. See getBlockAnchor.
        const host = await getBlockAnchor(context, context.document.getSelection(), location)

        // insertBreak only supports Before and After for page breaks
        if (location === 'Start' || location === 'Before') {
          // The break lands before the cursor, so the cursor is already past it.
          host.insertBreak('Page', 'Before')
          await context.sync()
          return `Successfully inserted page break ${location.toLowerCase()}`
        }

        // insertBreak returns void, so there is no handle on the break to move
        // the cursor beyond it. Anchoring the break to a new paragraph gives
        // one. Without this the cursor stays *before* the break and everything
        // inserted afterwards is pushed in ahead of it, so the break slides down
        // the document and ends up trailing at the very end.
        const carrier = host.insertParagraph('', 'After')
        await detachFromInheritedList(context, [carrier])
        carrier.insertBreak('Page', 'Before')
        carrier.getRange('Start').select()
        await context.sync()
        return `Successfully inserted page break ${location.toLowerCase()}`
      })
  },

  getRangeInfo: async () => {
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.load([
        'text',
        'style',
        'styleBuiltIn',
        'font/name',
        'font/size',
        'font/bold',
        'font/italic',
        'font/underline',
        'font/strikeThrough',
        'font/subscript',
        'font/superscript',
        'font/color',
        'font/highlightColor',
      ])
      const paragraphs = range.paragraphs
      paragraphs.load(
        'items/isListItem,items/alignment,items/lineSpacing,items/spaceBefore,items/spaceAfter,items/leftIndent,items/rightIndent,items/firstLineIndent',
      )
      await context.sync()

      // getOoxml() throws GeneralException on a collapsed selection — only ask for
      // it once we know there is something selected. Formatting is still reported
      // either way, since it describes the cursor position when nothing is selected.
      const hasSelection = (range.text ?? '').length > 0
      let text = ''
      if (hasSelection) {
        const ooxmlResult = range.getOoxml()
        await context.sync()
        text = sanitizeWordText(toDisplayText(parseOoxml(ooxmlResult.value)))
      }

      const firstPara = paragraphs.items[0]
      const paragraphInfo = firstPara
        ? {
            paragraphCount: paragraphs.items.length,
            isListItem: firstPara.isListItem,
            alignment: firstPara.alignment,
            lineSpacing: firstPara.lineSpacing,
            spaceBefore: firstPara.spaceBefore,
            spaceAfter: firstPara.spaceAfter,
            leftIndent: firstPara.leftIndent,
            rightIndent: firstPara.rightIndent,
            firstLineIndent: firstPara.firstLineIndent,
          }
        : undefined

      return JSON.stringify(
        {
          hasSelection,
          text,
          style: range.style,
          styleBuiltIn: range.styleBuiltIn,
          font: {
            name: range.font.name,
            size: range.font.size,
            bold: range.font.bold,
            italic: range.font.italic,
            underline: range.font.underline,
            strikeThrough: range.font.strikeThrough,
            subscript: range.font.subscript,
            superscript: range.font.superscript,
            color: range.font.color,
            highlightColor: range.font.highlightColor,
          },
          ...(paragraphInfo ? { paragraph: paragraphInfo } : {}),
        },
        null,
        2,
      )
    })
  },

  selectText: async (args: any) => {
    const { scope } = args
    return Word.run(async context => {
      if (scope === 'All') {
        context.document.body.select()
        await context.sync()
        return 'Successfully selected all text'
      }
      if (scope === 'Paragraph') {
        const anchor = await getBlockAnchor(context, context.document.getSelection(), 'After')
        anchor.select()
        await context.sync()
        return 'Successfully selected current paragraph'
      }
      if (scope === 'Start') {
        context.document.body.getRange('Start').select()
        await context.sync()
        return 'Moved cursor to start of document'
      }
      if (scope === 'End') {
        context.document.body.getRange('End').select()
        await context.sync()
        return 'Moved cursor to end of document'
      }
      throw new Error(`select_text: unsupported scope "${scope}". Supported: "All", "Paragraph", "Start", "End".`)
    })
  },

  insertImage: async (args: any) => {
    const { imageUrl, width, height, location = 'After' } = args

    let base64: string
    let note = ''
    if (imageUrl.startsWith('http://') || imageUrl.startsWith('https://')) {
      const fetched = await fetchImageAsBase64(imageUrl)
      base64 = fetched.base64
      if (fetched.converted) note = ` (converted from ${fetched.sourceContentType} to PNG)`
    } else {
      // Already base64 — strip data URI prefix if present
      base64 = imageUrl.includes(',') ? imageUrl.split(',')[1] : imageUrl
    }

    return Word.run(async context => {
      let image: Word.InlinePicture
      if (location === 'Before' || location === 'After') {
        // Give the picture its own paragraph. Word only inserts inline
        // pictures at Replace/Start/End of a range, so "before/after the
        // cursor" has to mean a new paragraph next to the current one —
        // otherwise the image is jammed into the middle of existing text.
        const anchor = await getBlockAnchor(context, context.document.getSelection(), location)
        const holder = anchor.insertParagraph('', location as 'Before' | 'After')
        await detachFromInheritedList(context, [holder])
        image = holder.insertInlinePictureFromBase64(base64, 'End')
        holder.getRange('End').select()
      } else {
        const range = context.document.getSelection()
        image = range.insertInlinePictureFromBase64(
          base64,
          location as Word.InsertLocation.replace | Word.InsertLocation.start | Word.InsertLocation.end,
        )
      }

      if (width) image.width = width
      if (height) image.height = height

      await context.sync()
      return `Successfully inserted image at ${location}${note}`
    })
  },

  getTableInfo: async () => {
    return Word.run(async context => {
      const tables = context.document.body.tables
      // Batch-load rowCount, isUniform, and per-row cell counts in one sync —
      // avoids an N+1 sync loop and never touches `table.values`, which can
      // throw on tables with merged cells.
      tables.load('items/rowCount,items/isUniform,items/rows/items/cellCount')
      await context.sync()

      const tableInfos = tables.items.map((table, i) => {
        const rowCellCounts = table.rows.items.map(r => r.cellCount)
        const columnCount = rowCellCounts[0] ?? 0
        const info: Record<string, unknown> = {
          index: i,
          rowCount: table.rowCount,
          columnCount,
          isUniform: table.isUniform,
        }
        if (!table.isUniform) {
          info.rowCellCounts = rowCellCounts
        }
        return info
      })

      return JSON.stringify(
        {
          tableCount: tables.items.length,
          tables: tableInfos,
        },
        null,
        2,
      )
    })
  },

  insertBookmark: async (args: any) => {
    const { name } = args
    const bookmarkName = sanitizeBookmarkName(name)
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.load('text')
      await context.sync()
      if ((range.text ?? '').length === 0) {
        throw new Error(
          'insert_bookmark: nothing is selected. A bookmark must wrap existing text — ' +
            'select it first with find_and_select_text or select_between_text.',
        )
      }

      // Native WordApi 1.4 bookmark (replaces legacy ContentControl emulation,
      // avoids visible tag wrappers and allows nesting with content controls).
      range.insertBookmark(bookmarkName)
      range.getRange('End').select()
      await context.sync()
      return `Successfully inserted bookmark: ${bookmarkName}`
    })
  },

  goToBookmark: async (args: any) => {
    const { name } = args
    const bookmarkName = sanitizeBookmarkName(name)
    const legacyName = String(name ?? '').trim().replace(/\s+/g, '_')
    return Word.run(async context => {
      // 1. Check native Word bookmarks first (WordApi 1.4)
      const bookmarkRange = context.document.getBookmarkRangeOrNullObject(bookmarkName)
      bookmarkRange.load('isNullObject')
      await context.sync()
      if (!bookmarkRange.isNullObject) {
        bookmarkRange.select()
        await context.sync()
        return `Successfully navigated to bookmark: ${bookmarkName}`
      }

      // 2. Fallback: legacy ContentControl-based bookmarks created by older versions
      const contentControls = context.document.contentControls
      contentControls.load('items/tag,items/title')
      const nativeBookmarks = context.document.body.getRange().getBookmarks()
      await context.sync()

      for (const cc of contentControls.items) {
        if (
          cc.tag === `bookmark_${bookmarkName}` ||
          cc.tag === `bookmark_${legacyName}` ||
          cc.title === bookmarkName ||
          cc.title === legacyName
        ) {
          cc.getRange('Content').select()
          await context.sync()
          return `Successfully navigated to bookmark: ${bookmarkName}`
        }
      }

      const legacyKnown = contentControls.items
        .filter(cc => cc.tag?.startsWith('bookmark_'))
        .map(cc => cc.tag.slice('bookmark_'.length))
      const allKnown = Array.from(new Set([...(nativeBookmarks.value ?? []), ...legacyKnown]))
      return allKnown.length > 0
        ? `Bookmark not found: ${bookmarkName}. Existing bookmarks: ${allKnown.join(', ')}`
        : `Bookmark not found: ${bookmarkName}. The document has no bookmarks.`
    })
  },

  insertContentControl: async (args: any) => {
    const { title, tag, appearance = 'BoundingBox' } = args
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.load('text')
      await context.sync()
      if ((range.text ?? '').length === 0) {
        throw new Error(
          'insert_content_control: nothing is selected. A content control must wrap existing ' +
            'content — select it first with find_and_select_text or select_between_text.',
        )
      }

      const selectedText = sanitizeWordText(range.text).trim()

      const contentControl = range.insertContentControl()
      contentControl.title = title
      if (tag) contentControl.tag = tag
      contentControl.appearance = appearance as Word.ContentControlAppearance
      contentControl.load('text')
      await context.sync()

      // Word does not always wrap the range it was given — notably when the
      // selection already sits inside another content control. It then leaves
      // an *empty* control behind, which shows up in the document as the
      // "Click or tap here to enter text." placeholder. Reporting success for
      // that would hide real document corruption, so check what was captured.
      if (sanitizeWordText(contentControl.text ?? '').trim().length === 0 && selectedText.length > 0) {
        contentControl.delete(false)
        await context.sync()
        throw new Error(
          `insert_content_control: Word created an empty content control instead of wrapping ` +
            `"${selectedText.slice(0, 60)}", so it was removed again. This happens when the ` +
            `selection is already inside another content control — Word cannot nest ` +
            `them here. Select text outside existing content controls and try again.`,
        )
      }

      // A content control absorbs anything inserted while the cursor is inside
      // it, so move the cursor past it.
      contentControl.getRange('After').select()
      await context.sync()
      return `Successfully inserted content control: ${title}`
    })
  },

  findText: async (args: any) => {
    const { searchText: rawSearch, matchCase = false } = args
    const searchText = prepareSearchText(rawSearch)
    return Word.run(async context => {
      const { body, parsed } = await getDocumentParsed(context)
      const { cleanText, boundaries, hardBreaks } = parsed
      const CTX = 30
      const target = matchCase ? searchText : searchText.toLowerCase()
      const haystack = matchCase ? cleanText : cleanText.toLowerCase()
      const matches: FindMatch[] = []

      let pos = 0
      while (true) {
        const idx = haystack.indexOf(target, pos)
        if (idx === -1) break
        const end = idx + searchText.length - 1
        let hasBoundaries = false
        for (let i = idx + 1; i <= end; i++) {
          if (boundaries[i]) {
            hasBoundaries = true
            break
          }
        }
        matches.push({
          index: idx,
          contextBefore: sliceToDisplay(cleanText, hardBreaks, Math.max(0, idx - CTX), idx),
          contextAfter: sliceToDisplay(cleanText, hardBreaks, end + 1, Math.min(cleanText.length, end + 1 + CTX)),
          hasBoundaries,
        })
        pos = idx + 1
      }

      // Check whether search_and_replace can actually resolve these matches:
      // short single-segment queries probe body.search directly; multi-segment
      // or >MAX_SEARCH_LEN queries probe the start/end anchors that
      // resolveAnchors() will use.
      let resolvable = false
      if (matches.length > 0) {
        try {
          if (searchText.length <= MAX_SEARCH_LEN && matches.some(m => !m.hasBoundaries)) {
            const probe = body.search(searchText, { matchCase, matchWildcards: false })
            probe.load('items')
            await context.sync()
            resolvable = probe.items.length > 0
          }
          if (!resolvable) {
            const first = matches[0]
            const anchors = resolveAnchors(cleanText, boundaries, first.index, first.index + searchText.length - 1)
            const sProbe = body.search(anchors.startAnchor, { matchCase: false, matchWildcards: false })
            const eProbe = anchors.isSingle
              ? null
              : body.search(anchors.endAnchor, { matchCase: false, matchWildcards: false })
            sProbe.load('items')
            eProbe?.load('items')
            await context.sync()
            resolvable = sProbe.items.length > 0 && (eProbe === null || eProbe.items.length > 0)
          }
        } catch {
          resolvable = false
        }
      }

      return JSON.stringify(
        {
          searchText,
          matchCount: matches.length,
          found: matches.length > 0,
          resolvable,
          matches,
        },
        null,
        2,
      )
    })
  },

  findAndSelectText: async (args: any) => {
    const { searchText: rawSearch, matchCase = false } = args
    const searchText = prepareSearchText(rawSearch)
    return Word.run(async context => {
      const { body, parsed } = await getDocumentParsed(context)
      const target = matchCase ? searchText : searchText.toLowerCase()
        const haystack = matchCase ? parsed.cleanText : parsed.cleanText.toLowerCase()

        if (haystack.indexOf(target) === -1) {
          return JSON.stringify(
            {
              success: false,
              message: `No matches found for "${searchText}"`,
              matchCount: 0,
            },
            null,
            2,
          )
        }

        const ranges = await resolveAllOccurrencesCaseAware(context, body, parsed, searchText, matchCase)
        if (ranges.length === 0) {
          return JSON.stringify(
            {
              success: false,
              message: `Text found in clean content but could not resolve to document range: "${searchText}"`,
              matchCount: 0,
            },
            null,
            2,
          )
        }

        ranges[0].select()
        await context.sync()

        return JSON.stringify(
          {
            success: true,
            message: `Selected first occurrence of "${searchText}" (found ${ranges.length} total matches)`,
            matchCount: ranges.length,
            selectedIndex: 0,
          },
          null,
          2,
        )
      })
  },

  selectBetweenText: async (args: any) => {
      const { startText: rawStart, endText: rawEnd, matchCase = false } = args
      const startText = prepareSearchText(rawStart, 'startText')
      const endText = prepareSearchText(rawEnd, 'endText')
      return Word.run(async context => {
        const { body, parsed } = await getDocumentParsed(context)
        const { cleanText } = parsed

        const haystack = matchCase ? cleanText : cleanText.toLowerCase()
        const startNeedle = matchCase ? startText : startText.toLowerCase()
        const endNeedle = matchCase ? endText : endText.toLowerCase()

        // Uniqueness validation on clean text
        const startCount = countOccurrences(haystack, startNeedle)
        if (startCount === 0) {
          return JSON.stringify({ success: false, message: `Start marker "${startText}" not found` }, null, 2)
        }
        if (startCount > 1) {
          return JSON.stringify(
            {
              success: false,
              message: `Anchors are not unique. Found ${startCount} start anchor(s). Please use unique text markers.`,
              startCount,
              endCount: countOccurrences(haystack, endNeedle),
            },
            null,
            2,
          )
        }

        const endCount = countOccurrences(haystack, endNeedle)
        if (endCount === 0) {
          return JSON.stringify({ success: false, message: `End marker "${endText}" not found` }, null, 2)
        }
        if (endCount > 1) {
          return JSON.stringify(
            {
              success: false,
              message: `Anchors are not unique. Found ${endCount} end anchor(s). Please use unique text markers.`,
              startCount,
              endCount,
            },
            null,
            2,
          )
        }

        const startIdx = haystack.indexOf(startNeedle)
        const endIdx = haystack.indexOf(endNeedle)
        if (endIdx < startIdx + startText.length) {
          return JSON.stringify(
            {
              success: false,
              message: `End marker "${endText}" does not come after start marker "${startText}". Selection would be empty or backwards.`,
            },
            null,
            2,
          )
        }

        // Extract actual-cased text from cleanText for resolution
        const actualStart = cleanText.slice(startIdx, startIdx + startText.length)
        const actualEnd = cleanText.slice(endIdx, endIdx + endText.length)

        const startResult = await resolveCleanTextToRange(context, body, parsed, actualStart)
        if (!startResult) {
          return JSON.stringify(
            { success: false, message: 'Failed to resolve start marker to document range.' },
            null,
            2,
          )
        }

        const endResult = await resolveCleanTextToRange(context, body, parsed, actualEnd)
        if (!endResult) {
          return JSON.stringify({ success: false, message: 'Failed to resolve end marker to document range.' }, null, 2)
        }

        // Select range including both markers (Start of start marker → End of end marker)
        const selectionStart = startResult.range.getRange('Start')
        const selectionEnd = endResult.range.getRange('End')
        const selectionRange = selectionStart.expandTo(selectionEnd)
        selectionRange.select()
        selectionRange.load('text')
        await context.sync()

        return JSON.stringify(
          {
            success: true,
            message: `Selected range from "${startText}" to "${endText}"`,
            selectedCharCount: (selectionRange.text ?? '').length,
          },
          null,
          2,
        )
      })
  },

  setParagraphFormat: async (args: any) => {
    const { alignment, lineSpacing, spaceBefore, spaceAfter, firstLineIndent, leftIndent, rightIndent } = args
      return Word.run(async context => {
        const range = context.document.getSelection()
        const paragraphs = range.paragraphs
        paragraphs.load('items')
        await context.sync()

        for (const para of paragraphs.items) {
          if (alignment !== undefined) para.alignment = alignment as Word.Alignment
          if (lineSpacing !== undefined) para.lineSpacing = lineSpacing
          if (spaceBefore !== undefined) para.spaceBefore = spaceBefore
          if (spaceAfter !== undefined) para.spaceAfter = spaceAfter
          if (firstLineIndent !== undefined) para.firstLineIndent = firstLineIndent
          if (leftIndent !== undefined) para.leftIndent = leftIndent
          if (rightIndent !== undefined) para.rightIndent = rightIndent
        }

        await context.sync()
        return `Successfully applied paragraph formatting to ${paragraphs.items.length} paragraph(s)`
      })
  },

  setStyle: async (args: any) => {
    const { style } = args
    return Word.run(async context => {
      const range = context.document.getSelection()
      applyStyleToTarget(range, style)
      await context.sync()
      return `Successfully applied style: ${style}`
    })
  },

  insertComment: async (args: any) => {
    const { comment } = args
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.load('text')
      await context.sync()
      if (!range.text.trim()) throw new Error('No text is selected. Select text first before adding a comment.')
      const commentObj = range.insertComment(comment)
      commentObj.load('authorName')
      await context.sync()
      return `Comment added by ${commentObj.authorName}: "${comment}"`
    })
  },

  // --- Tier 3: Structural Read Tools ---

  getDocumentOutline: async () => {
    return Word.run(async context => {
      const body = context.document.body
      const paragraphs = body.paragraphs
      paragraphs.load('items/text,items/styleBuiltIn,items/style,items/isListItem')
      const tables = body.tables
      tables.load('items/rowCount,items/isUniform,items/rows/items/cellCount')
      const sections = context.document.sections
      sections.load('items')

      const canReadComments = isWordApiSupported('WordApi', '1.4')
      const canReadFootnotes = isWordApiSupported('WordApi', '1.5')
      const canReadTracked = isWordApiSupported('WordApi', '1.6')

      const comments = canReadComments ? body.getComments() : null
      comments?.load('items/resolved')
      const footnotes = canReadFootnotes ? body.footnotes : null
      footnotes?.load('items')
      const tracked = canReadTracked ? body.getTrackedChanges() : null
      tracked?.load('items')

      await context.sync()

      const headings: { paragraphIndex: number; level: number; style: string; text: string }[] = []
      let listItemCount = 0

      paragraphs.items.forEach((p, idx) => {
        if (p.isListItem) listItemCount++
        const sb = String(p.styleBuiltIn ?? '')
        const headingMatch = sb.match(/^Heading(\d)$/)
        const isTitle = sb === 'Title' || sb === 'Subtitle'
        const localizedHeading = !headingMatch && !isTitle ? String(p.style ?? '').match(/^Heading\s*(\d)$/i) : null

        if (headingMatch || isTitle || localizedHeading) {
          const text = sanitizeWordText(p.text ?? '').trim()
          if (text.length > 0) {
            const level = headingMatch
              ? Number(headingMatch[1])
              : localizedHeading
                ? Number(localizedHeading[1])
                : sb === 'Title'
                  ? 0
                  : 1
            headings.push({
              paragraphIndex: idx,
              level,
              style: sb && sb !== 'Other' ? sb : p.style,
              text,
            })
          }
        }
      })

      const tableSummaries = tables.items.map((t, idx) => ({
        index: idx,
        rowCount: t.rowCount,
        columnCount: t.rows.items[0]?.cellCount ?? 0,
        isUniform: t.isUniform,
      }))

      const outline: Record<string, unknown> = {
        paragraphCount: paragraphs.items.length,
        listItemCount,
        sectionCount: sections.items.length,
        headings,
        tables: tableSummaries,
      }
      if (comments) {
        outline.commentCount = comments.items.length
        outline.openCommentCount = comments.items.filter(c => !c.resolved).length
      }
      if (footnotes) {
        outline.footnoteCount = footnotes.items.length
      }
      if (tracked) {
        outline.trackedChangeCount = tracked.items.length
      }

      return JSON.stringify(outline, null, 2)
    })
  },

  getComments: async (args: any) => {
    const { includeResolved = true } = args ?? {}
    return Word.run(async context => {
      const comments = context.document.body.getComments()
      comments.load(
        'items/id,items/authorName,items/content,items/creationDate,items/resolved,' +
          'items/replies/items/authorName,items/replies/items/content,items/replies/items/creationDate',
      )
      await context.sync()

      const filtered = includeResolved ? comments.items : comments.items.filter(c => !c.resolved)
      const anchorRanges = filtered.map(c => {
        const r = c.getRange()
        r.load('text')
        return r
      })
      if (anchorRanges.length > 0) await context.sync()

      const items = filtered.map((c, idx) => ({
        id: c.id,
        authorName: c.authorName,
        creationDate: c.creationDate ? new Date(c.creationDate).toISOString() : null,
        resolved: c.resolved,
        anchoredText: sanitizeWordText(anchorRanges[idx]?.text ?? '').trim(),
        content: sanitizeWordText(c.content ?? ''),
        replies: (c.replies?.items ?? []).map(rep => ({
          authorName: rep.authorName,
          creationDate: rep.creationDate ? new Date(rep.creationDate).toISOString() : null,
          content: sanitizeWordText(rep.content ?? ''),
        })),
      }))

      return JSON.stringify({ commentCount: items.length, comments: items }, null, 2)
    })
  },

  getTrackedChanges: async () => {
    if (!isWordApiSupported('WordApi', '1.6')) {
      throw new Error('get_tracked_changes requires WordApi 1.6, which is not supported by this version of Word.')
    }
    return Word.run(async context => {
      const tracked = context.document.body.getTrackedChanges()
      tracked.load('items/author,items/date,items/type,items/text')
      await context.sync()

      const changes = tracked.items.map((tc, index) => ({
        index,
        author: tc.author,
        date: tc.date ? new Date(tc.date).toISOString() : null,
        type: tc.type,
        text: sanitizeWordText(tc.text ?? ''),
      }))

      return JSON.stringify({ trackedChangeCount: changes.length, changes }, null, 2)
    })
  },

  getTableContent: async (args: any) => {
    const { tableIndex } = args
    if (!Number.isInteger(tableIndex) || tableIndex < 0) {
      throw new Error(`get_table_content: "tableIndex" must be a non-negative integer (got ${tableIndex}).`)
    }
    return Word.run(async context => {
      const tables = context.document.body.tables
      tables.load('items')
      await context.sync()

      if (tableIndex >= tables.items.length) {
        throw new Error(
          `get_table_content: tableIndex ${tableIndex} out of range (document has ${tables.items.length} table(s)).`,
        )
      }

      const table = tables.items[tableIndex]
      table.load(['rowCount', 'isUniform', 'headerRowCount'])
      table.rows.load('items/cells/items/value')
      await context.sync()

      const rows = table.rows.items.map(row =>
        row.cells.items.map(cell => sanitizeWordText(cell.value ?? '').trim()),
      )

      return JSON.stringify(
        {
          tableIndex,
          rowCount: table.rowCount,
          isUniform: table.isUniform,
          headerRowCount: table.headerRowCount,
          rows,
        },
        null,
        2,
      )
    })
  },

  getHeadersFootersFootnotes: async () => {
    return Word.run(async context => {
      const sections = context.document.sections
      sections.load('items')
      await context.sync()

      const hfHandles = sections.items.map(sec => {
        const header = sec.getHeader(Word.HeaderFooterType.primary)
        const footer = sec.getFooter(Word.HeaderFooterType.primary)
        header.load('text')
        footer.load('text')
        return { header, footer }
      })

      const canReadFootnotes = isWordApiSupported('WordApi', '1.5')
      const footnotes = canReadFootnotes ? context.document.body.footnotes : null
      footnotes?.load('items/body/text')

      await context.sync()

      const sectionData = hfHandles.map((hf, index) => ({
        index,
        header: sanitizeWordText(hf.header.text ?? '').trim(),
        footer: sanitizeWordText(hf.footer.text ?? '').trim(),
      }))

      const result: Record<string, unknown> = {
        sectionCount: sectionData.length,
        sections: sectionData,
      }
      if (footnotes) {
        result.footnotes = footnotes.items.map((fn, index) => ({
          index,
          text: sanitizeWordText(fn.body?.text ?? '').trim(),
        }))
      }

      return JSON.stringify(result, null, 2)
    })
  },

  // --- Tier 3: Review, Table & Extras Write Tools ---

  manageComment: async (args: any) => {
    const { action, commentId, replyText } = args
    const validActions = new Set(['reply', 'resolve', 'reopen', 'delete'])
    if (!validActions.has(action)) {
      throw new Error(`manage_comment: unsupported action "${action}". Use "reply", "resolve", "reopen", or "delete".`)
    }
    if (!commentId || typeof commentId !== 'string') {
      throw new Error('manage_comment: "commentId" must be a non-empty string (get IDs from get_comments).')
    }
    if (action === 'reply' && (!replyText || !String(replyText).trim())) {
      throw new Error('manage_comment: "replyText" is required when action is "reply".')
    }

    return Word.run(async context => {
      const comments = context.document.body.getComments()
      comments.load('items/id,items/resolved')
      await context.sync()

      const target = comments.items.find(c => c.id === commentId)
      if (!target) {
        const ids = comments.items.map(c => c.id)
        throw new Error(
          ids.length > 0
            ? `manage_comment: comment "${commentId}" not found. Existing comment IDs: ${ids.join(', ')}`
            : `manage_comment: comment "${commentId}" not found. The document has no comments.`,
        )
      }

      if (action === 'reply') {
        target.reply(stripMarkdown(String(replyText)))
      } else if (action === 'resolve') {
        target.resolved = true
      } else if (action === 'reopen') {
        target.resolved = false
      } else if (action === 'delete') {
        target.delete()
      }

      await context.sync()
      return `Successfully performed "${action}" on comment ${commentId}`
    })
  },

  manageTrackedChanges: async (args: any) => {
    const { action, index } = args
    if (!isWordApiSupported('WordApi', '1.6')) {
      throw new Error('manage_tracked_changes requires WordApi 1.6, which is not supported by this version of Word.')
    }
    const validActions = new Set(['accept', 'reject', 'accept_all', 'reject_all'])
    if (!validActions.has(action)) {
      throw new Error(
        `manage_tracked_changes: unsupported action "${action}". Use "accept", "reject", "accept_all", or "reject_all".`,
      )
    }

    return Word.run(async context => {
      const tracked = context.document.body.getTrackedChanges()
      tracked.load('items')
      await context.sync()

      const count = tracked.items.length
      if (count === 0) {
        return 'No tracked changes found in document'
      }

      if (action === 'accept_all' || action === 'reject_all') {
        for (let i = count - 1; i >= 0; i--) {
          if (action === 'accept_all') tracked.items[i].accept()
          else tracked.items[i].reject()
        }
        await context.sync()
        return `Successfully ${action === 'accept_all' ? 'accepted' : 'rejected'} all ${count} tracked change(s)`
      }

      if (!Number.isInteger(index) || index < 0 || index >= count) {
        throw new Error(
          `manage_tracked_changes: "index" must be an integer between 0 and ${count - 1} (got ${index}).`,
        )
      }

      if (action === 'accept') tracked.items[index].accept()
      else tracked.items[index].reject()

      await context.sync()
      return `Successfully ${action === 'accept' ? 'accepted' : 'rejected'} tracked change #${index}`
    })
  },

  editTable: async (args: any) => {
    const { tableIndex, action, row, column, text, values, location = 'End' } = args
    if (!Number.isInteger(tableIndex) || tableIndex < 0) {
      throw new Error(`edit_table: "tableIndex" must be a non-negative integer (got ${tableIndex}).`)
    }
    const validActions = new Set(['set_cell', 'add_row', 'delete_row'])
    if (!validActions.has(action)) {
      throw new Error(`edit_table: unsupported action "${action}". Use "set_cell", "add_row", or "delete_row".`)
    }

    return Word.run(async context => {
      const tables = context.document.body.tables
      tables.load('items')
      await context.sync()

      if (tableIndex >= tables.items.length) {
        throw new Error(
          `edit_table: tableIndex ${tableIndex} out of range (document has ${tables.items.length} table(s)).`,
        )
      }

      const table = tables.items[tableIndex]
      table.load(['rowCount', 'isUniform'])
      table.rows.load('items/cellCount')
      await context.sync()

      if (action === 'set_cell') {
        if (!Number.isInteger(row) || row < 0 || row >= table.rowCount) {
          throw new Error(`edit_table: "row" must be between 0 and ${table.rowCount - 1} (got ${row}).`)
        }
        const rowCellCount = table.rows.items[row]?.cellCount ?? 0
        if (!Number.isInteger(column) || column < 0 || column >= rowCellCount) {
          throw new Error(`edit_table: "column" must be between 0 and ${rowCellCount - 1} (got ${column}).`)
        }
        const cell = table.getCell(row, column)
        cell.value = normalizeLineBreaks(stripMarkdown(String(text ?? '')))
        await context.sync()
        return `Updated table ${tableIndex} cell (${row}, ${column})`
      }

      if (action === 'add_row') {
        const colCount = table.rows.items[table.rows.items.length - 1]?.cellCount ?? 1
        const normalizedRow = Array.from({ length: colCount }, (_, c) => {
          const v = Array.isArray(values) ? values[c] : ''
          return v === null || v === undefined ? '' : normalizeLineBreaks(stripMarkdown(String(v)))
        })
        const insertLoc = location === 'Start' ? Word.InsertLocation.start : Word.InsertLocation.end
        table.addRows(insertLoc, 1, [normalizedRow])
        await context.sync()
        return `Added row at ${insertLoc} of table ${tableIndex}`
      }

      // delete_row
      if (!Number.isInteger(row) || row < 0 || row >= table.rowCount) {
        throw new Error(`edit_table: "row" must be between 0 and ${table.rowCount - 1} (got ${row}).`)
      }
      table.deleteRows(row, 1)
      await context.sync()
      return `Deleted row ${row} from table ${tableIndex}`
    })
  },

  insertFootnote: async (args: any) => {
    const { text: rawText } = args
    if (!isWordApiSupported('WordApi', '1.5')) {
      throw new Error('insert_footnote requires WordApi 1.5, which is not supported by this version of Word.')
    }
    const cleanText = normalizeLineBreaks(stripMarkdown(String(rawText ?? ''))).trim()
    if (!cleanText) {
      throw new Error('insert_footnote: "text" must be a non-empty string.')
    }
    return Word.run(async context => {
      const range = context.document.getSelection()
      range.insertFootnote(cleanText)
      await context.sync()
      return 'Successfully inserted footnote'
    })
  },

  insertHyperlink: async (args: any) => {
    const { url: rawUrl, text: rawText } = args
    const url = String(rawUrl ?? '').trim()
    if (!/^(https?:\/\/|mailto:)/i.test(url)) {
      throw new Error(`insert_hyperlink: "url" must start with http://, https://, or mailto: (got "${url}").`)
    }
    return Word.run(async context => {
      const selection = context.document.getSelection()
      selection.load('text')
      await context.sync()
      const hasSelection = (selection.text ?? '').length > 0

      if (rawText !== undefined && String(rawText).trim().length > 0) {
        const displayText = normalizeLineBreaks(stripMarkdown(String(rawText))).replace(/\n+/g, ' ')
        const inserted = selection.insertText(
          displayText,
          hasSelection ? Word.InsertLocation.replace : Word.InsertLocation.end,
        )
        inserted.hyperlink = url
        inserted.getRange('End').select()
      } else {
        if (!hasSelection) {
          throw new Error(
            'insert_hyperlink: nothing is selected and no "text" was provided. Select text first or pass "text".',
          )
        }
        selection.hyperlink = url
      }

      await context.sync()
      return `Successfully inserted hyperlink to ${url}`
    })
  },

  setHeaderFooter: async (args: any) => {
    const { target, text: rawText, sectionIndex = 0 } = args
    if (target !== 'header' && target !== 'footer') {
      throw new Error(`set_header_footer: "target" must be "header" or "footer" (got "${target}").`)
    }
    if (!Number.isInteger(sectionIndex) || sectionIndex < 0) {
      throw new Error(`set_header_footer: "sectionIndex" must be a non-negative integer (got ${sectionIndex}).`)
    }
    const cleanText = normalizeLineBreaks(stripMarkdown(String(rawText ?? '')))
    return Word.run(async context => {
      const sections = context.document.sections
      sections.load('items')
      await context.sync()
      if (sectionIndex >= sections.items.length) {
        throw new Error(
          `set_header_footer: sectionIndex ${sectionIndex} out of range (document has ${sections.items.length} section(s)).`,
        )
      }
      const section = sections.items[sectionIndex]
      const hfBody =
        target === 'header'
          ? section.getHeader(Word.HeaderFooterType.primary)
          : section.getFooter(Word.HeaderFooterType.primary)
      hfBody.clear()
      if (cleanText.length > 0) {
        hfBody.insertText(cleanText, Word.InsertLocation.start)
      }
      await context.sync()
      return `Successfully updated primary ${target} for section ${sectionIndex}`
    })
  },
}

export type WordToolName = keyof typeof wordToolExecutors

export function getWordTool(name: string) {
  const fn = wordToolExecutors[name as WordToolName]
  if (!fn) throw new Error(`getWordTool: no local executor for Word tool "${name}"`)
  return fn
}

/**
 * Read the current Word selection as clean text (tracked-change deletions stripped).
 * Use this instead of `range.text` anywhere selection text is passed to the LLM.
 */
export async function getCleanSelectedText(): Promise<string> {
  return Word.run(async context => {
    const sel = context.document.getSelection()
    // See getSelectedText: getOoxml() throws on a collapsed selection.
    sel.load('text')
    await context.sync()
    if ((sel.text ?? '').length === 0) return ''

    const ooxmlResult = sel.getOoxml()
    await context.sync()
    return sanitizeWordText(toDisplayText(parseOoxml(ooxmlResult.value)))
  })
}

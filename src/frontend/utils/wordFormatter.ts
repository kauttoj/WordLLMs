import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { Ref } from 'vue'

import { detachFromInheritedList, getBlockAnchor } from '@/utils/wordTools'

/**
 * Convert Markdown to clean, Word-friendly sanitized HTML.
 *
 * Uses `marked` (GFM tables, headings, lists, blockquotes, inline bold/italic/code/links)
 * followed by `DOMPurify` so arbitrary LLM output can never inject scripts or unsafe markup
 * before reaching `Word.Range.insertHtml()`.
 */
const WORD_SAFE_HTML_TAGS = [
  'p',
  'br',
  'strong',
  'b',
  'em',
  'i',
  'u',
  's',
  'del',
  'code',
  'pre',
  'blockquote',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'ul',
  'ol',
  'li',
  'table',
  'thead',
  'tbody',
  'tr',
  'th',
  'td',
  'a',
  'hr',
  'sub',
  'sup',
]

const WORD_SAFE_HTML_ATTRS = ['href', 'title', 'colspan', 'rowspan']

export function markdownToWordHtml(markdown: string, inlineIfSingleParagraph = false): string {
  const rawHtml = marked.parse(markdown, { async: false, gfm: true, breaks: true }) as string
  const sanitized = DOMPurify.sanitize(rawHtml, {
    ALLOWED_TAGS: WORD_SAFE_HTML_TAGS,
    ALLOWED_ATTR: WORD_SAFE_HTML_ATTRS,
  }).trim()

  if (inlineIfSingleParagraph) {
    const singleParagraph = sanitized.match(/^<p>([\s\S]*?)<\/p>$/i)
    if (singleParagraph && !/<\/?(?:p|div|h[1-6]|ul|ol|li|table|blockquote|pre|hr)\b/i.test(singleParagraph[1])) {
      return singleParagraph[1]
    }
  }

  return sanitized
}

class WordFormatter {
  static async insertFormattedResult(result: string, insertType: Ref<string>): Promise<void> {
    if (!result || typeof result !== 'string') return
    if (insertType.value === 'NoAction') return

    const html = markdownToWordHtml(result, insertType.value === 'append')
    if (!html) return

    await Word.run(async context => {
      const range = context.document.getSelection()
      let inserted: Word.Range

      if (insertType.value === 'replace') {
        inserted = range.insertHtml(html, Word.InsertLocation.replace)
      } else if (insertType.value === 'append') {
        inserted = range.insertHtml(html, Word.InsertLocation.end)
      } else if (insertType.value === 'newLine') {
        const anchor = await getBlockAnchor(context, range, 'After')
        const carrier = anchor.insertParagraph('', 'After')
        await detachFromInheritedList(context, [carrier])
        inserted = carrier.insertHtml(html, Word.InsertLocation.replace)
      } else {
        inserted = range.insertHtml(html, Word.InsertLocation.replace)
      }

      inserted.getRange('End').select()
      await context.sync()
    })
  }
}

export { WordFormatter }

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { insertFormattedResult, insertResult } from '@/api/common'
import { markdownToWordHtml, WordFormatter } from '@/utils/wordFormatter'

function setupWordMock(overrides?: { insertHtmlThrows?: boolean }) {
  const calls: { op: string; args: any[] }[] = []

  const makeRange = (label = 'range'): any => ({
    insertHtml: vi.fn((html: string, loc: string) => {
      calls.push({ op: `${label}.insertHtml`, args: [html, loc] })
      if (overrides?.insertHtmlThrows) throw new Error('HTML insert failed')
      return makeRange('insertedHtml')
    }),
    insertText: vi.fn((text: string, loc: string) => {
      calls.push({ op: `${label}.insertText`, args: [text, loc] })
      return makeRange('insertedText')
    }),
    insertParagraph: vi.fn((text: string, loc: string) => {
      calls.push({ op: `${label}.insertParagraph`, args: [text, loc] })
      return makeParagraph(text)
    }),
    getRange: vi.fn((loc: string) => {
      calls.push({ op: `${label}.getRange`, args: [loc] })
      return makeRange(`${label}.${loc}`)
    }),
    select: vi.fn(() => {
      calls.push({ op: `${label}.select`, args: [] })
    }),
    paragraphs: {
      items: [makeParagraph('existing paragraph')],
      load: vi.fn(),
    },
  })

  function makeParagraph(text: string): any {
    return {
      text,
      isListItem: false,
      leftIndent: 0,
      firstLineIndent: 0,
      styleBuiltIn: 'Normal',
      load: vi.fn(),
      detachFromList: vi.fn(),
      insertParagraph: vi.fn((t: string, loc: string) => {
        calls.push({ op: 'para.insertParagraph', args: [t, loc] })
        return makeParagraph(t)
      }),
      insertHtml: vi.fn((html: string, loc: string) => {
        calls.push({ op: 'para.insertHtml', args: [html, loc] })
        if (overrides?.insertHtmlThrows) throw new Error('HTML insert failed')
        return makeRange('paraInsertedHtml')
      }),
      getRange: vi.fn((loc: string) => makeRange(`para.${loc}`)),
    }
  }

  const selection = makeRange('selection')
  const context = {
    document: {
      getSelection: vi.fn(() => selection),
    },
    sync: vi.fn(async () => {
      calls.push({ op: 'sync', args: [] })
    }),
  }

  ;(globalThis as any).Word = {
    InsertLocation: {
      replace: 'Replace',
      start: 'Start',
      end: 'End',
      before: 'Before',
      after: 'After',
    },
    run: vi.fn(async (cb: (ctx: any) => Promise<any>) => cb(context)),
  }

  return { calls, context, selection }
}

describe('markdownToWordHtml', () => {
  it('keeps inline bold, italic, and code inside a single paragraph', () => {
    const html = markdownToWordHtml('Hello **bold** and *italic* and `code`!')
    expect(html).toContain('<strong>bold</strong>')
    expect(html).toContain('<em>italic</em>')
    expect(html).toContain('<code>code</code>')
    expect(html.match(/<p>/g)?.length).toBe(1)
  })

  it('unwraps solitary paragraph when inlineIfSingleParagraph is true', () => {
    const html = markdownToWordHtml('Hello **world**', true)
    expect(html).toBe('Hello <strong>world</strong>')
  })

  it('preserves block HTML for headings, lists, and GFM tables', () => {
    const md = '# Title\n\n- Item A\n- Item B\n\n| Col1 | Col2 |\n|---|---|\n| 1 | 2 |'
    const html = markdownToWordHtml(md, true)
    expect(html).toContain('<h1>Title</h1>')
    expect(html).toContain('<ul>')
    expect(html).toContain('<li>Item A</li>')
    expect(html).toContain('<table>')
  })

  it('strips unsafe scripts and event handlers via DOMPurify', () => {
    const html = markdownToWordHtml('Safe <script>alert(1)</script><img src=x onerror=alert(2)> text')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('onerror')
    expect(html).toContain('Safe')
  })
})

describe('WordFormatter & common.ts insertion', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    delete (globalThis as any).Word
  })

  it('inserts formatted HTML on replace without splitting inline formatting into paragraphs', async () => {
    const { calls } = setupWordMock()
    await WordFormatter.insertFormattedResult('This is **bold** and ***both***.', ref('replace'))
    const htmlCall = calls.find(c => c.op === 'selection.insertHtml')
    expect(htmlCall).toBeDefined()
    expect(htmlCall!.args[1]).toBe('Replace')
    expect(htmlCall!.args[0]).toContain('<strong>bold</strong>')
    expect(htmlCall!.args[0]).toContain('<strong>both</strong>')
  })

  it('unwraps inline append HTML and uses End location', async () => {
    const { calls } = setupWordMock()
    await WordFormatter.insertFormattedResult('added **inline**', ref('append'))
    const htmlCall = calls.find(c => c.op === 'selection.insertHtml')
    expect(htmlCall).toBeDefined()
    expect(htmlCall!.args[1]).toBe('End')
    expect(htmlCall!.args[0]).toBe('added <strong>inline</strong>')
  })

  it('inserts newLine HTML in a fresh detached paragraph after the containing block', async () => {
    const { calls } = setupWordMock()
    await WordFormatter.insertFormattedResult('- First\n- Second', ref('newLine'))
    expect(calls.some(c => c.op === 'para.insertParagraph' && c.args[1] === 'After')).toBe(true)
    const htmlCall = calls.find(c => c.op === 'para.insertHtml')
    expect(htmlCall).toBeDefined()
    expect(htmlCall!.args[0]).toContain('<ul>')
  })

  it('falls back cleanly to awaited plain-text insertResult when insertHtml throws', async () => {
    const { calls } = setupWordMock({ insertHtmlThrows: true })
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await insertFormattedResult('Line 1\nLine 2', ref('replace'))
    expect(warnSpy).toHaveBeenCalled()
    expect(calls.some(c => c.op === 'selection.insertText' && c.args[0] === 'Line 1')).toBe(true)
    expect(calls.some(c => c.op === 'insertedText.insertParagraph' && c.args[0] === 'Line 2')).toBe(true)
  })

  it('insertResult returns an awaitable Promise and handles NoAction cleanly', async () => {
    const { calls } = setupWordMock()
    await insertResult('ignored', ref('NoAction'))
    expect(calls.length).toBe(0)
  })
})

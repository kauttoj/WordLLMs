import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { toBackendName, toFrontendName } from '@/api/toolNames'
import { LEGACY_28_WORD_TOOLS, reconcileEnabledWordTools } from '@/utils/toolPreferences'
import {
  formatOfficeError,
  getCleanSelectedText,
  getWordTool,
  isWordApiSupported,
  MAX_SEARCH_LEN,
  normalizeLineBreaks,
  normalizeTableData,
  parseOoxml,
  prepareSearchText,
  resolveAnchors,
  sanitizeBookmarkName,
  stripMarkdown,
  synthesiseUniqueAnchor,
  wordToolExecutors,
} from '@/utils/wordTools'

function wrapOoxml(bodyInnerXml: string, extraPartsXml = ''): string {
  return `<?xml version="1.0" encoding="UTF-8"?>
<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage">
  <pkg:part pkg:name="/word/document.xml" pkg:contentType="application/xml">
    <pkg:xmlData>
      <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                  xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">
        <w:body>${bodyInnerXml}</w:body>
      </w:document>
    </pkg:xmlData>
  </pkg:part>
  ${extraPartsXml}
</pkg:package>`
}

interface MockWordOptions {
  bodyOoxml?: string
  selectionText?: string
  selectionOoxml?: string
  changeTrackingMode?: string
  supportedSets?: Record<string, string[]>
  insertTextThrows?: boolean
  tables?: {
    rowCount: number
    isUniform: boolean
    headerRowCount?: number
    rows: string[][]
  }[]
  paragraphs?: {
    text: string
    styleBuiltIn?: string
    style?: string
    isListItem?: boolean
    alignment?: string
    lineSpacing?: number
    spaceBefore?: number
    spaceAfter?: number
    leftIndent?: number
    rightIndent?: number
    firstLineIndent?: number
  }[]
  bookmarks?: Record<string, string>
  contentControls?: { tag: string; title: string; text: string }[]
  comments?: {
    id: string
    authorName: string
    content: string
    creationDate?: Date
    resolved: boolean
    anchoredText: string
    replies?: { authorName: string; content: string; creationDate?: Date }[]
  }[]
  trackedChanges?: { author: string; date?: Date; type: string; text: string }[]
  sections?: { header: string; footer: string }[]
  footnotes?: string[]
  pageCount?: number
  docProps?: { title?: string; author?: string; subject?: string; keywords?: string }
  emptyContentControlOnInsert?: boolean
}

function createMockWordEnv(opts: MockWordOptions = {}) {
  const state = {
    changeTrackingMode: opts.changeTrackingMode ?? 'Off',
    syncCount: 0,
    searchQueries: [] as { query: string; matchCase?: boolean; scope: string }[],
    insertedTexts: [] as { text: string; location: string; trackingMode: string }[],
    selectedLabels: [] as string[],
    bookmarksAdded: [] as string[],
    deletedCount: 0,
    clearedDesktopFormatting: false,
    fontMutations: {} as Record<string, any>,
    styleMutations: [] as { kind: 'styleBuiltIn' | 'style'; value: string }[],
    tableInserts: [] as { rows: number; cols: number; data: string[][] }[],
    tableCellEdits: [] as { tableIndex: number; row: number; col: number; value: string }[],
    tableRowAdds: [] as { tableIndex: number; location: string; values: string[][] }[],
    tableRowDeletes: [] as { tableIndex: number; row: number; count: number }[],
    listLevelSets: [] as { level: number; kind: string }[],
    listItemLevels: [] as { text: string; level: number }[],
    footnotesInserted: [] as string[],
    hyperlinksSet: [] as { text: string; url: string }[],
    headerFooterUpdates: [] as { sectionIndex: number; target: string; text: string }[],
    commentActions: [] as { id: string; action: string; replyText?: string }[],
    trackedChangeActions: [] as { index: number; action: string }[],
    pageBreaksInserted: [] as { location: string }[],
    imagesInserted: [] as { base64: string; width?: number; height?: number; location: string }[],
  }

  const bodyOoxml =
    opts.bodyOoxml ??
    wrapOoxml(
      '<w:p><w:r><w:t>Hello world. Second sentence here.</w:t></w:r></w:p>' +
        '<w:p><w:r><w:t>Another paragraph for testing.</w:t></w:r></w:p>',
    )
  const parsedBodyText = parseOoxml(bodyOoxml).cleanText

  const makeRange = (text: string, posIndex = 0, label = 'range'): any => {
    const r: any = {
      text,
      _pos: posIndex,
      style: 'Heading 1',
      styleBuiltIn: 'Heading1',
      hyperlink: '',
      font: new Proxy(
        {
          name: 'Calibri',
          size: 11,
          bold: false,
          italic: false,
          underline: 'None',
          strikeThrough: false,
          subscript: false,
          superscript: false,
          color: '#000000',
          highlightColor: null,
        },
        {
          set(target: any, prop: string, val: any) {
            target[prop] = val
            state.fontMutations[prop] = val
            return true
          },
        },
      ),
      load: vi.fn(),
      getOoxml: vi.fn(() => ({
        value:
          opts.selectionOoxml ??
          wrapOoxml(`<w:p><w:r><w:t>${text}</w:t></w:r></w:p>`),
      })),
      getRange: vi.fn((loc: string) => makeRange(text, posIndex, `${label}.${loc}`)),
      select: vi.fn(() => {
        state.selectedLabels.push(label)
      }),
      delete: vi.fn(() => {
        state.deletedCount++
      }),
      insertText: vi.fn((t: string, loc: string) => {
        if (opts.insertTextThrows) {
          const err: any = new Error('GeneralException')
          err.name = 'OfficeExtension.Error'
          err.code = 'GeneralException'
          throw err
        }
        state.insertedTexts.push({ text: t, location: loc, trackingMode: queuedTrackingMode })
        const newR = makeRange(t, posIndex, 'insertedText')
        newR.paragraphs = {
          items: t.split('\n').map(line => makeParagraph({ text: line })),
          load: vi.fn(),
        }
        return newR
      }),
      insertParagraph: vi.fn((t: string, loc: string) => {
        const p = makeParagraph({ text: t })
        state.insertedTexts.push({ text: t, location: `para:${loc}`, trackingMode: state.changeTrackingMode })
        return p
      }),
      insertInlinePictureFromBase64: vi.fn((b64: string, loc: string) => {
        const img: any = { width: undefined, height: undefined }
        state.imagesInserted.push({ base64: b64, location: loc })
        return new Proxy(img, {
          set(target, prop, val) {
            target[prop as string] = val
            const last = state.imagesInserted[state.imagesInserted.length - 1]
            if (prop === 'width') last.width = val
            if (prop === 'height') last.height = val
            return true
          },
        })
      }),
      insertBookmark: vi.fn((name: string) => {
        state.bookmarksAdded.push(name)
      }),
      getBookmarks: vi.fn(() => ({ value: Object.keys(opts.bookmarks ?? {}) })),
      insertContentControl: vi.fn(() => {
        const cc: any = {
          title: '',
          tag: '',
          appearance: 'BoundingBox',
          text: opts.emptyContentControlOnInsert ? '' : text,
          load: vi.fn(),
          delete: vi.fn(),
          getRange: vi.fn((loc: string) => makeRange(text, posIndex, `cc.${loc}`)),
        }
        return cc
      }),
      insertComment: vi.fn((commentText: string) => ({
        authorName: 'Test Author',
        content: commentText,
        load: vi.fn(),
      })),
      insertFootnote: vi.fn((fnText: string) => {
        state.footnotesInserted.push(fnText)
        return {}
      }),
      expandTo: vi.fn((other: any) => makeRange(`${text}...${other.text}`, posIndex, `expanded(${label})`) ),
      compareLocationWith: vi.fn((other: any) => {
        if (label === 'selection') {
          return { value: 'Contains' }
        }
        if (posIndex < other._pos) return { value: 'Before' }
        if (posIndex > other._pos) return { value: 'After' }
        return { value: 'Equal' }
      }),
      search: vi.fn((q: string, searchOpts?: { matchCase?: boolean }) => {
        if (q.length > 255) {
          const err: any = new Error('SearchStringInvalidOrTooLong')
          err.name = 'OfficeExtension.Error'
          err.code = 'SearchStringInvalidOrTooLong'
          throw err
        }
        state.searchQueries.push({ query: q, matchCase: searchOpts?.matchCase, scope: label })
        const hay = searchOpts?.matchCase ? text : text.toLowerCase()
        const ndl = searchOpts?.matchCase ? q : q.toLowerCase()
        const items: any[] = []
        let idx = 0
        while (ndl.length > 0) {
          const found = hay.indexOf(ndl, idx)
          if (found === -1) break
          items.push(makeRange(text.slice(found, found + q.length), found, `match(${q.slice(0, 12)})`))
          idx = found + 1
        }
        return { items, load: vi.fn() }
      }),
      paragraphs: {
        items: (opts.paragraphs ?? [{ text: text || 'Cursor paragraph' }]).map(p => makeParagraph(p)),
        load: vi.fn(),
      },
    }

    // Track hyperlink + style mutations via defineProperty
    let _style = r.style
    let _styleBuiltIn = r.styleBuiltIn
    let _hyperlink = r.hyperlink
    Object.defineProperties(r, {
      style: {
        get: () => _style,
        set: (v: string) => {
          _style = v
          state.styleMutations.push({ kind: 'style', value: v })
        },
      },
      styleBuiltIn: {
        get: () => _styleBuiltIn,
        set: (v: string) => {
          _styleBuiltIn = v
          state.styleMutations.push({ kind: 'styleBuiltIn', value: v })
        },
      },
      hyperlink: {
        get: () => _hyperlink,
        set: (v: string) => {
          _hyperlink = v
          state.hyperlinksSet.push({ text: r.text, url: v })
        },
      },
    })
    return r
  }

  function makeParagraph(p: NonNullable<MockWordOptions['paragraphs']>[number]): any {
    let _style = p.style ?? 'Normal'
    let _styleBuiltIn = p.styleBuiltIn ?? 'Normal'
    const para: any = {
      text: p.text,
      isListItem: p.isListItem ?? false,
      alignment: p.alignment ?? 'Left',
      lineSpacing: p.lineSpacing ?? 12,
      spaceBefore: p.spaceBefore ?? 0,
      spaceAfter: p.spaceAfter ?? 8,
      leftIndent: p.leftIndent ?? 0,
      rightIndent: p.rightIndent ?? 0,
      firstLineIndent: p.firstLineIndent ?? 0,
      listItem: {
        set level(v: number) {
          state.listItemLevels.push({ text: p.text, level: v })
        },
      },
      load: vi.fn(),
      detachFromList: vi.fn(() => {
        para.isListItem = false
      }),
      select: vi.fn(() => {
        state.selectedLabels.push(`para(${p.text})`)
      }),
      getRange: vi.fn((loc: string) => makeRange(p.text, 0, `para.${loc}`)),
      insertParagraph: vi.fn((t: string, loc: string) => {
        state.insertedTexts.push({ text: t, location: `para:${loc}`, trackingMode: state.changeTrackingMode })
        return makeParagraph({ text: t })
      }),
      insertBreak: vi.fn((_type: string, loc: string) => {
        state.pageBreaksInserted.push({ location: loc })
      }),
      insertInlinePictureFromBase64: vi.fn((b64: string, loc: string) => {
        const img: any = { width: undefined, height: undefined }
        state.imagesInserted.push({ base64: b64, location: loc })
        return new Proxy(img, {
          set(target, prop, val) {
            target[prop as string] = val
            const last = state.imagesInserted[state.imagesInserted.length - 1]
            if (prop === 'width') last.width = val
            if (prop === 'height') last.height = val
            return true
          },
        })
      }),
      insertTable: vi.fn((rows: number, cols: number, _loc: string, data: string[][]) => {
        state.tableInserts.push({ rows, cols, data })
        return {
          styleBuiltIn: '',
          getRange: vi.fn((loc: string) => makeRange('', 0, `table.${loc}`)),
        }
      }),
      startNewList: vi.fn(() => ({
        load: vi.fn(),
        insertParagraph: vi.fn((t: string) => makeParagraph({ text: t, isListItem: true })),
        setLevelBullet: vi.fn((lvl: number) => {
          state.listLevelSets.push({ level: lvl, kind: 'bullet' })
        }),
        setLevelNumbering: vi.fn((lvl: number) => {
          state.listLevelSets.push({ level: lvl, kind: 'number' })
        }),
        setLevelIndents: vi.fn(),
        paragraphs: { items: [], load: vi.fn() },
      })),
    }
    Object.defineProperties(para, {
      style: {
        get: () => _style,
        set: (v: string) => {
          _style = v
          state.styleMutations.push({ kind: 'style', value: v })
        },
      },
      styleBuiltIn: {
        get: () => _styleBuiltIn,
        set: (v: string) => {
          _styleBuiltIn = v
          state.styleMutations.push({ kind: 'styleBuiltIn', value: v })
        },
      },
    })
    return para
  }

  const selection = makeRange(opts.selectionText ?? 'selected text', 0, 'selection')

  const tableItems = (opts.tables ?? []).map((t, tIdx) => ({
    rowCount: t.rowCount,
    isUniform: t.isUniform,
    headerRowCount: t.headerRowCount ?? 1,
    get values() {
      throw new Error('BUG: table.values should not be accessed on merged/non-uniform tables!')
    },
    rows: {
      items: t.rows.map(rowCells => ({
        cellCount: rowCells.length,
        cells: {
          items: rowCells.map(val => ({ value: val })),
          load: vi.fn(),
        },
      })),
      load: vi.fn(),
    },
    load: vi.fn(),
    getCell: vi.fn((r: number, c: number) => ({
      set value(v: string) {
        state.tableCellEdits.push({ tableIndex: tIdx, row: r, col: c, value: v })
      },
    })),
    addRows: vi.fn((loc: string, _count: number, values: string[][]) => {
      state.tableRowAdds.push({ tableIndex: tIdx, location: loc, values })
    }),
    deleteRows: vi.fn((row: number, count: number) => {
      state.tableRowDeletes.push({ tableIndex: tIdx, row, count })
    }),
  }))

  const commentItems = (opts.comments ?? []).map(c => ({
    id: c.id,
    authorName: c.authorName,
    content: c.content,
    creationDate: c.creationDate ?? new Date('2026-10-01T10:00:00Z'),
    _resolved: c.resolved,
    get resolved() {
      return this._resolved
    },
    set resolved(v: boolean) {
      this._resolved = v
      state.commentActions.push({ id: c.id, action: v ? 'resolve' : 'reopen' })
    },
    replies: {
      items: (c.replies ?? []).map(rep => ({
        authorName: rep.authorName,
        content: rep.content,
        creationDate: rep.creationDate ?? new Date('2026-10-02T10:00:00Z'),
      })),
    },
    getRange: vi.fn(() => makeRange(c.anchoredText, 0, `comment(${c.id})`)),
    reply: vi.fn((txt: string) => {
      state.commentActions.push({ id: c.id, action: 'reply', replyText: txt })
    }),
    delete: vi.fn(() => {
      state.commentActions.push({ id: c.id, action: 'delete' })
    }),
  }))

  const trackedChangeItems = (opts.trackedChanges ?? []).map((tc, idx) => ({
    author: tc.author,
    date: tc.date ?? new Date('2026-11-01T12:00:00Z'),
    type: tc.type,
    text: tc.text,
    accept: vi.fn(() => {
      state.trackedChangeActions.push({ index: idx, action: 'accept' })
    }),
    reject: vi.fn(() => {
      state.trackedChangeActions.push({ index: idx, action: 'reject' })
    }),
  }))

  const sectionItems = (opts.sections ?? [{ header: 'Doc Header', footer: 'Page 1' }]).map((s, sIdx) => ({
    getHeader: vi.fn(() => ({
      text: s.header,
      load: vi.fn(),
      clear: vi.fn(() => {
        state.headerFooterUpdates.push({ sectionIndex: sIdx, target: 'header:clear', text: '' })
      }),
      insertText: vi.fn((t: string) => {
        state.headerFooterUpdates.push({ sectionIndex: sIdx, target: 'header', text: t })
      }),
    })),
    getFooter: vi.fn(() => ({
      text: s.footer,
      load: vi.fn(),
      clear: vi.fn(() => {
        state.headerFooterUpdates.push({ sectionIndex: sIdx, target: 'footer:clear', text: '' })
      }),
      insertText: vi.fn((t: string) => {
        state.headerFooterUpdates.push({ sectionIndex: sIdx, target: 'footer', text: t })
      }),
    })),
  }))

  const footnoteItems = (opts.footnotes ?? []).map(txt => ({
    body: { text: txt },
  }))

  const body: any = {
    getOoxml: vi.fn(() => ({ value: bodyOoxml })),
    paragraphs: {
      items: (opts.paragraphs ?? [{ text: 'First paragraph' }]).map(p => makeParagraph(p)),
      load: vi.fn(),
    },
    tables: {
      items: tableItems,
      load: vi.fn(),
    },
    footnotes: {
      items: footnoteItems,
      load: vi.fn(),
    },
    getComments: vi.fn(() => ({
      items: commentItems,
      load: vi.fn(),
    })),
    getTrackedChanges: vi.fn(() => ({
      items: trackedChangeItems,
      load: vi.fn(),
    })),
    select: vi.fn(() => {
      state.selectedLabels.push('body')
    }),
    getRange: vi.fn((loc?: string) => makeRange(parsedBodyText, 0, `body.${loc ?? 'Whole'}`)),
    insertParagraph: vi.fn((t: string, loc: string) => {
      state.insertedTexts.push({ text: t, location: `body:${loc}`, trackingMode: state.changeTrackingMode })
      return makeParagraph({ text: t })
    }),
    search: vi.fn((q: string, searchOpts?: { matchCase?: boolean }) => {
      if (q.length > 255) {
        const err: any = new Error('SearchStringInvalidOrTooLong')
        err.name = 'OfficeExtension.Error'
        err.code = 'SearchStringInvalidOrTooLong'
        throw err
      }
      state.searchQueries.push({ query: q, matchCase: searchOpts?.matchCase, scope: 'body' })
      const hay = searchOpts?.matchCase ? parsedBodyText : parsedBodyText.toLowerCase()
      const ndl = searchOpts?.matchCase ? q : q.toLowerCase()
      const items: any[] = []
      let idx = 0
      while (ndl.length > 0) {
        const found = hay.indexOf(ndl, idx)
        if (found === -1) break
        items.push(makeRange(parsedBodyText.slice(found, found + q.length), found, `bodyMatch(${q.slice(0, 12)})`))
        idx = found + 1
      }
      return { items, load: vi.fn() }
    }),
  }

  let queuedTrackingMode = state.changeTrackingMode
  const documentObj: any = {
    body,
    sections: { items: sectionItems, load: vi.fn() },
    properties: {
      title: opts.docProps?.title ?? '',
      author: opts.docProps?.author ?? '',
      subject: opts.docProps?.subject ?? '',
      keywords: opts.docProps?.keywords ?? '',
      load: vi.fn(),
    },
    activeWindow: {
      activePane: {
        pages: {
          items: Array.from({ length: opts.pageCount ?? 3 }, () => ({})),
          load: vi.fn(),
        },
      },
    },
    selection: {
      clearFormatting: vi.fn(() => {
        state.clearedDesktopFormatting = true
      }),
    },
    contentControls: {
      items: (opts.contentControls ?? []).map(cc => ({
        tag: cc.tag,
        title: cc.title,
        getRange: vi.fn(() => makeRange(cc.text, 0, `legacyCC(${cc.title})`)),
      })),
      load: vi.fn(),
    },
    get changeTrackingMode() {
      return state.changeTrackingMode
    },
    set changeTrackingMode(v: string) {
      queuedTrackingMode = v
    },
    load: vi.fn(),
    getSelection: vi.fn(() => selection),
    getBookmarkRangeOrNullObject: vi.fn((name: string) => {
      const foundText = opts.bookmarks?.[name]
      if (foundText !== undefined) {
        const r = makeRange(foundText, 0, `bookmark(${name})`)
        r.isNullObject = false
        return r
      }
      return { isNullObject: true, load: vi.fn() }
    }),
  }

  const context: any = {
    document: documentObj,
    sync: vi.fn(async () => {
      state.syncCount++
      state.changeTrackingMode = queuedTrackingMode
    }),
  }

  const supported = opts.supportedSets ?? {
    WordApi: ['1.1', '1.2', '1.3', '1.4', '1.5', '1.6', '1.7', '1.8', '1.9'],
    WordApiDesktop: ['1.1', '1.2', '1.3', '1.4'],
  }

  ;(globalThis as any).Office = {
    context: {
      requirements: {
        isSetSupported: (set: string, ver: string) => Boolean(supported[set]?.includes(ver)),
      },
    },
  }
  ;(globalThis as any).Word = {
    ChangeTrackingMode: { off: 'Off', trackAll: 'TrackAll', trackMineOnly: 'TrackMineOnly' },
    InsertLocation: { replace: 'Replace', start: 'Start', end: 'End', before: 'Before', after: 'After' },
    ListBullet: { solid: 'Solid', hollow: 'Hollow', square: 'Square' },
    ListNumbering: { arabic: 'Arabic', lowerLetter: 'LowerLetter', lowerRoman: 'LowerRoman' },
    HeaderFooterType: { primary: 'Primary', firstPage: 'FirstPage', evenPages: 'EvenPages' },
    run: vi.fn(async (cb: (ctx: any) => Promise<any>) => cb(context)),
  }

  return { state, context, selection, body }
}

describe('Pure Word helper invariants (Tier 1 & Tier 2)', () => {
  afterEach(() => {
    delete (globalThis as any).Office
    delete (globalThis as any).Word
  })

  it('parseOoxml scopes to /word/document.xml body, skips Fallback/moveFrom/del/comment/instrText, handles cr/br/tab', () => {
    const ooxml = wrapOoxml(
      '<w:p>' +
        '<w:r><w:t>Start </w:t></w:r>' +
        '<w:del><w:r><w:delText>DELETED</w:delText></w:r></w:del>' +
        '<w:moveFrom><w:r><w:t>MOVED_OLD</w:t></w:r></w:moveFrom>' +
        '<w:moveTo><w:r><w:t>MOVED_NEW</w:t></w:r></w:moveTo>' +
        '<mc:AlternateContent><mc:Choice><w:r><w:t> SHAPE_OK</w:t></w:r></mc:Choice><mc:Fallback><w:r><w:t> SHAPE_DUP</w:t></w:r></mc:Fallback></mc:AlternateContent>' +
        '<w:r><w:fldChar w:fldCharType="begin"/><w:instrText>ADDIN ZOTERO</w:instrText><w:fldChar w:fldCharType="separate"/><w:t> [1]</w:t><w:fldChar w:fldCharType="end"/></w:r>' +
        '<w:r><w:cr/><w:t>NextLine</w:t><w:tab/><w:t>Col2</w:t></w:r>' +
      '</w:p>',
      '<pkg:part pkg:name="/word/footnotes.xml"><pkg:xmlData><w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote><w:p><w:r><w:t>FOOTNOTE_LEAK</w:t></w:r></w:p></w:footnote></w:footnotes></pkg:xmlData></pkg:part>',
    )
    const parsed = parseOoxml(ooxml)
    expect(parsed.cleanText).toContain('Start MOVED_NEW SHAPE_OK [1]')
    expect(parsed.cleanText).toContain('NextLine\tCol2')
    expect(parsed.cleanText).not.toContain('DELETED')
    expect(parsed.cleanText).not.toContain('MOVED_OLD')
    expect(parsed.cleanText).not.toContain('SHAPE_DUP')
    expect(parsed.cleanText).not.toContain('ZOTERO')
    expect(parsed.cleanText).not.toContain('FOOTNOTE_LEAK')
  })

  it('parseOoxml throws clearly on malformed XML', () => {
    expect(() => parseOoxml('<w:document><unclosed>')).toThrow(/malformed XML/i)
  })

  it('resolveAnchors & synthesiseUniqueAnchor NEVER exceed MAX_SEARCH_LEN (255-char Word cap)', () => {
    const longPara = 'A'.repeat(120) + 'MIDDLE_SECTION_' + 'B'.repeat(250) + 'END_MARKER'
    const boundaries = Array(longPara.length).fill(false)
    const anchors = resolveAnchors(longPara, boundaries, 0, longPara.length - 1)
    expect(anchors.isSingle).toBe(false)
    expect(anchors.startAnchor.length).toBeLessThanOrEqual(MAX_SEARCH_LEN)
    expect(anchors.endAnchor.length).toBeLessThanOrEqual(MAX_SEARCH_LEN)
    expect(anchors.startAnchor.startsWith('AAAA')).toBe(true)
    expect(anchors.endAnchor.endsWith('END_MARKER')).toBe(true)

    const synth = synthesiseUniqueAnchor(longPara, boundaries, 0, longPara.length - 1)
    expect(synth.startAnchor.length).toBeLessThanOrEqual(MAX_SEARCH_LEN)
    expect(synth.endAnchor.length).toBeLessThanOrEqual(MAX_SEARCH_LEN)

    // Repeated text inside long segment also stays capped
    const repeated = 'x'.repeat(500)
    const synth2 = synthesiseUniqueAnchor(repeated, Array(500).fill(false), 10, 15)
    expect(synth2.startAnchor.length).toBeLessThanOrEqual(MAX_SEARCH_LEN)
  })

  it('normalizeLineBreaks converts standalone \\n while preserving Windows file paths', () => {
    expect(normalizeLineBreaks('Line 1\\nLine 2\r\nLine 3')).toBe('Line 1\nLine 2\nLine 3')
    expect(normalizeLineBreaks('Path is C:\\new_folder\\notes.txt here')).toBe('Path is C:\\new_folder\\notes.txt here')
  })

  it('stripMarkdown strips markdown dumps without corrupting Python __init__ identifiers', () => {
    const pad = 'Word '.repeat(35)
    const input = `${pad}\n## Heading\nUse **bold** and __multi word__ and keep __init__ and __name__ intact.`
    const out = stripMarkdown(input)
    expect(out).not.toContain('## Heading')
    expect(out).not.toContain('**bold**')
    expect(out).toContain('multi word')
    expect(out).toContain('__init__')
    expect(out).toContain('__name__')
  })

  it('sanitizeBookmarkName enforces Word native bookmark rules (letter start, <=40 chars)', () => {
    expect(sanitizeBookmarkName('Section 1 Overview!')).toBe('Section_1_Overview_')
    expect(sanitizeBookmarkName('123intro')).toBe('b_123intro')
    expect(sanitizeBookmarkName('a'.repeat(60)).length).toBe(40)
    expect(() => sanitizeBookmarkName('   !!!  ')).toThrow()
  })

  it('normalizeTableData pads ragged rows and stringifies non-string cells', () => {
    const out = normalizeTableData(2, 3, [['Header', 42], [null]])
    expect(out).toEqual([
      ['Header', '42', ''],
      ['', '', ''],
    ])
    expect(() => normalizeTableData(0, 2)).toThrow()
  })

  it('formatOfficeError extracts debugInfo without leaking fullStatements', () => {
    const msg = formatOfficeError({
      message: 'GeneralException',
      code: 'GeneralException',
      debugInfo: {
        errorLocation: 'Range.insertText',
        statement: 'v.insertText(...)',
        fullStatements: ['SECRET DOCUMENT TEXT'],
      },
    })
    expect(msg).toContain('Range.insertText')
    expect(msg).not.toContain('SECRET DOCUMENT TEXT')
  })

  it('prepareSearchText rejects tabs/NBSP and strips newlines', () => {
    expect(prepareSearchText('Hello\nWorld')).toBe('HelloWorld')
    expect(() => prepareSearchText('col1\tcol2')).toThrow(/TAB/)
    expect(() => prepareSearchText('a\u00a0b')).toThrow(/NBSP/)
  })

  it('isWordApiSupported degrades safely when Office is undefined', () => {
    expect(isWordApiSupported('WordApi', '1.6')).toBe(false)
  })
})

describe('All 39 Word tool executors (Tier 1, 2, 3)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    delete (globalThis as any).Office
    delete (globalThis as any).Word
  })

  it('registers exactly 39 Word tools with exact camelCase <-> snake_case round-trip', () => {
    const keys = Object.keys(wordToolExecutors)
    expect(keys.length).toBe(39)
    for (const k of keys) {
      expect(toFrontendName(toBackendName(k))).toBe(k)
      expect(typeof getWordTool(k)).toBe('function')
    }
    expect(() => getWordTool('nonExistentTool')).toThrow()
  })

  it('getSelectedText & getCleanSelectedText handle collapsed and non-empty selections', async () => {
    createMockWordEnv({ selectionText: '' })
    expect(await wordToolExecutors.getSelectedText()).toContain('nothing is selected')
    expect(await getCleanSelectedText()).toBe('')

    createMockWordEnv({ selectionText: 'Alpha beta' })
    expect(await wordToolExecutors.getSelectedText()).toBe('Alpha beta')
    expect(await getCleanSelectedText()).toBe('Alpha beta')
  })

  it('getDocumentContent reads sanitized clean text', async () => {
    createMockWordEnv()
    const content = await wordToolExecutors.getDocumentContent()
    expect(content).toContain('Hello world. Second sentence here.')
    expect(content).toContain('Another paragraph for testing.')
  })

  it('getDocumentProperties returns pageCount on Desktop 1.2 and cross-platform metadata', async () => {
    createMockWordEnv({
      pageCount: 7,
      docProps: { title: 'Spec', author: 'Alice' },
    })
    const parsed = JSON.parse(await wordToolExecutors.getDocumentProperties())
    expect(parsed.pageCount).toBe(7)
    expect(parsed.metadata).toEqual({ title: 'Spec', author: 'Alice' })

    // Without WordApiDesktop 1.2, pageCount is omitted cleanly
    createMockWordEnv({ supportedSets: { WordApi: ['1.4'] } })
    const webParsed = JSON.parse(await wordToolExecutors.getDocumentProperties())
    expect(webParsed.pageCount).toBeUndefined()
  })

  it('searchAndReplace handles >255-char queries without SearchStringInvalidOrTooLong and toggles Track Changes once', async () => {
    const longSentence = 'The quick brown fox jumps over the lazy dog repeatedly. '.repeat(6).trim()
    expect(longSentence.length).toBeGreaterThan(255)
    const { state } = createMockWordEnv({
      bodyOoxml: wrapOoxml(`<w:p><w:r><w:t>${longSentence}</w:t></w:r></w:p>`),
      changeTrackingMode: 'Off',
    })
    const res = await wordToolExecutors.searchAndReplace({
      searchText: longSentence,
      replaceText: 'Short replacement.',
      matchCase: false,
    })
    expect(res).toContain('Replaced 1 occurrence(s)')
    expect(state.searchQueries.every(q => q.query.length <= 255)).toBe(true)
    expect(state.insertedTexts[0].trackingMode).toBe('TrackAll')
    expect(state.changeTrackingMode).toBe('Off')
  })

  it('replaceSelectedText restores changeTrackingMode WITH sync even when insertText throws', async () => {
    const { state } = createMockWordEnv({
      selectionText: 'broken range',
      changeTrackingMode: 'Off',
      insertTextThrows: true,
    })
    await expect(
      wordToolExecutors.replaceSelectedText({ newText: 'new text' }),
    ).rejects.toThrow(/Word\.insertText failed/)
    // Crucial Tier 1 fix: Track Changes MUST be restored to Off (and synced!)
    expect(state.changeTrackingMode).toBe('Off')
  })

  it('searchAndReplaceInSelection respects matchCase=false on fast path', async () => {
    const { state } = createMockWordEnv({
      selectionText: 'Hello hello HELLO',
      changeTrackingMode: 'Off',
    })
    const res = await wordToolExecutors.searchAndReplaceInSelection({
      searchText: 'hello',
      replaceText: 'hi',
      matchCase: false,
    })
    expect(res).toContain('Replaced 3 occurrence(s)')
    expect(state.searchQueries[0].matchCase).toBe(false)
    expect(state.changeTrackingMode).toBe('Off')
  })

  it('getTableInfo avoids table.values on merged-cell tables and runs without N+1 syncs', async () => {
    const { state } = createMockWordEnv({
      tables: [
        { rowCount: 2, isUniform: true, rows: [['A', 'B'], ['1', '2']] },
        { rowCount: 2, isUniform: false, rows: [['Merged'], ['C1', 'C2', 'C3']] },
      ],
    })
    const out = JSON.parse(await wordToolExecutors.getTableInfo())
    expect(out.tableCount).toBe(2)
    expect(out.tables[0]).toEqual({ index: 0, rowCount: 2, columnCount: 2, isUniform: true })
    expect(out.tables[1]).toEqual({
      index: 1,
      rowCount: 2,
      columnCount: 1,
      isUniform: false,
      rowCellCounts: [1, 3],
    })
    expect(state.syncCount).toBe(1)
  })

  it('insertBookmark uses native WordApi 1.4 bookmark and goToBookmark handles native + legacy fallback', async () => {
    const { state } = createMockWordEnv({
      selectionText: 'Target Clause',
      bookmarks: { My_Clause: 'Target Clause' },
      contentControls: [{ tag: 'bookmark_Old_Mark', title: 'Old_Mark', text: 'Legacy' }],
    })
    const ins = await wordToolExecutors.insertBookmark({ name: 'My Clause' })
    expect(ins).toContain('My_Clause')
    expect(state.bookmarksAdded).toEqual(['My_Clause'])

    expect(await wordToolExecutors.goToBookmark({ name: 'My Clause' })).toContain('Successfully navigated')
    expect(state.selectedLabels).toContain('bookmark(My_Clause)')

    expect(await wordToolExecutors.goToBookmark({ name: 'Old Mark' })).toContain('Successfully navigated')
    expect(state.selectedLabels).toContain('legacyCC(Old_Mark)')

    const missing = await wordToolExecutors.goToBookmark({ name: 'Missing' })
    expect(missing).toContain('My_Clause')
    expect(missing).toContain('Old_Mark')
  })

  it('formatText handles highlightColor="None" -> null and strikeThrough/subscript/superscript', async () => {
    const { state } = createMockWordEnv()
    await wordToolExecutors.formatText({
      bold: true,
      strikeThrough: true,
      subscript: false,
      superscript: true,
      highlightColor: 'None',
    })
    expect(state.fontMutations.bold).toBe(true)
    expect(state.fontMutations.strikeThrough).toBe(true)
    expect(state.fontMutations.superscript).toBe(true)
    expect(state.fontMutations.highlightColor).toBeNull()
  })

  it('clearFormatting uses Desktop 1.4 native API when supported and falls back cross-platform', async () => {
    const desktop = createMockWordEnv({ supportedSets: { WordApiDesktop: ['1.4'] } })
    await wordToolExecutors.clearFormatting()
    expect(desktop.state.clearedDesktopFormatting).toBe(true)

    const web = createMockWordEnv({ supportedSets: { WordApi: ['1.4'] } })
    await wordToolExecutors.clearFormatting()
    expect(web.state.clearedDesktopFormatting).toBe(false)
    expect(web.state.fontMutations.highlightColor).toBeNull()
  })

  it('getRangeInfo returns styleBuiltIn, extended font, and paragraph layout', async () => {
    createMockWordEnv({ selectionText: 'Heading' })
    const info = JSON.parse(await wordToolExecutors.getRangeInfo())
    expect(info.styleBuiltIn).toBe('Heading1')
    expect(info.font).toHaveProperty('highlightColor')
    expect(info.font).toHaveProperty('strikeThrough')
    expect(info.paragraph).toHaveProperty('alignment', 'Left')
  })

  it('setStyle & insertParagraph support both built-in and custom template styles', async () => {
    const { state } = createMockWordEnv()
    await wordToolExecutors.setStyle({ style: 'Heading2' })
    await wordToolExecutors.setStyle({ style: 'Corporate Callout' })
    await wordToolExecutors.insertParagraph({ text: 'Intro', style: 'CustomBody' })
    expect(state.styleMutations).toEqual([
      { kind: 'styleBuiltIn', value: 'Heading2' },
      { kind: 'style', value: 'Corporate Callout' },
      { kind: 'style', value: 'CustomBody' },
    ])
  })

  it('insertText, appendText, deleteText, setParagraphFormat, insertPageBreak, insertImage, insertContentControl, insertComment', async () => {
    const { state } = createMockWordEnv({ selectionText: 'Active' })
    expect(await wordToolExecutors.insertText({ text: 'Hello' })).toContain('Successfully inserted text')
    expect(await wordToolExecutors.appendText({ text: 'Tail' })).toContain('Successfully appended')
    expect(await wordToolExecutors.deleteText()).toContain('Successfully deleted')
    expect(state.deletedCount).toBe(1)
    expect(await wordToolExecutors.setParagraphFormat({ alignment: 'Justified', lineSpacing: 18 })).toContain(
      'Successfully applied paragraph formatting',
    )
    expect(await wordToolExecutors.insertPageBreak({ location: 'After' })).toContain('page break')
    expect(state.pageBreaksInserted.length).toBe(1)
    expect(await wordToolExecutors.insertImage({ imageUrl: 'data:image/png;base64,AAAA', width: 100 })).toContain(
      'Successfully inserted image',
    )
    expect(state.imagesInserted[0].width).toBe(100)
    expect(await wordToolExecutors.insertContentControl({ title: 'Clause', tag: 'c1' })).toContain('Clause')
    expect(await wordToolExecutors.insertComment({ comment: 'Please review' })).toContain('Test Author')

    // Verify snake_case tool names in empty-selection errors
    createMockWordEnv({ selectionText: '' })
    await expect(wordToolExecutors.deleteText()).rejects.toThrow(/find_and_select_text/)
    await expect(wordToolExecutors.insertBookmark({ name: 'X' })).rejects.toThrow(/find_and_select_text/)
    await expect(wordToolExecutors.insertContentControl({ title: 'X' })).rejects.toThrow(/find_and_select_text/)
  })

  it('insertTable normalizes ragged data & insertList supports nested levels and validates listType', async () => {
    const { state } = createMockWordEnv()
    await wordToolExecutors.insertTable({ rows: 2, columns: 2, data: [['A']] })
    expect(state.tableInserts[0].data).toEqual([
      ['A', ''],
      ['', ''],
    ])

    await wordToolExecutors.insertList({
      items: ['Top', 'Sub item'],
      listType: 'bullet',
      levels: [0, 1],
    })
    expect(state.listLevelSets.length).toBe(2)
    expect(state.listItemLevels).toEqual([{ text: 'Sub item', level: 1 }])

    await expect(wordToolExecutors.insertList({ items: ['A'], listType: 'roman' })).rejects.toThrow(
      /must be "bullet" or "number"/,
    )
  })

  it('selectText supports All, Paragraph, Start, End and rejects unknown scopes', async () => {
    const { state } = createMockWordEnv()
    await wordToolExecutors.selectText({ scope: 'All' })
    await wordToolExecutors.selectText({ scope: 'Paragraph' })
    await wordToolExecutors.selectText({ scope: 'Start' })
    await wordToolExecutors.selectText({ scope: 'End' })
    expect(state.selectedLabels).toContain('body')
    expect(state.selectedLabels).toContain('body.Start')
    expect(state.selectedLabels).toContain('body.End')
    await expect(wordToolExecutors.selectText({ scope: 'Invalid' })).rejects.toThrow(/unsupported scope/)
  })

  it('findText reports resolvable=true for >255-char matches, findAndSelectText & selectBetweenText select ranges', async () => {
    const longStr = 'Alpha '.repeat(50).trim()
    createMockWordEnv({
      bodyOoxml: wrapOoxml(`<w:p><w:r><w:t>BEGIN_MARK ${longStr} END_MARK</w:t></w:r></w:p>`),
    })
    const found = JSON.parse(await wordToolExecutors.findText({ searchText: longStr }))
    expect(found.matchCount).toBe(1)
    expect(found.resolvable).toBe(true)

    const sel1 = JSON.parse(await wordToolExecutors.findAndSelectText({ searchText: 'BEGIN_MARK' }))
    expect(sel1.success).toBe(true)

    const sel2 = JSON.parse(
      await wordToolExecutors.selectBetweenText({ startText: 'BEGIN_MARK', endText: 'END_MARK' }),
    )
    expect(sel2.success).toBe(true)
  })

  // --- Tier 3 New Tools ---

  it('getDocumentOutline maps headings, tables, lists, comments, footnotes, and tracked changes', async () => {
    createMockWordEnv({
      paragraphs: [
        { text: 'Project Plan', styleBuiltIn: 'Title' },
        { text: '1. Overview', styleBuiltIn: 'Heading1' },
        { text: 'Bullet item', styleBuiltIn: 'ListParagraph', isListItem: true },
      ],
      tables: [{ rowCount: 3, isUniform: true, rows: [['H1', 'H2'], ['a', 'b'], ['c', 'd']] }],
      comments: [{ id: 'c1', authorName: 'Bob', content: 'Fix', resolved: false, anchoredText: 'Overview' }],
      trackedChanges: [{ author: 'Bob', type: 'Added', text: 'extra' }],
      footnotes: ['See appendix'],
    })
    const outline = JSON.parse(await wordToolExecutors.getDocumentOutline())
    expect(outline.headings).toHaveLength(2)
    expect(outline.headings[0].style).toBe('Title')
    expect(outline.headings[1].level).toBe(1)
    expect(outline.listItemCount).toBe(1)
    expect(outline.tables).toHaveLength(1)
    expect(outline.commentCount).toBe(1)
    expect(outline.openCommentCount).toBe(1)
    expect(outline.footnoteCount).toBe(1)
    expect(outline.trackedChangeCount).toBe(1)
  })

  it('getComments & manageComment cover read/filter/reply/resolve/reopen/delete', async () => {
    const { state } = createMockWordEnv({
      comments: [
        {
          id: 'c1',
          authorName: 'Alice',
          content: 'Check numbers',
          resolved: false,
          anchoredText: '42%',
          replies: [{ authorName: 'Bob', content: 'Verified' }],
        },
        { id: 'c2', authorName: 'Carol', content: 'Done', resolved: true, anchoredText: 'Intro' },
      ],
    })
    const all = JSON.parse(await wordToolExecutors.getComments({ includeResolved: true }))
    expect(all.commentCount).toBe(2)
    expect(all.comments[0].anchoredText).toBe('42%')
    expect(all.comments[0].replies).toHaveLength(1)

    const openOnly = JSON.parse(await wordToolExecutors.getComments({ includeResolved: false }))
    expect(openOnly.commentCount).toBe(1)

    await wordToolExecutors.manageComment({ action: 'reply', commentId: 'c1', replyText: 'Updated!' })
    await wordToolExecutors.manageComment({ action: 'resolve', commentId: 'c1' })
    await wordToolExecutors.manageComment({ action: 'reopen', commentId: 'c1' })
    await wordToolExecutors.manageComment({ action: 'delete', commentId: 'c2' })
    expect(state.commentActions).toEqual([
      { id: 'c1', action: 'reply', replyText: 'Updated!' },
      { id: 'c1', action: 'resolve' },
      { id: 'c1', action: 'reopen' },
      { id: 'c2', action: 'delete' },
    ])
    await expect(wordToolExecutors.manageComment({ action: 'delete', commentId: 'missing' })).rejects.toThrow(
      /Existing comment IDs/,
    )
  })

  it('getTrackedChanges & manageTrackedChanges enforce WordApi 1.6 guard and accept/reject revisions', async () => {
    const { state } = createMockWordEnv({
      trackedChanges: [
        { author: 'Alice', type: 'Added', text: 'new phrase' },
        { author: 'Bob', type: 'Deleted', text: 'old phrase' },
      ],
    })
    const listed = JSON.parse(await wordToolExecutors.getTrackedChanges())
    expect(listed.trackedChangeCount).toBe(2)
    expect(listed.changes[0].type).toBe('Added')

    await wordToolExecutors.manageTrackedChanges({ action: 'accept', index: 0 })
    await wordToolExecutors.manageTrackedChanges({ action: 'reject', index: 1 })
    await wordToolExecutors.manageTrackedChanges({ action: 'accept_all' })
    expect(state.trackedChangeActions).toEqual([
      { index: 0, action: 'accept' },
      { index: 1, action: 'reject' },
      { index: 1, action: 'accept' },
      { index: 0, action: 'accept' },
    ])

    // WordApi 1.6 unsupported guard
    createMockWordEnv({ supportedSets: { WordApi: ['1.4'] } })
    await expect(wordToolExecutors.getTrackedChanges()).rejects.toThrow(/WordApi 1\.6/)
    await expect(wordToolExecutors.manageTrackedChanges({ action: 'accept_all' })).rejects.toThrow(/WordApi 1\.6/)
  })

  it('getTableContent & editTable read/update/add/delete rows safely', async () => {
    const { state } = createMockWordEnv({
      tables: [{ rowCount: 2, isUniform: true, rows: [['Name', 'Score'], ['Alice', '95']] }],
    })
    const table = JSON.parse(await wordToolExecutors.getTableContent({ tableIndex: 0 }))
    expect(table.rows).toEqual([
      ['Name', 'Score'],
      ['Alice', '95'],
    ])

    await wordToolExecutors.editTable({ tableIndex: 0, action: 'set_cell', row: 1, column: 1, text: '99' })
    await wordToolExecutors.editTable({ tableIndex: 0, action: 'add_row', values: ['Bob', '88'] })
    await wordToolExecutors.editTable({ tableIndex: 0, action: 'delete_row', row: 0 })
    expect(state.tableCellEdits).toEqual([{ tableIndex: 0, row: 1, col: 1, value: '99' }])
    expect(state.tableRowAdds).toEqual([{ tableIndex: 0, location: 'End', values: [['Bob', '88']] }])
    expect(state.tableRowDeletes).toEqual([{ tableIndex: 0, row: 0, count: 1 }])

    await expect(wordToolExecutors.getTableContent({ tableIndex: 5 })).rejects.toThrow(/out of range/)
  })

  it('getHeadersFootersFootnotes, setHeaderFooter, insertFootnote, insertHyperlink', async () => {
    const { state } = createMockWordEnv({
      selectionText: 'Click here',
      sections: [{ header: 'Confidential', footer: 'Footer text' }],
      footnotes: ['First footnote'],
    })
    const extras = JSON.parse(await wordToolExecutors.getHeadersFootersFootnotes())
    expect(extras.sections[0]).toEqual({ index: 0, header: 'Confidential', footer: 'Footer text' })
    expect(extras.footnotes).toEqual([{ index: 0, text: 'First footnote' }])

    await wordToolExecutors.setHeaderFooter({ target: 'header', text: 'Updated Header', sectionIndex: 0 })
    expect(state.headerFooterUpdates).toContainEqual({ sectionIndex: 0, target: 'header', text: 'Updated Header' })

    await wordToolExecutors.insertFootnote({ text: 'Citation detail' })
    expect(state.footnotesInserted).toEqual(['Citation detail'])

    await wordToolExecutors.insertHyperlink({ url: 'https://example.com' })
    await wordToolExecutors.insertHyperlink({ url: 'mailto:a@b.com', text: 'Email us' })
    expect(state.hyperlinksSet).toEqual([
      { text: 'Click here', url: 'https://example.com' },
      { text: 'Email us', url: 'mailto:a@b.com' },
    ])

    await expect(wordToolExecutors.insertHyperlink({ url: 'javascript:alert(1)' })).rejects.toThrow(/http:\/\/, https:\/\//)

    // Footnote guard when WordApi 1.5 unavailable
    createMockWordEnv({ supportedSets: { WordApi: ['1.4'] } })
    await expect(wordToolExecutors.insertFootnote({ text: 'Note' })).rejects.toThrow(/WordApi 1\.5/)
  })
})

describe('reconcileEnabledWordTools (knownWordTools migration)', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('enables all tools on fresh install and records knownWordTools', () => {
    const all = Object.keys(wordToolExecutors)
    const enabled = reconcileEnabledWordTools(all)
    expect(enabled).toEqual(all)
    expect(JSON.parse(localStorage.getItem('knownWordTools')!)).toEqual(all)
  })

  it('auto-enables newly added Tier 3 tools for legacy profiles while preserving prior opt-outs', () => {
    const all = Object.keys(wordToolExecutors)
    // Legacy user had 26 of the 28 tools enabled (opted out of insertImage and deleteText)
    const legacyEnabled = LEGACY_28_WORD_TOOLS.filter(t => t !== 'insertImage' && t !== 'deleteText')
    localStorage.setItem('enabledWordTools', JSON.stringify(legacyEnabled))
    // No knownWordTools key yet (upgrading from 28-tool version)

    const reconciled = reconcileEnabledWordTools(all)
    expect(reconciled).not.toContain('insertImage')
    expect(reconciled).not.toContain('deleteText')
    expect(reconciled).toContain('getDocumentOutline')
    expect(reconciled).toContain('manageComment')
    expect(reconciled).toContain('editTable')
    expect(reconciled.length).toBe(all.length - 2)

    // Subsequent loads keep any newly disabled Tier 3 tool OFF
    const withoutOutline = reconciled.filter(t => t !== 'getDocumentOutline')
    localStorage.setItem('enabledWordTools', JSON.stringify(withoutOutline))
    const nextLoad = reconcileEnabledWordTools(all)
    expect(nextLoad).not.toContain('getDocumentOutline')
  })
})

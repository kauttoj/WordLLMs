/**
 * Active-conversation pointer, scoped to the open Word document itself via
 * `Office.context.document.settings` (persisted inside the .docx). Unlike
 * localStorage, this is never shared between separate Word document windows,
 * so each document keeps its own conversation regardless of how many other
 * documents are open. Falls back to localStorage outside Word (dev/browser
 * testing — see main.ts's non-Office branch).
 */

const LEGACY_LOCAL_STORAGE_KEY = 'threadId'

function hasOfficeSettings(): boolean {
  return typeof window.Office !== 'undefined' && !!window.Office.context?.document?.settings
}

export function getDocumentThreadId(): string | null {
  if (hasOfficeSettings()) {
    const fromDocument = window.Office.context.document.settings.get(LEGACY_LOCAL_STORAGE_KEY)
    if (fromDocument) return fromDocument

    // One-time migration for conversations already in flight before this document-scoped
    // pointer existed: adopt the legacy localStorage value and persist it into the document.
    const legacy = window.localStorage.getItem(LEGACY_LOCAL_STORAGE_KEY)
    if (legacy) {
      void setDocumentThreadId(legacy)
      return legacy
    }
    return null
  }
  return window.localStorage.getItem(LEGACY_LOCAL_STORAGE_KEY)
}

export function setDocumentThreadId(id: string): Promise<void> {
  if (hasOfficeSettings()) {
    const settings = window.Office.context.document.settings
    settings.set(LEGACY_LOCAL_STORAGE_KEY, id)
    return new Promise((resolve, reject) => {
      settings.saveAsync((result: Office.AsyncResult<void>) => {
        if (result.status === window.Office.AsyncResultStatus.Failed) {
          reject(new Error(result.error.message))
        } else {
          resolve()
        }
      })
    })
  }
  window.localStorage.setItem(LEGACY_LOCAL_STORAGE_KEY, id)
  return Promise.resolve()
}

export function clearDocumentThreadId(): Promise<void> {
  if (hasOfficeSettings()) {
    const settings = window.Office.context.document.settings
    settings.remove(LEGACY_LOCAL_STORAGE_KEY)
    return new Promise((resolve, reject) => {
      settings.saveAsync((result: Office.AsyncResult<void>) => {
        if (result.status === window.Office.AsyncResultStatus.Failed) {
          reject(new Error(result.error.message))
        } else {
          resolve()
        }
      })
    })
  }
  window.localStorage.removeItem(LEGACY_LOCAL_STORAGE_KEY)
  return Promise.resolve()
}

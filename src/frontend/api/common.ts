import { Ref } from 'vue'

import { WordFormatter } from '@/utils/wordFormatter'
import { detachFromInheritedList, getBlockAnchor, insertTextSafe } from '@/utils/wordTools'

export async function insertResult(result: string, insertType: Ref<string>): Promise<void> {
  if (!result || insertType.value === 'NoAction') return

  await Word.run(async context => {
    const range = context.document.getSelection()
    let endRange: Word.Range

    if (insertType.value === 'replace') {
      endRange = await insertTextSafe(context, range, result, Word.InsertLocation.replace)
    } else if (insertType.value === 'append') {
      endRange = await insertTextSafe(context, range, result, Word.InsertLocation.end)
    } else if (insertType.value === 'newLine') {
      const anchor = await getBlockAnchor(context, range, 'After')
      const carrier = anchor.insertParagraph('', 'After')
      await detachFromInheritedList(context, [carrier])
      endRange = await insertTextSafe(context, carrier.getRange('End'), result, Word.InsertLocation.end)
    } else {
      return
    }

    endRange.select()
    await context.sync()
  })
}

export async function insertFormattedResult(result: string, insertType: Ref<string>): Promise<void> {
  try {
    await WordFormatter.insertFormattedResult(result, insertType)
  } catch (error) {
    console.warn('Formatted insertion failed, falling back to plain text:', error)
    await insertResult(result, insertType)
  }
}

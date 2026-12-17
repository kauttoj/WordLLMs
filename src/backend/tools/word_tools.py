"""Client-side Word tool schemas for LLM agent.

These tools interact with the Word document via Office.js and CANNOT run in Python.
The backend defines their schemas so the LLM knows about them, but execution is
delegated to the frontend via the RPC pattern (client_tool_call SSE event).

The @tool-decorated functions here are NEVER executed server-side — they exist
only to generate JSON schemas for LangChain's tool binding.
"""

from __future__ import annotations

from typing import Optional

from langchain_core.tools import tool


def _client_only() -> str:
    raise RuntimeError("Client-side tool — cannot execute on server. Must be executed via frontend Office.js.")


# --- Document Reading Tools ---

@tool
def get_selected_text() -> str:
    """Get the currently selected text. Text deleted under track-changes is excluded.
    Returns an explicit "(nothing is selected...)" message when the cursor is collapsed rather than an empty string.
    """
    _client_only()


@tool
def get_document_content() -> str:
    """Get the full content of the Word document body as plain text, one line per paragraph and per table cell.

    Formatting is NOT included: bullets, numbering, list nesting, styles, fonts, colours,
    page breaks and images are all invisible here. Two paragraphs read identically whether
    or not they are list items. Use get_document_outline to inspect headings and structure.
    """
    _client_only()


@tool
def get_document_properties() -> str:
    """Get document statistics and metadata: paragraph count, word count, character count,
    page count (on Word desktop), and document metadata (title, author, subject, keywords) when set.
    Counts include empty paragraphs.
    """
    _client_only()


@tool
def get_document_outline() -> str:
    """Get the structural outline of the document: all headings (with paragraph index, level, style, and text),
    paragraph/list/section counts, table summaries, and counts of comments, footnotes, and tracked changes.
    Use this first on long documents to navigate structure cheaply before reading full text.
    """
    _client_only()


@tool
def get_range_info() -> str:
    """Get information about the current selection: whether anything is selected (hasSelection),
    the selected text, paragraph style (both display name and styleBuiltIn), character formatting
    (font, size, bold, italic, underline, strikeThrough, subscript, superscript, color, highlightColor),
    and paragraph layout (isListItem, alignment, lineSpacing, spacing, indents).
    When nothing is selected the formatting describes the cursor position.
    """
    _client_only()


@tool
def get_table_info() -> str:
    """Get information about tables in the document: how many there are, each one's row and column counts,
    and whether each table has a uniform grid (handles merged cells safely).
    Use get_table_content to read a specific table's cells.
    """
    _client_only()


@tool
def get_table_content(tableIndex: int) -> str:
    """Read all cell contents of a specific table as a 2D array of strings (rows x cells).
    Safely handles both uniform and merged-cell tables.

    Args:
        tableIndex: 0-based index of the table (from get_table_info or get_document_outline).
    """
    _client_only()


@tool
def get_comments(includeResolved: bool = True) -> str:
    """Read review comments in the document body, including comment IDs, author, creation date,
    resolved state, anchored document text, comment body, and reply threads.
    Use the returned comment IDs with manage_comment to reply, resolve, reopen, or delete.

    Args:
        includeResolved: Include resolved comments (default: true). Set false for open comments only.
    """
    _client_only()


@tool
def get_tracked_changes() -> str:
    """List pending tracked changes (revisions) in the document body, with each change's index,
    author, date, type (Added, Deleted, Formatted), and text. Requires WordApi 1.6.
    Use the returned index with manage_tracked_changes to accept or reject individual revisions.
    """
    _client_only()


@tool
def get_headers_footers_footnotes() -> str:
    """Read the primary header and footer text of every section in the document,
    plus all footnotes in the document body (when supported by Word).
    """
    _client_only()


@tool
def find_text(searchText: str, matchCase: bool = False) -> str:
    """Find text in the document and report every match with surrounding context. Does not modify the document.

    Returns matchCount, and for each match its character offset plus ~30 characters of context
    on either side. Also returns "resolvable": when false, the text exists but Word cannot
    address it directly, so search_and_replace may not be able to change it.

    Args:
        searchText: The text to search for. Must be plain text on a single line -- tabs and
            non-breaking spaces are rejected because Word's search cannot match them.
        matchCase: Whether to match case (default: false).
    """
    _client_only()


# --- Selection / Navigation Tools ---

@tool
def find_and_select_text(searchText: str, matchCase: bool = False) -> str:
    """Find text in the document and select the first occurrence. Use this for SHORT selections (few sentences). After selection, the user will see the text highlighted in Word.
    The selection covers exactly the matched text, so a following insert_paragraph or insert_list is still placed after the whole paragraph containing it, not inside it.

    Args:
        searchText: The text to search for and select.
        matchCase: Whether to match case (default: false).

    Returns:
        JSON string with success status, message, and match count.
    """
    _client_only()


@tool
def select_between_text(startText: str, endText: str, matchCase: bool = False) -> str:
    """Select a range between two text markers. Use this for LARGE selections (over a page/20+ sentences).
    Both markers must occur exactly once in the document, and endText must come after startText.

    Args:
        startText: The text marking the start of the selection (unique piece of text), included itself in selection.
        endText: The text marking the end of the selection (unique piece of text), included itself in selection.
        matchCase: Whether to match case (default: false).

    Returns:
        JSON string with success status and message.
    """
    _client_only()


@tool
def select_text(scope: str) -> str:
    """Select a standard document region or move the cursor to the start/end of the document.

    Args:
        scope: One of "All" (select entire document body), "Paragraph" (select the cursor's current paragraph),
            "Start" (move cursor to the start of the document), or "End" (move cursor to the end of the document).
    """
    _client_only()


@tool
def go_to_bookmark(name: str) -> str:
    """Select the text marked by a Word bookmark (created either by the user or via insert_bookmark),
    so it can be read, formatted or replaced. If the bookmark does not exist the reply lists the bookmarks that do.

    Args:
        name: The name of the bookmark to navigate to.
    """
    _client_only()


# --- Text Insertion / Modification Tools ---

@tool
def insert_text(text: str, location: str = "End", keepStyle: bool = False) -> str:
    """Insert plain text at the current cursor position. Do not use markdown.
    Use \\n for paragraph breaks. The cursor moves to the end of the inserted text, so
    consecutive calls stack top to bottom.

    This writes into the paragraph the cursor is in, it does not start a new one. If the
    cursor sits at the end of an existing paragraph or list item, the first line continues
    that paragraph and keeps its formatting -- inserting after a bullet "Epsilon" produces
    "EpsilonTEXT". Use insert_paragraph when the text must be its own block, and insert_list
    for list items. Any further \\n-separated lines do become new plain paragraphs.

    Args:
        text: The text to insert. Use \\n for paragraph breaks.
        location: Where to insert relative to the cursor: "Start", "End", "Before", "After", or "Replace".
        keepStyle: Keep the source paragraph style for inserted paragraphs. Default false, which resets subsequent paragraphs to Normal to prevent heading style bleed.
    """
    _client_only()


@tool
def replace_selected_text(newText: str, keepStyle: bool = False) -> str:
    """Replace the entire selection with new content. Requires a selection -- fails if nothing is selected.
    For small targeted edits, use search_and_replace instead. Do not use markdown. Use \\n for paragraph breaks.
    The replacement is recorded as a tracked change.

    Args:
        newText: The replacement text. Use \\n for paragraph breaks.
        keepStyle: Keep the source paragraph style for inserted paragraphs. Default false, which resets subsequent paragraphs to Normal to prevent heading style bleed.
    """
    _client_only()


@tool
def append_text(text: str, keepStyle: bool = False) -> str:
    """Append plain text to the very end of the document, ignoring the cursor position.
    Do not use markdown. Use \\n for paragraph breaks. The cursor is left at the end of the
    appended text. The text always starts its own paragraph rather than continuing the
    document's last one, and is detached from any list it lands next to.

    Args:
        text: The text to append. Use \\n for paragraph breaks.
        keepStyle: Keep the source paragraph style for inserted paragraphs. Default false, which resets subsequent paragraphs to Normal to prevent heading style bleed.
    """
    _client_only()


@tool
def insert_paragraph(text: str, location: str = "After", style: Optional[str] = None) -> str:
    """Insert one or more whole paragraphs. Use the style parameter for headings, quotes, or custom template styles.
    Do not use markdown. The cursor advances to the last inserted paragraph, so consecutive
    calls produce correct top-to-bottom order.

    "After"/"Before" mean after/before the whole paragraph the cursor is in, never in the
    middle of it -- a partial selection is never split. New paragraphs are plain: if they land
    next to a list they are detached from it rather than joining it.

    Args:
        text: The paragraph text. Use \\n to insert several paragraphs at once.
        location: "After" (default, after the cursor's paragraph), "Before", "Start" (start of doc), or "End" (end of doc).
        style: Optional built-in style (Normal, Heading1..Heading9, Quote, IntenseQuote, Title, Subtitle, NoSpacing, Caption) or any custom style name present in the document.
    """
    _client_only()


@tool
def delete_text() -> str:
    """Delete the currently selected text, including its paragraph breaks. Requires a selection -- select text first with find_and_select_text or select_between_text.
    Note that select_between_text includes both markers, so they are deleted too.
    """
    _client_only()


@tool
def search_and_replace(searchText: str, replaceText: str, matchCase: bool = False, keepStyle: bool = False) -> str:
    """Search the whole document and replace every occurrence. This is the preferred tool for targeted edits -- use it for proofreading fixes, correcting typos, grammar, or any task that changes specific words or phrases.
    Replacements are recorded as tracked changes. Handles queries over 255 characters automatically.
    The reply states how many occurrences were replaced, and how many were found but could not be addressed.

    Args:
        searchText: The exact text to find (must match document content precisely, on a single line).
        replaceText: The corrected or replacement text.
        matchCase: Whether to match case (default: false).
        keepStyle: Keep the source paragraph style for inserted paragraphs. Default false, which resets subsequent paragraphs to Normal to prevent heading style bleed.
    """
    _client_only()


@tool
def search_and_replace_in_selection(searchText: str, replaceText: str, matchCase: bool = False, keepStyle: bool = False) -> str:
    """Search for text within the current selection and replace it. Same as search_and_replace but scoped to the active selection only. Requires a selection.

    Args:
        searchText: The exact text to find within the selection.
        replaceText: The corrected or replacement text.
        matchCase: Whether to match case (default: false).
        keepStyle: Keep the source paragraph style for inserted paragraphs. Default false, which resets subsequent paragraphs to Normal to prevent heading style bleed.
    """
    _client_only()


# --- Formatting Tools ---

@tool
def format_text(
    bold: Optional[bool] = None,
    italic: Optional[bool] = None,
    underline: Optional[str] = None,
    strikeThrough: Optional[bool] = None,
    subscript: Optional[bool] = None,
    superscript: Optional[bool] = None,
    fontSize: Optional[float] = None,
    fontName: Optional[str] = None,
    fontColor: Optional[str] = None,
    highlightColor: Optional[str] = None,
) -> str:
    """Apply character formatting to the currently selected text. Only the arguments you pass are changed; the rest are left alone. Requires a selection -- with nothing selected this silently affects nothing visible.

    Args:
        bold: Make text bold.
        italic: Make text italic.
        underline: Underline style: None, Single, Double, Dotted, Thick, or Wave.
        strikeThrough: Apply or remove strikethrough.
        subscript: Apply or remove subscript.
        superscript: Apply or remove superscript.
        fontSize: Font size in points.
        fontName: Font family name (e.g., "Arial", "Times New Roman", "Calibri", "Consolas").
        fontColor: Font color as hex (e.g., "#FF0000" for red).
        highlightColor: Highlight color: Yellow, Lime, Turquoise, Pink, Blue, Red, DarkBlue, Teal, Green, Purple, DarkRed, Olive, Gray, LightGray, Black, or "None" to remove highlight.
    """
    _client_only()


@tool
def clear_formatting() -> str:
    """Reset the selected text to plain Normal formatting, removing direct character formatting
    (bold, italic, underline, strikethrough, subscript, superscript, highlight) and on Word desktop
    also clearing direct paragraph formatting. Requires a selection.
    """
    _client_only()


@tool
def set_paragraph_format(
    alignment: Optional[str] = None,
    lineSpacing: Optional[float] = None,
    spaceBefore: Optional[float] = None,
    spaceAfter: Optional[float] = None,
    firstLineIndent: Optional[float] = None,
    leftIndent: Optional[float] = None,
    rightIndent: Optional[float] = None,
) -> str:
    """Apply paragraph formatting (alignment, spacing, indentation) to every paragraph the selection touches.
    Only the arguments you pass are changed. Applies to whole paragraphs even if only part of one is selected.

    Args:
        alignment: Paragraph alignment: Left, Centered, Right, or Justified.
        lineSpacing: Line spacing in points (e.g., 12 for single, 24 for double with 12pt font).
        spaceBefore: Space before paragraph in points.
        spaceAfter: Space after paragraph in points.
        firstLineIndent: First line indent in points (negative for hanging indent).
        leftIndent: Left indent in points.
        rightIndent: Right indent in points.
    """
    _client_only()


@tool
def set_style(style: str) -> str:
    """Apply a built-in or custom Word style to the currently selected text or paragraphs.

    Args:
        style: A built-in style name (Normal, Heading1..Heading9, Title, Subtitle, Quote, IntenseQuote, ListParagraph, NoSpacing, Caption) or any custom style name present in the document.
    """
    _client_only()


# --- Structure / Layout Tools ---

@tool
def insert_table(rows: int, columns: int, data: Optional[list[list[str]]] = None) -> str:
    """Insert a table after the paragraph the cursor is in, styled as a light grid.
    The cursor is moved past the table afterwards, so the next insertion lands below it
    rather than inside the last cell.

    Args:
        rows: Number of rows, including the header row if data supplies one.
        columns: Number of columns.
        data: Optional 2D array of cell values, outer list = rows. Omit for an empty table.
    """
    _client_only()


@tool
def edit_table(
    tableIndex: int,
    action: str,
    row: Optional[int] = None,
    column: Optional[int] = None,
    text: Optional[str] = None,
    values: Optional[list[str]] = None,
    location: str = "End",
) -> str:
    """Edit an existing table directly by index: update a cell, add a row, or delete a row.
    Prefer this over search_and_replace when modifying structured table data.

    Args:
        tableIndex: 0-based index of the table (from get_table_info or get_document_outline).
        action: One of "set_cell", "add_row", or "delete_row".
        row: 0-based row index (required for "set_cell" and "delete_row").
        column: 0-based column index (required for "set_cell").
        text: New cell text (used by "set_cell").
        values: Optional list of cell values for the new row (used by "add_row").
        location: Where to add the row: "End" (default) or "Start" (used by "add_row").
    """
    _client_only()


@tool
def insert_list(items: list[str], listType: str, levels: Optional[list[int]] = None) -> str:
    """Insert a bulleted or numbered list after the paragraph the cursor is in.
    The list is always a new top-level list: numbering restarts at 1 and it is never nested
    inside a list above it. Optionally pass `levels` for nested sub-items. The cursor is moved
    past the last item afterwards. One call per list.

    Args:
        items: Array of list item texts, one per item. Do not include bullets or numbers in the text.
        listType: Type of list: "bullet" or "number".
        levels: Optional array of 0-based nesting levels (0 = top level, 1 = sub-item, etc.), same length as items.
    """
    _client_only()


@tool
def insert_page_break(location: str = "After") -> str:
    """Insert a page break so that following content starts on a new page.

    With "After" (the default) the break is placed after the paragraph the cursor is in and
    the cursor moves onto the new page, so the next insertion lands there. This costs one
    empty paragraph at the top of the new page, exactly as pressing Ctrl+Enter does.
    With "Before"/"Start" the break is placed before the cursor's paragraph and the cursor
    does not move.

    Args:
        location: Where to insert: "After" (default) or "Before". "Start" behaves as "Before" and "End" as "After".
    """
    _client_only()


@tool
def insert_image(imageUrl: str, width: Optional[float] = None, height: Optional[float] = None, location: str = "After") -> str:
    """Insert an image. Accepts a direct image URL (http/https) or a base64-encoded image string.

    A URL is fetched by the add-in first and, if that is blocked, retried by the backend, so
    hosts that reject cross-origin requests and hosts that reject server-side requests both
    work. Formats Word cannot display (WEBP, AVIF) are converted to PNG automatically. The URL
    must point straight at an image file, not at a web page containing one.

    Args:
        imageUrl: Direct image URL (http/https) or base64-encoded image string.
        width: Optional width in points. Height scales with it when height is omitted.
        height: Optional height in points.
        location: "Before"/"After" (default) put the image in its own paragraph next to the cursor's paragraph. "Start"/"End"/"Replace" place it inline within the selection.
    """
    _client_only()


@tool
def insert_bookmark(name: str) -> str:
    """Mark the currently selected text with a native Word bookmark so it can be found again with go_to_bookmark.
    Requires a selection -- a bookmark wraps existing text. The cursor is moved to the end of the range afterwards.

    Args:
        name: The name of the bookmark. Letters, digits, and underscores only (max 40 chars; spaces are converted to underscores).
    """
    _client_only()


@tool
def insert_content_control(title: str, tag: Optional[str] = None, appearance: str = "BoundingBox") -> str:
    """Wrap the current selection in a content control -- a named container marking a region of the document.
    Requires a selection. The cursor is moved past the control afterwards, so later insertions do not get pulled inside it.
    The selection must not already be inside another content control: Word cannot nest them and
    the call fails rather than leaving an empty control behind.

    Args:
        title: The title of the content control.
        tag: Optional tag for programmatic identification.
        appearance: Visual appearance of the control: "BoundingBox", "Tags", or "Hidden".
    """
    _client_only()


@tool
def insert_comment(comment: str) -> str:
    """Attach a review comment to the currently selected text. Requires a non-empty selection.
    The comment appears in Word's review pane anchored to that text; the document text itself is unchanged.

    Args:
        comment: The comment text to add to the selected text.
    """
    _client_only()


@tool
def manage_comment(action: str, commentId: str, replyText: Optional[str] = None) -> str:
    """Reply to, resolve, reopen, or delete an existing review comment by its ID (obtain IDs from get_comments).

    Args:
        action: One of "reply", "resolve", "reopen", or "delete".
        commentId: The comment ID returned by get_comments.
        replyText: Reply text (required when action is "reply").
    """
    _client_only()


@tool
def manage_tracked_changes(action: str, index: Optional[int] = None) -> str:
    """Accept or reject tracked changes (revisions) in the document body. Requires WordApi 1.6.
    Use get_tracked_changes first to inspect revisions and obtain indices.

    Args:
        action: One of "accept", "reject", "accept_all", or "reject_all".
        index: 0-based revision index from get_tracked_changes (required for "accept" and "reject").
    """
    _client_only()


@tool
def insert_footnote(text: str) -> str:
    """Insert a footnote anchored at the current cursor position or selection. Requires WordApi 1.5.

    Args:
        text: The plain text content of the footnote.
    """
    _client_only()


@tool
def insert_hyperlink(url: str, text: Optional[str] = None) -> str:
    """Turn the currently selected text into a hyperlink, or insert new linked text at the cursor.

    Args:
        url: The destination URL (must start with http://, https://, or mailto:).
        text: Optional display text to insert as the hyperlink. If omitted, links the currently selected text.
    """
    _client_only()


@tool
def set_header_footer(target: str, text: str, sectionIndex: int = 0) -> str:
    """Set or replace the primary header or footer text for a document section.

    Args:
        target: Either "header" or "footer".
        text: The plain text to place in the header or footer (empty string clears it).
        sectionIndex: 0-based section index (default: 0, the first section).
    """
    _client_only()


# --- Registry ---

READ_TOOLS = [
    get_selected_text, get_document_content, get_document_properties,
    get_document_outline, get_range_info, get_table_info, get_table_content,
    get_comments, get_tracked_changes, get_headers_footers_footnotes, find_text,
]
SELECT_TOOLS = [
    find_and_select_text, select_between_text, select_text, go_to_bookmark,
]
WRITE_TOOLS = [
    insert_text, replace_selected_text, append_text, insert_paragraph,
    delete_text, search_and_replace, search_and_replace_in_selection,
    format_text, clear_formatting, set_paragraph_format, set_style,
    insert_table, edit_table, insert_list, insert_page_break, insert_image,
    insert_bookmark, insert_content_control, insert_comment,
    manage_comment, manage_tracked_changes, insert_footnote,
    insert_hyperlink, set_header_footer,
]

CLIENT_TOOLS = READ_TOOLS + SELECT_TOOLS + WRITE_TOOLS
CLIENT_TOOL_CATEGORY = {
    t.name: cat
    for cat, ts in (("read", READ_TOOLS), ("select", SELECT_TOOLS), ("write", WRITE_TOOLS))
    for t in ts
}

# Hard-coding 39 is deliberate: a tool added later must be a conscious edit
# here, not a silent slip. Update the number in the same commit that adds a tool.
assert len(CLIENT_TOOL_CATEGORY) == len(CLIENT_TOOLS) == 39

# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import re
from collections import defaultdict, deque
from html import escape
from html.parser import HTMLParser
from uuid import uuid4

from bs4 import BeautifulSoup, NavigableString, Tag

from plane.utils.content_validator import MAX_SIZE, validate_html_content


class WikiPatchError(ValueError):
    def __init__(self, message, *, index=None, reason=None):
        super().__init__(f"Edit {index}: {message}" if index is not None else message)
        self.index = index
        self.reason = reason

    def as_response(self):
        payload = {"error": str(self)}
        if self.reason is not None:
            payload["wiki_patch_error"] = {"index": self.index, "reason": self.reason}
        return payload


class _BlockSpans(HTMLParser):
    """Find top-level element boundaries without reserializing existing HTML."""

    VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, html):
        super().__init__()
        self.html = html
        self.lines = [0, *(i + 1 for i, char in enumerate(html) if char == "\n")]
        self.stack = []
        self.spans = []
        self.rows = []
        self.feed(html)
        self.close()
        if self.stack:
            raise WikiPatchError("Unclosed HTML block")

    def _offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            self.handle_startendtag(tag, attrs)
        else:
            self.stack.append((tag, self._offset()))

    def handle_startendtag(self, tag, attrs):
        if not self.stack:
            start = self._offset()
            self.spans.append((start, start + len(self.get_starttag_text())))

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            raise WikiPatchError("Unbalanced HTML block")
        _, start = self.stack.pop()
        if not self.stack or tag == "tr":
            span = (start, self.html.index(">", self._offset()) + 1)
            if not self.stack:
                self.spans.append(span)
            elif self.stack[0][0] == "table" and len(self.stack) <= 2:
                self.rows.append(span)

    def handle_data(self, data):
        if not self.stack and data.strip():
            raise WikiPatchError("Expected top-level HTML blocks")

    def handle_entityref(self, name):
        self.handle_data(name)

    handle_charref = handle_entityref


HEADINGS = {f"h{level}": level for level in range(1, 7)}
BLOCK_TYPES = {"p": "paragraph", "ol": "orderedList", "ul": "bulletList", "li": "listItem"}
MARKS = {"strong": "bold", "b": "bold", "em": "italic", "i": "italic", "u": "underline", "s": "strike", "code": "code"}


def _inline(node, marks=()):
    if type(node) is NavigableString:
        if str(node):
            yield {"type": "text", "text": str(node), **({"marks": list(marks)} if marks else {})}
    elif isinstance(node, Tag) and node.name == "br" and not node.attrs:
        yield {"type": "hardBreak", **({"marks": list(marks)} if marks else {})}
    elif isinstance(node, Tag) and node.name in MARKS and not node.attrs:
        mark = {"type": MARKS[node.name]}
        for child in node.children:
            yield from _inline(child, marks if mark in marks else (*marks, mark))
    else:
        raise WikiPatchError("Unsupported inline HTML in replacement")


def _editor_block(tag, *, block_id=None, top_level=True):
    block_id = block_id or tag.get("data-id")
    attrs = {"id": block_id} if block_id else {}
    allowed = {"data-id", "class"}
    if tag.name in HEADINGS:
        kind = "heading"
        attrs["level"] = HEADINGS[tag.name]
    else:
        kind = BLOCK_TYPES.get(tag.name)
    if tag.name == "table":
        kind = "table"
        rows = [
            row
            for child in _children(tag)
            for row in (_children(child) if child.name in ("thead", "tbody", "tfoot") else [child])
        ]
        if not rows or any(row.name != "tr" for row in rows):
            raise WikiPatchError("Tables must contain rows")
        content = [_editor_block(row, top_level=False) for row in rows]
    elif tag.name == "tr" and not top_level:
        kind = "tableRow"
        cells = _children(tag)
        if not cells or any(cell.name not in ("td", "th") for cell in cells):
            raise WikiPatchError("Rows must contain table cells")
        content = [_editor_block(cell, top_level=False) for cell in cells]
    elif tag.name in ("td", "th") and not top_level:
        kind = "tableCell" if tag.name == "td" else "tableHeader"
        allowed.update(("colspan", "rowspan", "colwidth"))
        try:
            attrs.update({name: int(tag.get(name, "1")) for name in ("colspan", "rowspan")})
            if tag.has_attr("colwidth"):
                attrs["colwidth"] = [int(width) for width in tag["colwidth"].split(",")]
            if min(attrs["colspan"], attrs["rowspan"]) < 1:
                raise ValueError
        except ValueError:
            raise WikiPatchError("Invalid table cell dimensions") from None
        items = _children(tag, allow_inline=True)
        if items and all(isinstance(item, Tag) and item.name in BLOCK_TYPES and item.name != "li" for item in items):
            content = [_editor_block(item, top_level=False) for item in items]
        else:
            content = [{"type": "paragraph", "content": [item for child in tag.children for item in _inline(child)]}]
    elif kind in ("heading", "paragraph"):
        content = [item for child in tag.children for item in _inline(child)]
    elif kind in ("orderedList", "bulletList"):
        allowed.update(("start", "type") if kind == "orderedList" else ())
        if kind == "orderedList":
            try:
                attrs["start"] = int(tag.get("start", "1"))
            except ValueError:
                raise WikiPatchError("Invalid ordered list start") from None
            if tag.get("type") not in (None, "1"):
                raise WikiPatchError("Only decimal ordered lists are supported")
        items = _children(tag)
        if not items or any(item.name != "li" for item in items):
            raise WikiPatchError("Lists must contain list items")
        content = [_editor_block(item, top_level=False) for item in items]
    elif kind == "listItem" and not top_level:
        items = _children(tag, allow_inline=True)
        if items and all(isinstance(item, Tag) and item.name in ("p", "ol", "ul") for item in items):
            if items[0].name != "p":
                raise WikiPatchError("A list item must start with a paragraph")
            content = [_editor_block(item, top_level=False) for item in items]
        else:
            content = [{"type": "paragraph", "content": [item for child in tag.children for item in _inline(child)]}]
    else:
        raise WikiPatchError("Use paragraphs, headings, lists or tables in replacement HTML")
    if tag.attrs.keys() - allowed:
        raise WikiPatchError("Unsupported attributes in replacement HTML")
    return {"type": kind, **({"attrs": attrs} if attrs else {}), **({"content": content} if content else {})}


def _children(tag, *, allow_inline=False):
    children = [child for child in tag.children if isinstance(child, Tag) or str(child).strip()]
    if not allow_inline and any(not isinstance(child, Tag) for child in children):
        raise WikiPatchError("Expected HTML blocks")
    return children


def _tag(fragment):
    tag = BeautifulSoup(fragment, "html.parser").find()
    if tag is None:
        raise WikiPatchError("Invalid HTML block")
    return tag


def wiki_html_blocks(html):
    return [html[start:end] for start, end in _BlockSpans(html).spans]


def ensure_wiki_block_ids(html, document):
    """Add editor block identifiers without reserializing the saved HTML."""
    try:
        spans = _BlockSpans(html).spans
    except WikiPatchError:
        return html, document
    content = document.get("content") if isinstance(document, dict) else document
    aligned = isinstance(content, list) and len(content) == len(spans) and all(isinstance(b, dict) for b in content)
    fragments = []
    normalized = []
    cursor = 0
    for index, (start, end) in enumerate(spans):
        fragment = html[start:end]
        tag = _tag(fragment)
        block = content[index] if aligned else {}
        attrs = block.get("attrs")
        attrs = attrs if isinstance(attrs, dict) else {}
        block_id = tag.get("data-id") or attrs.get("id") or str(uuid4())
        if not tag.has_attr("data-id"):
            opening = re.match(r"<[^\s/>]+", fragment).end()
            fragment = fragment[:opening] + f' data-id="{escape(str(block_id))}"' + fragment[opening:]
        fragments.extend((html[cursor:start], fragment))
        normalized.append({**block, "attrs": {**attrs, "id": str(block_id)}})
        cursor = end
    if aligned:
        document = {**document, "content": normalized} if isinstance(document, dict) else normalized
    return "".join(fragments) + html[cursor:], document


def legacy_wiki_blocks(fragments):
    blocks = []
    for fragment in fragments:
        blocks.append(_editor_block(_tag(fragment)))
    return blocks


def _row_text(tag):
    return tag.get_text(), "\t".join(cell.get_text(strip=True) for cell in _children(tag))


def _row_structure(row):
    return [
        (cell["type"], *(cell.get("attrs", {}).get(key, 1) for key in ("colspan", "rowspan")))
        for cell in row.get("content", [])
    ]


def _single_match(source, original, index):
    offset = source.find(original)
    if offset < 0:
        raise WikiPatchError("original not found", index=index, reason="original_not_found")
    if source.find(original, offset + 1) >= 0:
        raise WikiPatchError("original occurs more than once", index=index, reason="original_repeated")
    return offset


def patch_wiki_blocks(html, document, edits):
    """Apply disjoint edits against the original snapshot and retain untouched editor nodes."""
    if not isinstance(edits, list) or not edits:
        raise WikiPatchError("Supply a non-empty edits array", reason="empty_edits")
    html = html or "<p></p>"
    try:
        parsed = _BlockSpans(html)
        spans = parsed.spans
    except WikiPatchError as exc:
        raise WikiPatchError(f"could not parse source HTML ({exc})", index=1, reason="source_html") from exc
    originals = [html[start:end] for start, end in spans]
    blocks = document.get("content") if isinstance(document, dict) else document
    if not blocks:
        blocks = legacy_wiki_blocks(originals)
    if (
        not isinstance(blocks, list)
        or len(blocks) != len(spans)
        or any(not isinstance(block, dict) or not isinstance(block.get("attrs", {}), dict) for block in blocks)
    ):
        raise WikiPatchError("HTML and editor block structure differ", index=1, reason="source_structure")

    starts = {start: i for i, (start, _) in enumerate(spans)}
    ends = {end: i + 1 for i, (_, end) in enumerate(spans)}
    replacements = []
    texts = None
    table_rows = defaultdict(list)
    for block_index, (start, end) in enumerate(spans):
        if blocks[block_index].get("type") == "table":
            table_rows[block_index] = [row for row in parsed.rows if start < row[0] < end]
    for index, edit in enumerate(edits, start=1):
        if not isinstance(edit, dict) or not isinstance(edit.get("original"), str) or not edit["original"].strip():
            raise WikiPatchError("original must be a non-empty string", index=index, reason="empty_original")
        original, replacement = edit["original"], edit.get("replacement")
        if not isinstance(replacement, str) or not replacement.strip() or len(replacement.encode("utf-8")) > MAX_SIZE:
            raise WikiPatchError(
                "replacement must be non-empty and at most 10 MB", index=index, reason="invalid_replacement"
            )
        if replacement.lstrip().lower().startswith("<tr") and not original.lstrip().startswith("<"):
            matches = [
                (block_index, row_index, start, end)
                for block_index, rows in table_rows.items()
                for row_index, (start, end) in enumerate(rows)
                if original in _row_text(_tag(html[start:end]))
            ]
            if len(matches) != 1:
                reason = "original_repeated" if matches else "original_not_found"
                raise WikiPatchError("original must match exactly one table row", index=index, reason=reason)
            first, row_index, start, end = matches[0]
            try:
                table = blocks[first]
                rows = table.get("content", [])
                if len(rows) != len(table_rows[first]):
                    raise WikiPatchError("HTML and editor table structure differ")
                previous = rows[row_index]
                fragments = [replacement[a:b] for a, b in _BlockSpans(replacement).spans]
                if not fragments:
                    raise WikiPatchError("Supply one or more table rows")
                parsed_rows = []
                for offset, fragment in enumerate(fragments):
                    if offset == 0 and fragment == html[start:end]:
                        parsed_rows.append(previous)
                        continue
                    tag = _tag(fragment)
                    if tag.name != "tr" or tag.has_attr("data-id") or tag.find(attrs={"data-id": True}):
                        raise WikiPatchError("Supply table rows without data-id on new or edited cells")
                    parsed_rows.append(_editor_block(tag, top_level=False))
                row, *inserted = parsed_rows
                if _row_structure(previous) != _row_structure(row):
                    raise WikiPatchError("Replacement must preserve cell types and spans")
                if any(
                    sum(span[1] for span in _row_structure(item)) != sum(span[1] for span in _row_structure(previous))
                    or any(span[2] != 1 for span in _row_structure(item))
                    for item in inserted
                ):
                    raise WikiPatchError("Inserted rows must match the column width and cannot span other rows")
                row = {
                    **previous,
                    "content": [
                        {**old, "content": new["content"]} for old, new in zip(previous["content"], row["content"])
                    ],
                }
            except WikiPatchError as exc:
                raise WikiPatchError(str(exc), index=index, reason="replacement_html") from exc
            replacements.append((first, first + 1, index, replacement, (row_index, start, end, [row, *inserted])))
            continue
        if original.lstrip().startswith("<"):
            offset = _single_match(html, original, index)
            first, last = starts.get(offset), ends.get(offset + len(original))
            if first is None or last is None or first >= last:
                raise WikiPatchError(
                    "original must span complete top-level blocks", index=index, reason="partial_block"
                )
        else:
            if texts is None:
                try:
                    texts = [_tag(fragment).get_text() for fragment in originals]
                except WikiPatchError as exc:
                    raise WikiPatchError(
                        f"could not parse source HTML ({exc})", index=index, reason="source_html"
                    ) from exc
            offset = _single_match("\n".join(texts), original, index)
            first = next((i for i, text in enumerate(texts) if text == original), None)
            if first is None or offset != sum(len(text) + 1 for text in texts[:first]):
                raise WikiPatchError(
                    "use the full text or exact HTML of a top-level block", index=index, reason="partial_block"
                )
            last = first + 1
        if not replacement.lstrip().startswith("<"):
            replacement = f"<p>{escape(replacement, quote=False)}</p>"
        replacements.append((first, last, index, replacement, None))

    replacements.sort(key=lambda edit: (edit[0], edit[4][1] if edit[4] else -1))
    for left, right in zip(replacements, replacements[1:]):
        distinct_rows = left[4] and right[4] and left[4][1] != right[4][1]
        if right[0] < left[1] and not distinct_rows:
            raise WikiPatchError("Edits must target disjoint blocks", index=max(left[2], right[2]), reason="overlap")

    for first, last, index, replacement, row_edit in reversed(replacements):
        if row_edit is not None:
            row_index, start, end, replacement_rows = row_edit
            html = html[:start] + replacement + html[end:]
            table = blocks[first]
            rows = list(table["content"])
            rows[row_index : row_index + 1] = replacement_rows
            blocks = [*blocks[:first], {**table, "content": rows}, *blocks[last:]]
            continue
        new_html = []
        new_blocks = []
        reusable = defaultdict(deque)
        for fragment, block in zip(originals[first:last], blocks[first:last]):
            reusable[fragment].append(block)
        cursor = 0
        try:
            replacement_spans = _BlockSpans(replacement).spans
            retains_anchor = any(replacement[start:end] in reusable for start, end in replacement_spans)
            for start, end in replacement_spans:
                fragment = replacement[start:end]
                previous = reusable[fragment].popleft() if reusable.get(fragment) else None
                if previous is None:
                    tag = _tag(fragment)
                    if "data-id" in tag.attrs or tag.find(attrs={"data-id": True}):
                        raise WikiPatchError("Omit data-id on new or edited blocks")
                    if last == first + 1 and not retains_anchor and not new_blocks:
                        block_id = (blocks[first].get("attrs") or {}).get("id")
                    else:
                        block_id = str(uuid4())
                    previous = _editor_block(tag, block_id=block_id)
                    if block_id:
                        opening = fragment.index(">")
                        fragment = fragment[:opening] + f' data-id="{escape(str(block_id))}"' + fragment[opening:]
                new_html.extend((replacement[cursor:start], fragment))
                new_blocks.append(previous)
                cursor = end
            if not new_blocks:
                raise WikiPatchError("Replacement must contain at least one block")
        except WikiPatchError as exc:
            raise WikiPatchError(
                f"could not parse replacement HTML ({exc})", index=index, reason="replacement_html"
            ) from exc
        html = html[: spans[first][0]] + "".join(new_html) + replacement[cursor:] + html[spans[last - 1][1] :]
        blocks = [*blocks[:first], *new_blocks, *blocks[last:]]

    valid, message, cleaned = validate_html_content(html)
    if not valid or cleaned != html:
        raise WikiPatchError(
            message or "Replacement must use safe, normalized HTML",
            index=1 if len(edits) == 1 else None,
            reason="result_html",
        )
    return html, {**(document if isinstance(document, dict) else {}), "type": "doc", "content": blocks}

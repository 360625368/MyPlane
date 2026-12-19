# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
from html import escape

from bs4 import BeautifulSoup

from plane.utils.wiki_patch import WikiPatchError, legacy_wiki_blocks, wiki_html_blocks


def _blocks(description_json, description_html):
    content = []
    if isinstance(description_json, dict) and description_json.get("type") == "doc":
        content = description_json.get("content") or []
    elif isinstance(description_json, list):
        content = description_json
    blocks = [block for block in content if isinstance(block, dict)]
    if blocks:
        return blocks
    try:
        legacy = legacy_wiki_blocks(wiki_html_blocks(description_html or ""))
        if legacy:
            return legacy
    except WikiPatchError:
        pass
    return [{"type": "html", "attrs": {"id": "html"}, "html": description_html or ""}]


def _keyed(blocks):
    seen = {}
    keyed = []
    index = 0
    for block in blocks:
        attrs = block.get("attrs") if isinstance(block.get("attrs"), dict) else {}
        block_id = attrs.get("id")
        key = str(block_id or f"index:{index}")
        if not block_id:
            index += 1
        count = seen.get(key, 0)
        seen[key] = count + 1
        if count:
            key = f"{key}#{count}"
        keyed.append((key, block))
    return keyed


def _insert(order, side_keys):
    present = set(order)
    result = list(order)
    pending = []
    for key in side_keys:
        if key in present:
            if pending:
                index = result.index(key)
                result[index:index] = pending
                present.update(pending)
                pending = []
        elif key not in present:
            pending.append(key)
    result.extend(pending)
    return result


def _content_value(value):
    if isinstance(value, list):
        return [_content_value(item) for item in value]
    if not isinstance(value, dict):
        return value
    normalized = dict(value)
    if isinstance(attrs := normalized.get("attrs"), dict):
        attributes = {key: item for key, item in attrs.items() if item is not None and key != "class"}
        if attributes:
            normalized["attrs"] = attributes
        else:
            normalized.pop("attrs")
    return {key: _content_value(item) for key, item in normalized.items()}


def _normalized_html(html):
    document = BeautifulSoup(html or "", "html.parser")
    for tag in document.find_all(True):
        tag.attrs.pop("class", None)
        tag.attrs.pop("data-id", None)
    return str(document)


def same_wiki_html(left, right):
    return left == right or _normalized_html(left) == _normalized_html(right)


def _canonical(block):
    value = _content_value(block)
    if value:
        if value.get("type") == "html":
            value["html"] = _normalized_html(value.get("html"))
        if attrs := value.get("attrs"):
            attrs.pop("id", None)
            if not attrs:
                value.pop("attrs")
    return json.dumps(value, sort_keys=True, default=str)


def _align_keys(reference, side):
    """Match legacy blocks that acquired new editor IDs by their unchanged content."""
    occupied = set(reference) & set(side)
    by_content = {}
    for key, block in reference.items():
        if key not in occupied:
            by_content.setdefault(_canonical(block), []).append(key)
    mapping = {key: key for key in occupied}
    for key, block in side.items():
        if key not in mapping:
            matches = by_content.get(_canonical(block), [])
            if len(matches) == 1 and matches[0] not in occupied:
                mapping[key] = matches[0]
                occupied.add(matches[0])
    if len(reference) == len(side):
        for base_key, side_key in zip(reference, side):
            if base_key not in occupied and side_key not in mapping:
                mapping[side_key] = base_key
                occupied.add(base_key)
    aligned = {mapping.get(key, key): block for key, block in side.items()}
    return aligned


def _plain_text(node):
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "html":
        return node.get("html") or ""
    if node.get("text"):
        return str(node.get("text"))
    return "".join(_plain_text(child) for child in node.get("content") or [])


def block_to_html(block):
    if block is None:
        return ""
    if block.get("type") == "html":
        return block.get("html") or ""
    text = escape(_plain_text(block))
    if block.get("type") == "heading":
        level = (block.get("attrs") or {}).get("level") or 1
        try:
            level = min(max(int(level), 1), 6)
        except (TypeError, ValueError):
            level = 1
        return f"<h{level}>{text}</h{level}>"
    if block.get("type") == "blockquote":
        return f"<blockquote><p>{text}</p></blockquote>"
    return f"<p>{text}</p>"


def _with_html(description_json, description_html):
    blocks = _blocks(description_json, description_html)
    try:
        fragments = wiki_html_blocks(description_html or "")
    except WikiPatchError:
        fragments = []
    html_by_block = dict(zip(map(id, blocks), fragments)) if len(blocks) == len(fragments) else {}
    return dict(_keyed(blocks)), html_by_block


def _resolved_html(blocks, source_html):
    return "".join(source_html.get(id(block)) or block_to_html(block) for block in blocks) or "<p></p>"


def plan_merge(baseline_json, baseline_html, current_json, current_html, draft_json, draft_html):
    """Three-way merge of top-level editor blocks. Overlapping edits stay unresolved."""
    base, _ = _with_html(baseline_json, baseline_html)
    current, current_source = _with_html(current_json, current_html)
    draft, draft_source = _with_html(draft_json, draft_html)
    current = _align_keys(base, current)
    draft = _align_keys(base | current, draft)
    source_html = current_source | draft_source
    order = _insert(list(base), list(current))
    order = _insert(order, list(draft))
    blocks = []
    for key in order:
        base_block = base.get(key)
        current_block = current.get(key)
        draft_block = draft.get(key)
        base_key = _canonical(base_block)
        current_key = _canonical(current_block)
        draft_key = _canonical(draft_block)
        if current_key == draft_key:
            chosen = current_block
            conflict = False
            change = "same" if current_key == base_key else "both"
        elif current_key == base_key:
            chosen = draft_block
            conflict = False
            change = "draft"
        elif draft_key == base_key:
            chosen = current_block
            conflict = False
            change = "current"
        else:
            chosen = None
            conflict = True
            change = "conflict"
        blocks.append(
            {
                "id": key,
                "conflict": conflict,
                "change": change,
                "block": chosen,
                "baseline": base_block,
                "current": current_block,
                "draft": draft_block,
                "baseline_text": _plain_text(base_block),
                "current_text": _plain_text(current_block),
                "draft_text": _plain_text(draft_block),
                **(
                    {"current_html": source_html.get(id(current_block)), "draft_html": source_html.get(id(draft_block))}
                    if conflict
                    else {"html": source_html.get(id(chosen))}
                ),
            }
        )
    resolved = [entry["block"] for entry in blocks if entry["block"] is not None and not entry["conflict"]]
    return {
        "blocks": blocks,
        "conflicts": [entry for entry in blocks if entry["conflict"]],
        "json": {"type": "doc", "content": resolved},
        "html": _resolved_html(resolved, source_html),
    }


def apply_resolutions(plan, resolutions):
    """Return a document when every conflict block has a choice. Otherwise return None."""
    if not plan["conflicts"]:
        content = [entry["block"] for entry in plan["blocks"] if entry["block"] is not None]
        return {"type": "doc", "content": content}, plan["html"]
    choices = {}
    for item in resolutions or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        choice = item.get("choice")
        conflict = next((entry for entry in plan["conflicts"] if entry["id"] == item["id"]), None)
        if conflict is None:
            continue
        if choice == "current":
            choices[item["id"]] = conflict.get("current"), conflict.get("current_html")
        elif choice == "draft":
            choices[item["id"]] = conflict.get("draft"), conflict.get("draft_html")
        elif choice == "custom" and isinstance(item.get("block"), dict):
            choices[item["id"]] = item["block"], None
    if any(entry["id"] not in choices for entry in plan["conflicts"]):
        return None
    content = []
    source_html = {}
    for entry in plan["blocks"]:
        block, fragment = choices[entry["id"]] if entry["conflict"] else (entry["block"], entry.get("html"))
        if block is not None:
            content.append(block)
            source_html[id(block)] = fragment
    return {"type": "doc", "content": content}, _resolved_html(content, source_html)

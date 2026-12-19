# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest

from plane.utils.wiki_merge import plan_merge
from plane.utils.wiki_patch import WikiPatchError, patch_wiki_blocks

pytestmark = pytest.mark.unit


def test_disjoint_edits_use_the_original_document():
    html = "<p>Alpha &amp; Omega</p>\n<p>Middle</p>\n<p>End</p>"
    edits = [
        {"original": "End", "replacement": "Alpha & Omega"},
        {"original": "Alpha & Omega", "replacement": "Start"},
    ]
    updated, doc = patch_wiki_blocks(html, {}, edits)
    assert updated == "<p>Start</p>\n<p>Middle</p>\n<p>Alpha &amp; Omega</p>"
    assert [node["content"][0]["text"] for node in doc["content"]] == ["Start", "Middle", "Alpha & Omega"]


def test_legacy_html_insertion_keeps_unchanged_merge_blocks():
    html = "<p>Anchor</p><p><strong>Next</strong></p>"
    edits = [{"original": "<p>Anchor</p>", "replacement": "<p>Anchor</p><h3>Section</h3>"}]
    updated, doc = patch_wiki_blocks(html, {}, edits)
    plan = plan_merge({}, html, {}, html, doc, updated)
    assert [block["change"] for block in plan["blocks"]] == ["same", "draft", "same"]
    assert plan["html"] == updated


@pytest.mark.parametrize(
    "edits, error",
    [
        (
            [
                {"original": "<p>One</p><p>Two</p>", "replacement": "New"},
                {"original": "Two", "replacement": "Also new"},
            ],
            "disjoint",
        ),
        ([{"original": "One", "replacement": '<p onclick="alert(1)">No</p>'}], "Unsupported attributes"),
        ([{"original": "One", "replacement": "<h3>Malformatted</h2>"}], "Unbalanced"),
    ],
)
def test_rejects_invalid_block_edits(edits, error):
    with pytest.raises(WikiPatchError, match=error):
        patch_wiki_blocks("<p>One</p><p>Two</p>", {}, edits)


def test_patch_table_row_preserves_other_rows_and_table():
    header = "<tr><th><p>Asset</p></th><th><p>Quantity</p></th></tr>"
    row = "<tr><td><p>Gold</p></td><td><p>12</p></td></tr>"
    replacement = "<tr><td><p>Gold</p></td><td><p>15</p></td></tr>"
    html = f'<table data-id="positions"><tbody>{header}{row}</tbody></table>'
    updated, doc = patch_wiki_blocks(html, {}, [{"original": "Gold\t12", "replacement": replacement}])
    assert updated == html.replace(row, replacement)
    table = doc["content"][0]
    assert table["attrs"]["id"] == "positions"
    assert table["content"][0]["content"][0]["type"] == "tableHeader"
    assert table["content"][1]["content"][1]["content"][0]["content"][0]["text"] == "15"


def test_patch_accepts_a_complete_html_table():
    html = "<table><tbody><tr><td><p>Value</p></td></tr></tbody></table>"
    updated, doc = patch_wiki_blocks("<p>Old</p>", {}, [{"original": "Old", "replacement": html}])
    assert "<tbody><tr><td><p>Value</p></td></tr></tbody></table>" in updated
    assert doc["content"][0]["type"] == "table"


def test_merge_ignores_editor_class_and_null_defaults_but_keeps_text_alignment():
    base = {"type": "paragraph", "attrs": {"id": "a"}, "content": [{"type": "text", "text": "Before"}]}
    draft = {**base, "content": [{"type": "text", "text": "After"}]}
    current = {**base, "attrs": {"id": "a", "class": "editor", "textAlign": None}}
    plan = plan_merge([base], "<p>Before</p>", [current], '<p class="editor">Before</p>', [draft], "<p>After</p>")
    assert plan["conflicts"] == []
    assert plan["html"] == "<p>After</p>"
    current["attrs"]["textAlign"] = "right"
    plan = plan_merge(
        [base], "<p>Before</p>", [current], '<p style="text-align:right">Before</p>', [draft], "<p>After</p>"
    )
    assert len(plan["conflicts"]) == 1


def test_patch_inserts_table_rows_in_order():
    original = "<tr><td><p>Gold</p></td></tr>"
    extra = "<tr><td><p>Silver</p></td></tr><tr><td><p>Copper</p></td></tr>"
    untouched = "<tr><td><p>Platinum</p></td></tr>"
    html = f"<table><tbody>{original}{untouched}</tbody></table>"
    updated, doc = patch_wiki_blocks(html, {}, [{"original": "Gold", "replacement": original + extra}])
    assert updated == html.replace(original, original + extra)
    assert len(doc["content"][0]["content"]) == 4


def test_merge_aligns_legacy_blocks_that_acquire_editor_ids():
    baseline = "<p>Alpha</p><p>Beta</p>"
    published = '<p data-id="generated" class="editor">Alpha</p><p data-id="b">Beta published</p>'
    plan = plan_merge({}, baseline, {}, published, {}, "<p>Alpha draft</p><p>Beta</p>")
    assert not plan["conflicts"]
    assert "Alpha draft" in plan["html"]
    assert "Beta published" in plan["html"]

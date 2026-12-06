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

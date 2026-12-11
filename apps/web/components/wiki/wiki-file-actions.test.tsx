/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, fireEvent } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { TWikiNode } from "@/services/wiki.service";
import { WikiFileActions } from "./wiki-file-actions";

vi.mock("@plane/i18n", () => ({
  useTranslation: () => ({
    t: (key: string) => (key === "workspace_wiki.confirm_lock" ? "锁上后所有人都不能提变更请求" : key),
  }),
}));

const node: TWikiNode = {
  id: "file",
  parent_id: "folder",
  name: "Notes",
  node_type: "file",
  is_root: false,
  sort_order: 0,
  owned_by: "owner",
  access: "editable",
  is_creator: true,
  can_delete: true,
  can_manage_access: true,
  can_rename: true,
  can_move: true,
  can_create_child: false,
  is_locked: false,
  archived_at: null,
  logo_props: {},
  color: "",
  view_props: {},
  can_edit_body: true,
};

it("requires confirmation to lock the file", () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  const onLock = vi.fn();
  const noop = () => {};
  try {
    render(
      <WikiFileActions
        node={node}
        favorite={false}
        onLock={onLock}
        onArchive={noop}
        onFavorite={noop}
        onDuplicate={noop}
        onVersions={noop}
        onWide={noop}
        onColor={noop}
      />
    );
    const lock = screen.getByRole("button", { name: "workspace_wiki.lock" });
    fireEvent.click(lock);
    expect(confirm).toHaveBeenCalledWith("锁上后所有人都不能提变更请求");
    expect(onLock).not.toHaveBeenCalled();

    fireEvent.click(lock);
    expect(onLock).toHaveBeenCalledTimes(1);
  } finally {
    confirm.mockRestore();
  }
});

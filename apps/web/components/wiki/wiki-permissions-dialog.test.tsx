/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import type { TWikiMemberAccess, TWikiNode } from "@/services/wiki.service";
import { WikiPermissionsDialog } from "./wiki-permissions-dialog";

const { access, update } = vi.hoisted(() => ({ access: vi.fn(), update: vi.fn() }));

vi.mock("@/services/wiki.service", () => ({
  WikiService: class {
    access = access;
    update = update;
  },
}));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const node: TWikiNode = {
  id: "file",
  parent_id: "folder",
  name: "Notes",
  node_type: "file",
  is_root: false,
  sort_order: 0,
  owned_by: "owner",
  workspace_owner: "owner",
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
  can_transfer: true,
  can_configure_critical: true,
};

const member: TWikiMemberAccess = {
  id: "ancestor",
  display_name: "Ancestor",
  email: "ancestor@example.test",
  explicit_access: "invisible",
  effective_access: "editable",
  access_locked: false,
  can_set_invisible: false,
};

beforeEach(() => {
  access.mockResolvedValue([member]);
  update.mockResolvedValue(node);
  update.mockClear();
});

it("preserves a legacy invisible grant without allowing it as a new choice", async () => {
  render(
    <WikiPermissionsDialog
      workspaceSlug="team"
      nodeId={node.id}
      node={node}
      open
      onClose={vi.fn()}
      onChanged={vi.fn()}
    />
  );

  const accessSelect = await screen.findByRole("combobox", { name: "Ancestor" });
  const legacy = [...(accessSelect as HTMLSelectElement).options].find((option) => option.value === "legacy-invisible");
  expect(legacy).toHaveProperty("disabled", true);
  expect(within(accessSelect).queryByRole("option", { name: "workspace_wiki.access.invisible" })).toBeNull();
});

it("sends the selected creator and critical signers through the owner controls", async () => {
  render(
    <WikiPermissionsDialog
      workspaceSlug="team"
      nodeId={node.id}
      node={node}
      open
      onClose={vi.fn()}
      onChanged={vi.fn()}
    />
  );

  const user = userEvent.setup();
  const creatorSelect = await screen.findByRole("combobox", { name: "workspace_wiki.transfer_creator" });
  await user.selectOptions(creatorSelect, member.id);
  await user.click(screen.getByRole("button", { name: "workspace_wiki.transfer_creator" }));
  expect(update).toHaveBeenLastCalledWith("team", node.id, { owned_by: member.id });

  await user.click(screen.getByRole("checkbox", { name: "Ancestor" }));
  await user.click(screen.getByRole("button", { name: "workspace_wiki.save_signers" }));
  expect(update).toHaveBeenLastCalledWith("team", node.id, { critical_signers: [member.id] });
});

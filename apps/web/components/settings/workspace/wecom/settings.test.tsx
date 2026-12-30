/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 */

import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import Page from "@/app/(all)/[workspaceSlug]/(settings)/settings/(workspace)/wecom/page";

const { retrieve, save, bind, send, allow } = vi.hoisted(() => ({
  retrieve: vi.fn(),
  save: vi.fn(),
  bind: vi.fn(),
  send: vi.fn(),
  allow: vi.fn(),
}));
vi.mock("@/components/common/breadcrumb-link", () => ({
  BreadcrumbLink: ({ label }: { label: string }) => <span>{label}</span>,
}));
vi.mock("react-router", () => ({ useParams: () => ({ workspaceSlug: "team" }) }));
vi.mock("@/hooks/store/user", () => ({ useUserPermissions: () => ({ allowPermissions: allow }) }));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/core/page-title", () => ({ PageHead: () => null }));
vi.mock("@/components/settings/content-wrapper", () => ({
  SettingsContentWrapper: ({ children, header }: { children: React.ReactNode; header?: React.ReactNode }) => (
    <div>
      {header}
      {children}
    </div>
  ),
}));
vi.mock("@/components/auth-screens/not-authorized-view", () => ({ NotAuthorizedView: () => <p>Forbidden</p> }));
vi.mock("@/services/wecom.service", () => ({
  WeComService: class {
    retrieve = retrieve;
    save = save;
    bind = bind;
    act = send;
  },
}));

const config = {
  corp_id: "corp",
  agent_id: "1000001",
  enabled: true,
  notify_created: false,
  notify_updated: false,
  notify_deleted: false,
  notify_comment: false,
  has_secret: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  allow.mockReturnValue(true);
  retrieve.mockResolvedValue({ config, members: [{ id: "member", name: "Alice", wecom_user_id: "" }] });
});

it("saves a member binding and checks credentials without sending a message", async () => {
  bind.mockResolvedValue(undefined);
  send.mockResolvedValue(undefined);
  render(<Page />);
  const input = await screen.findByRole("textbox", { name: "Alice" });
  const user = userEvent.setup();
  await user.type(input, "ding-alice");
  const row = input.closest("tr")!;
  await user.click(within(row as HTMLElement).getByRole("button", { name: "workspace_wecom.save" }));
  expect(bind).toHaveBeenCalledWith("team", "member", "ding-alice");
  expect(await screen.findByText("workspace_wecom.binding_saved")).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "workspace_wecom.check" }));
  expect(send).toHaveBeenCalledWith("team", { action: "check" });
  expect(await screen.findByText("workspace_wecom.checked")).not.toBeNull();
});

it("keeps an existing secret when the password field is blank", async () => {
  save.mockResolvedValue(config);
  render(<Page />);
  await screen.findByLabelText("Application Secret");
  const user = userEvent.setup();
  await user.click(screen.getAllByRole("button", { name: "workspace_wecom.save" })[0]);
  expect(save).toHaveBeenCalledWith("team", {
    corp_id: "corp",
    agent_id: "1000001",
    enabled: true,
    notify_created: false,
    notify_updated: false,
    notify_deleted: false,
    notify_comment: false,
    corp_secret: "",
  });
  expect(await screen.findByText("workspace_wecom.saved")).not.toBeNull();
});

it("does not fetch credentials or member bindings for non-admins", () => {
  allow.mockReturnValue(false);
  render(<Page />);
  expect(screen.getByText("Forbidden")).not.toBeNull();
  expect(retrieve).not.toHaveBeenCalled();
});

it("opens a member-specific message dialog and sends to that member", async () => {
  retrieve.mockResolvedValue({ config, members: [{ id: "member", name: "Alice", wecom_user_id: "ding-alice" }] });
  send.mockResolvedValue(undefined);
  render(<Page />);
  await screen.findByRole("textbox", { name: "Alice" });
  expect(screen.queryByRole("dialog")).toBeNull();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "workspace_wecom.send" }));
  const dialog = await screen.findByRole("dialog");
  await user.type(within(dialog).getByRole("textbox"), "Hello Alice");
  await user.click(within(dialog).getByRole("button", { name: "workspace_wecom.send" }));
  expect(send).toHaveBeenCalledWith("team", { action: "send", member_id: "member", content: "Hello Alice" });
  expect(await screen.findByText("workspace_wecom.sent")).not.toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("disables sending for an unbound member", async () => {
  render(<Page />);
  await screen.findByRole("textbox", { name: "Alice" });
  expect((screen.getByRole("button", { name: "workspace_wecom.send" }) as HTMLButtonElement).disabled).toBe(true);
});

it("shows the workspace settings header", async () => {
  render(<Page />);
  await screen.findByRole("textbox", { name: "Alice" });
  expect(screen.getAllByText("workspace_wecom.title").length).toBe(2);
});

it("saves only the selected work item notification events", async () => {
  save.mockResolvedValue({ ...config, notify_created: true, notify_comment: true });
  render(<Page />);
  await screen.findByRole("textbox", { name: "Alice" });
  const user = userEvent.setup();
  await user.click(screen.getByRole("checkbox", { name: "workspace_wecom.notify_created" }));
  await user.click(screen.getByRole("checkbox", { name: "workspace_wecom.notify_comment" }));
  await user.click(screen.getAllByRole("button", { name: "workspace_wecom.save" })[0]);
  expect(save).toHaveBeenCalledWith(
    "team",
    expect.objectContaining({
      notify_created: true,
      notify_updated: false,
      notify_deleted: false,
      notify_comment: true,
    })
  );
});

import React from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, it, vi } from "vitest";
import { WikiExplorer } from "./wiki-explorer";

const { list } = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/services/wiki.service", () => ({
  WikiService: class {
    list = list;
  },
}));
vi.mock("@makeplane/propel/components/tabs", () => ({
  Tabs: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  TabsList: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Tab: () => null,
}));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@plane/blocks/emoji-icon-picker", () => ({ Logo: () => null }));
vi.mock("@/components/core/page-title", () => ({ PageHead: () => null }));
vi.mock("./wiki-comments-dialog", () => ({ WikiCommentsDialog: () => null }));
vi.mock("./wiki-document", () => ({ WikiDocument: () => null }));
vi.mock("./wiki-permissions-dialog", () => ({ WikiPermissionsDialog: () => null }));
vi.mock("./wiki-node-menu", () => ({ WikiNodeMenu: () => null }));
vi.mock("./wiki-logo", () => ({ WikiLogoControl: () => null, wikiLogo: () => undefined }));
vi.mock("./wiki-draggable-row", () => ({
  WikiDraggableRow: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
vi.mock("./use-wiki-file-navigation", () => ({
  useWikiFileNavigation: () => ({ loadingName: null, loaded: null, failed: false, cancel: vi.fn(), openFile: vi.fn() }),
}));

it("starts collapsed and supports expanding and collapsing every level", async () => {
  list.mockResolvedValue([
    { id: "root", name: "Wiki", node_type: "folder", is_root: true },
    { id: "folder", parent_id: "root", name: "Folder", node_type: "folder", sort_order: 1 },
    { id: "nested", parent_id: "folder", name: "Nested", node_type: "folder", sort_order: 1 },
    { id: "file", parent_id: "nested", name: "Document", node_type: "file", sort_order: 1 },
  ]);
  render(
    <MemoryRouter>
      <WikiExplorer workspaceSlug="team" />
    </MemoryRouter>
  );
  const sidebar = within(screen.getByRole("complementary"));
  await waitFor(() =>
    expect(sidebar.getByRole("button", { name: "Folder" }).getAttribute("aria-expanded")).toBe("false")
  );
  expect(sidebar.queryByText("Nested")).toBeNull();
  expect(sidebar.queryByText("Document")).toBeNull();
  await userEvent.click(sidebar.getByRole("button", { name: "workspace_wiki.expand_all" }));
  expect(sidebar.getByText("Document")).toBeTruthy();
  expect(sidebar.getByRole("button", { name: "Nested" }).getAttribute("aria-expanded")).toBe("true");
  await userEvent.click(sidebar.getByRole("button", { name: "workspace_wiki.collapse_all" }));
  expect(sidebar.queryByText("Nested")).toBeNull();
  await userEvent.click(sidebar.getByRole("button", { name: "Folder" }));
  expect(sidebar.getByRole("button", { name: "Nested" }).getAttribute("aria-expanded")).toBe("false");
  expect(sidebar.queryByText("Document")).toBeNull();
});

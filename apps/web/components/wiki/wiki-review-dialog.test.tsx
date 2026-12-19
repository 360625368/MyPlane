/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { WikiReviewDialog } from "./wiki-review-dialog";

vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/editor/document/editor", () => ({ DocumentEditor: () => null }));

it("shows loading before an empty change request response", () => {
  const props = {
    open: true,
    changes: [],
    loadError: false,
    workspaceSlug: "team",
    workspaceId: "team",
    onOpenChange: vi.fn(),
    onClose: vi.fn(),
    onApply: vi.fn(),
  };
  const { rerender } = render(<WikiReviewDialog {...props} loading />);
  expect(screen.getByRole("status").textContent).toBe("workspace_wiki.loading");
  expect(screen.queryByText("workspace_wiki.no_results")).toBeNull();

  rerender(<WikiReviewDialog {...props} loading={false} />);
  expect(screen.getByText("workspace_wiki.no_results")).toBeTruthy();
});

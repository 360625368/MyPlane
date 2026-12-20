/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { IState } from "@plane/types";
import { IssueService } from "@/services/issue/issue.service";
import { StateUpdate } from "./create-update/update";

const { toast, patch } = vi.hoisted(() => ({ toast: vi.fn(), patch: vi.fn() }));
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));
vi.mock("@/services/api.service", () => ({
  APIService: class {
    patch = patch;
  },
}));
vi.mock("@/components/project-states", () => ({
  StateForm: ({ onSubmit }: { onSubmit: (data: Partial<IState>) => Promise<unknown> }) => (
    <button type="button" onClick={() => void onSubmit({ name: "Changed" })}>
      改名
    </button>
  ),
}));

it("shows the workspace administrator rejection when renaming a state", async () => {
  const message = "状态全公司共用一套，只有工作区管理员能改。";
  const update = vi.fn().mockRejectedValue({ status: 403, data: { error: message } });
  const close = vi.fn();
  render(<StateUpdate state={{ id: "state" } as IState} updateStateCallback={update} handleClose={close} />);
  fireEvent.click(screen.getByRole("button", { name: "改名" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ type: "error", message })));
  expect(close).not.toHaveBeenCalled();
});

it("shows the Chinese self-acceptance rejection on work item updates", async () => {
  const body = { issue_requirements: ["self_acceptance_forbidden"] };
  patch.mockRejectedValueOnce({ response: { data: body } });
  await expect(
    new IssueService().patchIssue("g-choco-quant", "project", "issue", { state_id: "accepted" })
  ).rejects.toEqual(body);
  expect(toast).toHaveBeenCalledWith(
    expect.objectContaining({
      type: "error",
      message: "Accepted 要由接收方确认，负责人不能自己验收。",
    })
  );
});

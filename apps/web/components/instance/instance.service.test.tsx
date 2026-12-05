/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 */

import { AxiosError } from "axios";
import type { AxiosResponse } from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InstanceService } from "@/services/instance.service";

function responseError(status: number) {
  return new AxiosError(`HTTP ${status}`, undefined, undefined, undefined, { status } as AxiosResponse);
}

afterEach(() => vi.useRealTimers());

describe("instance availability during deployment", () => {
  it("recovers from startup 502s without rejecting the instance request", async () => {
    vi.useFakeTimers();
    const service = new InstanceService();
    const data = { instance: { is_setup_done: true } };
    const get = vi.spyOn(service, "get").mockRejectedValueOnce(responseError(502)).mockResolvedValueOnce({ data });
    const result = expect(service.getInstanceInfo()).resolves.toEqual(data);
    await vi.advanceTimersByTimeAsync(5_000);
    await result;
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("immediately surfaces a non-transient error", async () => {
    const service = new InstanceService();
    const error = responseError(403);
    const get = vi.spyOn(service, "get").mockRejectedValue(error);
    await expect(service.getInstanceInfo()).rejects.toBe(error);
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("stops retrying if the API stays unavailable", async () => {
    vi.useFakeTimers();
    const service = new InstanceService();
    const error = responseError(503);
    vi.spyOn(service, "get").mockRejectedValue(error);
    const result = expect(service.getInstanceInfo()).rejects.toBe(error);
    await vi.advanceTimersByTimeAsync(75_000);
    await result;
  });
});

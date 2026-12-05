/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { isAxiosError } from "axios";
// types
import { API_BASE_URL } from "@plane/constants";
import type { IInstanceInfo } from "@plane/types";
// helpers
// services
import { APIService } from "@/services/api.service";

export class InstanceService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  async requestCSRFToken(): Promise<{ csrf_token: string }> {
    return this.get("/auth/get-csrf-token/")
      .then((response) => response.data)
      .catch((error) => {
        throw error;
      });
  }

  async getInstanceInfo(): Promise<IInstanceInfo> {
    const deadline = Date.now() + 75_000;
    while (true) {
      try {
        const response = await this.get("/api/instances/", {}, { timeout: 5_000 });
        return response.data;
      } catch (error) {
        // The production proxy can briefly return 502 while the API container starts.
        if (!isAxiosError(error)) throw error;
        const status = error.response?.status;
        const temporary =
          status === 502 ||
          status === 503 ||
          status === 504 ||
          error.code === "ERR_NETWORK" ||
          error.code === "ECONNABORTED";
        if (!temporary || Date.now() + 5_000 >= deadline) throw error;
        await new Promise<void>((resolve) => setTimeout(resolve, 5_000));
      }
    }
  }
}

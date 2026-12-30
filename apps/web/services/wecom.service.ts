/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 */

import { API_BASE_URL } from "@plane/constants";
import { APIService } from "@/services/api.service";

export type TWeComConfig = {
  corp_id: string;
  agent_id: string;
  enabled: boolean;
  notify_created: boolean;
  notify_updated: boolean;
  notify_deleted: boolean;
  notify_comment: boolean;
  has_secret: boolean;
};
export type TWeComMember = { id: string; name: string; avatar_url?: string | null; wecom_user_id: string };
export class WeComService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }
  async retrieve(slug: string): Promise<{ config: TWeComConfig; members: TWeComMember[] }> {
    return (await this.get(`/api/workspaces/${slug}/wecom/`)).data;
  }
  async save(slug: string, config: Omit<TWeComConfig, "has_secret"> & { corp_secret: string }): Promise<TWeComConfig> {
    return (await this.put(`/api/workspaces/${slug}/wecom/`, config)).data;
  }
  async bind(slug: string, memberId: string, userId: string): Promise<void> {
    await this.patch(`/api/workspaces/${slug}/wecom/`, { member_id: memberId, wecom_user_id: userId });
  }
  async act(slug: string, data: { action: "check" | "send"; member_id?: string; content?: string }): Promise<void> {
    await this.post(`/api/workspaces/${slug}/wecom/messages/`, data);
  }
}

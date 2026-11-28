/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 */

import { API_BASE_URL } from "@plane/constants";
import { APIService } from "@/services/api.service";

export type TDingTalkConfig = {
  corp_id: string;
  app_key: string;
  robot_code: string;
  enabled: boolean;
  notify_created: boolean;
  notify_updated: boolean;
  notify_deleted: boolean;
  has_secret: boolean;
};
export type TDingTalkMember = { id: string; name: string; avatar_url?: string | null; dingtalk_user_id: string };
export class DingTalkService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }
  async retrieve(slug: string): Promise<{ config: TDingTalkConfig; members: TDingTalkMember[] }> {
    return (await this.get(`/api/workspaces/${slug}/dingtalk/`)).data;
  }
  async save(
    slug: string,
    config: Omit<TDingTalkConfig, "has_secret"> & { app_secret: string }
  ): Promise<TDingTalkConfig> {
    return (await this.put(`/api/workspaces/${slug}/dingtalk/`, config)).data;
  }
  async bind(slug: string, memberId: string, userId: string): Promise<void> {
    await this.patch(`/api/workspaces/${slug}/dingtalk/`, { member_id: memberId, dingtalk_user_id: userId });
  }
  async act(slug: string, data: { action: "check" | "send"; member_id?: string; content?: string }): Promise<void> {
    await this.post(`/api/workspaces/${slug}/dingtalk/messages/`, data);
  }
}

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 */

import { useEffect, useState } from "react";
import { useParams } from "react-router";
import { observer } from "mobx-react";
import { AddOutline, EditOutline, DeleteOutline, InfoOutline } from "@makeplane/propel/icons";
import { Avatar } from "@makeplane/propel/components/avatar";
import { getFileURL } from "@plane/utils";
import { Button } from "@makeplane/propel/components/button";
import { InputField } from "@makeplane/propel/components/input-field";
import {
  Dialog,
  DialogContent,
  DialogMain,
  DialogHeader,
  DialogHeading,
  DialogTitle,
  DialogBody,
  DialogActions,
} from "@makeplane/propel/components/dialog";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
import { SettingsHeading } from "@/components/settings/heading";
import { NotAuthorizedView } from "@/components/auth-screens/not-authorized-view";
import { PageHead } from "@/components/core/page-title";
import { useUserPermissions } from "@/hooks/store/user";
import { DingTalkService } from "@/services/dingtalk.service";
import type { TDingTalkConfig, TDingTalkMember } from "@/services/dingtalk.service";

import { DingTalkWorkspaceSettingsHeader } from "./header";

const service = new DingTalkService();
const errorCodes = new Set([
  "dingtalk_secret_required",
  "dingtalk_secret_unavailable",
  "dingtalk_not_configured",
  "dingtalk_user_already_bound",
  "dingtalk_message_required",
  "dingtalk_member_unbound",
  "dingtalk_rate_limited",
  "dingtalk_unavailable",
  "dingtalk_rejected",
  "dingtalk_recipient_rejected",
  "dingtalk_disabled",
]);

function DingTalkSettings({ slug }: { slug: string }) {
  const { t } = useTranslation();
  const [config, setConfig] = useState<TDingTalkConfig | null>(null);
  const [secret, setSecret] = useState("");
  const [members, setMembers] = useState<TDingTalkMember[]>([]);
  const [savedBindings, setSavedBindings] = useState<Record<string, string>>({});
  const [recipient, setRecipient] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ key: string; error: boolean; check?: boolean } | null>(null);
  const [retry, setRetry] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    const load = async () => {
      try {
        const result = await service.retrieve(slug);
        if (!active) return;
        setConfig(result.config);
        setMembers(result.members);
        setSavedBindings(Object.fromEntries(result.members.map((member) => [member.id, member.dingtalk_user_id])));
        setStatus(null);
      } catch {
        if (active) setStatus({ key: "error", error: true });
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, [slug, retry]);

  const run = async (action: () => Promise<void>, success: string) => {
    if (busy) return;
    setBusy(true);
    setStatus(null);
    try {
      await action();
      setStatus({ key: success, error: false, check: success === "checked" });
    } catch (error: unknown) {
      const data = (error as { response?: { data?: { error?: string } } })?.response?.data;
      setStatus({
        key: data?.error && errorCodes.has(data.error) ? data.error : "error",
        error: true,
        check: success === "checked",
      });
    } finally {
      setBusy(false);
    }
  };

  const selectedMember = members.find((member) => member.id === recipient);
  const field = "rounded-md border border-subtle bg-layer-1 px-3 py-2 text-body-sm-regular";
  return (
    <SettingsContentWrapper header={<DingTalkWorkspaceSettingsHeader />}>
      <PageHead title={t("workspace_dingtalk.title")} />
      <div className="space-y-8">
        <SettingsHeading title={t("workspace_dingtalk.title")} description={t("workspace_dingtalk.description")} />
        {status && !status.check && (
          <p
            role={status.error ? "alert" : "status"}
            className={status.error ? "text-danger-primary" : "text-secondary"}
          >
            {t(`workspace_dingtalk.${status.key}`)}
          </p>
        )}
        {loading ? (
          <p role="status">{t("loading")}</p>
        ) : !config ? (
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            label={t("workspace_dingtalk.retry")}
            onClick={() => setRetry((value) => value + 1)}
          />
        ) : (
          <>
            <form
              className="w-full"
              onSubmit={(event) => {
                event.preventDefault();
                void run(async () => {
                  const saved = await service.save(slug, {
                    corp_id: config.corp_id,
                    app_key: config.app_key,
                    robot_code: config.robot_code,
                    enabled: config.enabled,
                    notify_created: config.notify_created,
                    notify_updated: config.notify_updated,
                    notify_deleted: config.notify_deleted,
                    app_secret: secret,
                  });
                  setConfig(saved);
                  setSecret("");
                }, "saved");
              }}
            >
              <fieldset disabled={busy} className="flex flex-col gap-7">
                <div className="grid w-full grid-cols-1 items-start gap-8 xl:grid-cols-2">
                  {(["corp_id", "app_key", "robot_code"] as const).map((key) => (
                    <InputField
                      key={key}
                      size="md"
                      orientation="vertical"
                      label={t(`workspace_dingtalk.${key}`)}
                      value={config[key]}
                      required
                      maxLength={255}
                      onChange={(event) => setConfig({ ...config, [key]: event.target.value })}
                    />
                  ))}
                  <InputField
                    size="md"
                    orientation="vertical"
                    type="password"
                    autoComplete="new-password"
                    label="Client Secret / AppSecret"
                    value={secret}
                    required={!config.has_secret}
                    maxLength={2048}
                    hint={t(config.has_secret ? "workspace_dingtalk.secret_saved" : "workspace_dingtalk.secret_hint")}
                    onChange={(event) => setSecret(event.target.value)}
                  />
                </div>
                <label className="flex items-center gap-2 text-body-sm-regular">
                  <input
                    type="checkbox"
                    checked={config.enabled}
                    onChange={(event) => setConfig({ ...config, enabled: event.target.checked })}
                  />
                  {t("workspace_dingtalk.enabled")}
                </label>
                <section
                  className="space-y-4 border-t border-subtle pt-6"
                  aria-labelledby="work-item-notifications-heading"
                >
                  <div className="space-y-1.5">
                    <h4 id="work-item-notifications-heading" className="text-h4-medium text-primary">
                      {t("workspace_dingtalk.notifications")}
                    </h4>
                    <p className="text-body-xs-regular text-tertiary">{t("workspace_dingtalk.notifications_hint")}</p>
                  </div>
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                    {(
                      [
                        { key: "notify_created", icon: AddOutline },
                        { key: "notify_updated", icon: EditOutline },
                        { key: "notify_deleted", icon: DeleteOutline },
                      ] as const
                    ).map(({ key, icon: EventIcon }) => (
                      <label
                        key={key}
                        className={`group relative flex cursor-pointer flex-col gap-3 rounded-lg border p-4 transition-colors focus-within:ring-2 focus-within:ring-accent-strong ${config[key] ? "border-accent-strong bg-accent-subtle" : "border-subtle bg-surface-1 hover:bg-layer-1"} ${busy ? "pointer-events-none opacity-60" : ""}`}
                      >
                        <div className="flex items-center justify-between gap-3">
                          <span
                            className={`flex size-8 items-center justify-center rounded-md ${config[key] ? "bg-surface-1 text-accent-primary" : "bg-layer-1 text-secondary"}`}
                          >
                            <EventIcon aria-hidden="true" className="size-4" />
                          </span>
                          <input
                            type="checkbox"
                            aria-label={t(`workspace_dingtalk.${key}`)}
                            className="accent-accent-primary size-4 cursor-pointer"
                            checked={config[key] ?? false}
                            onChange={(event) => setConfig({ ...config, [key]: event.target.checked })}
                          />
                        </div>
                        <div className="space-y-1">
                          <span className="block text-body-sm-medium text-primary">
                            {t(`workspace_dingtalk.${key}`)}
                          </span>
                          <span className="block text-body-xs-regular leading-relaxed text-tertiary">
                            {t(`workspace_dingtalk.${key}_description`)}
                          </span>
                        </div>
                      </label>
                    ))}
                  </div>
                </section>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    stretch="auto"
                    label={t("workspace_dingtalk.save")}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    stretch="auto"
                    disabled={!config.has_secret}
                    label={t("workspace_dingtalk.check")}
                    onClick={() => void run(() => service.act(slug, { action: "check" }), "checked")}
                  />
                  {status?.check && (
                    <p
                      role={status.error ? "alert" : "status"}
                      className={`flex min-w-0 flex-1 items-center gap-1.5 text-body-xs-regular ${status.error ? "text-danger-primary" : "text-secondary"}`}
                    >
                      <InfoOutline aria-hidden="true" className="size-4 shrink-0" />
                      <span>{t(`workspace_dingtalk.${status.key}`)}</span>
                    </p>
                  )}
                </div>
              </fieldset>
            </form>
            <section className="space-y-4">
              <SettingsHeading
                title={t("workspace_dingtalk.members")}
                variant="h4"
                description={t("workspace_dingtalk.binding_hint")}
              />
              <div className="overflow-x-auto rounded-lg border border-subtle">
                <table className="w-full min-w-[640px] text-left text-body-sm-regular">
                  <thead className="bg-layer-1 text-secondary">
                    <tr className="border-b border-subtle">
                      <th scope="col" className="w-1/3 px-3 py-4 font-medium">
                        {t("workspace_dingtalk.member_name")}
                      </th>
                      <th scope="col" className="px-3 py-4 font-medium">
                        DingTalk userId
                      </th>
                      <th scope="col" className="w-64 px-3 py-4 font-medium">
                        {t("workspace_dingtalk.actions")}
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-subtle">
                    {members.map((member) => (
                      <tr key={member.id} className="hover:bg-layer-1">
                        <td className="px-3 py-3">
                          <div className="flex items-center gap-2">
                            <Avatar size="sm" src={getFileURL(member.avatar_url ?? "")} alt={member.name} />
                            <span className="truncate text-primary">{member.name}</span>
                          </div>
                        </td>
                        <td className="px-3 py-2">
                          <div className="max-w-sm">
                            <InputField
                              size="md"
                              orientation="vertical"
                              aria-label={member.name}
                              placeholder="DingTalk userId"
                              value={member.dingtalk_user_id}
                              maxLength={255}
                              disabled={busy}
                              onChange={(event) =>
                                setMembers((items) =>
                                  items.map((item) =>
                                    item.id === member.id ? { ...item, dingtalk_user_id: event.target.value } : item
                                  )
                                )
                              }
                            />
                          </div>
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2">
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              stretch="auto"
                              disabled={busy || !config.has_secret}
                              label={t("workspace_dingtalk.save")}
                              onClick={() =>
                                void run(async () => {
                                  const userId = member.dingtalk_user_id.trim();
                                  await service.bind(slug, member.id, userId);
                                  setSavedBindings((current) => ({ ...current, [member.id]: userId }));
                                }, "binding_saved")
                              }
                            />
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              stretch="auto"
                              disabled={
                                busy ||
                                !config.has_secret ||
                                !config.enabled ||
                                !savedBindings[member.id] ||
                                member.dingtalk_user_id.trim() !== savedBindings[member.id]
                              }
                              label={t("workspace_dingtalk.send")}
                              onClick={() => {
                                setRecipient(member.id);
                                setContent("");
                                setStatus(null);
                              }}
                            />
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <Dialog
              open={!!selectedMember}
              onOpenChange={(open) => {
                if (!open && !busy) {
                  setRecipient(null);
                  setContent("");
                }
              }}
            >
              <DialogContent size="md">
                <DialogMain>
                  <DialogHeader>
                    <DialogHeading>
                      <DialogTitle>
                        {t("workspace_dingtalk.send_title")} · {selectedMember?.name}
                      </DialogTitle>
                    </DialogHeading>
                  </DialogHeader>
                  <DialogBody>
                    <div className="space-y-4">
                      <p className="text-body-sm-regular text-secondary">{t("workspace_dingtalk.send_hint")}</p>
                      <div className="rounded-lg border border-subtle bg-layer-2 px-3 py-2 text-body-sm-regular">
                        <span className="font-medium">{selectedMember?.name}</span>
                        <span className="ml-2 text-tertiary">{recipient ? savedBindings[recipient] : ""}</span>
                      </div>
                      <label className="flex flex-col gap-2 text-body-sm-medium">
                        {t("workspace_dingtalk.message")}
                        <textarea
                          className={`${field} focus:ring-brand-primary min-h-36 resize-y focus:ring-2 focus:outline-none`}
                          rows={5}
                          value={content}
                          maxLength={2000}
                          disabled={busy}
                          onChange={(event) => setContent(event.target.value)}
                        />
                      </label>
                      <p className="text-right text-caption-sm-regular text-tertiary">{content.length} / 2000</p>
                      {status?.error && (
                        <p role="alert" className="text-body-sm-regular text-danger-primary">
                          {t(`workspace_dingtalk.${status.key}`)}
                        </p>
                      )}
                    </div>
                  </DialogBody>
                </DialogMain>
                <DialogActions>
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label={t("cancel")}
                    disabled={busy}
                    onClick={() => {
                      setRecipient(null);
                      setContent("");
                    }}
                  />
                  <Button
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label={t("workspace_dingtalk.send")}
                    loading={busy}
                    disabled={busy || !config.enabled || !recipient || !content.trim()}
                    onClick={() => {
                      if (recipient)
                        void run(async () => {
                          await service.act(slug, { action: "send", member_id: recipient, content: content.trim() });
                          setRecipient(null);
                          setContent("");
                        }, "sent");
                    }}
                  />
                </DialogActions>
              </DialogContent>
            </Dialog>
          </>
        )}
      </div>
    </SettingsContentWrapper>
  );
}

export default observer(function DingTalkSettingsPage() {
  const { workspaceSlug } = useParams();
  const { allowPermissions } = useUserPermissions();
  if (!allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.WORKSPACE))
    return <NotAuthorizedView section="settings" className="h-auto" />;
  const slug = workspaceSlug ?? "";
  return <DingTalkSettings key={slug} slug={slug} />;
});

/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { CloseOutline } from "@makeplane/propel/icons";
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogCloseGroup,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { Button } from "@makeplane/propel/components/button";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { useTranslation } from "@plane/i18n";
import type { TWikiAccess, TWikiMemberAccess, TWikiNode } from "@/services/wiki.service";
import { WikiService } from "@/services/wiki.service";

const wikiService = new WikiService();

const ACCESS_OPTIONS: {
  value: "inherit" | TWikiAccess;
  label:
    | "workspace_wiki.access.inherit"
    | "workspace_wiki.access.invisible"
    | "workspace_wiki.access.visible"
    | "workspace_wiki.access.editable";
}[] = [
  { value: "inherit", label: "workspace_wiki.access.inherit" },
  { value: "invisible", label: "workspace_wiki.access.invisible" },
  { value: "visible", label: "workspace_wiki.access.visible" },
  { value: "editable", label: "workspace_wiki.access.editable" },
];

type Props = {
  workspaceSlug: string;
  nodeId: string | null;
  node: TWikiNode | null;
  onChanged: () => Promise<void>;
  open: boolean;
  onClose: () => void;
};

export function WikiPermissionsDialog(props: Props) {
  const { workspaceSlug, nodeId, node, open, onClose, onChanged } = props;
  const { t } = useTranslation();
  const [members, setMembers] = useState<TWikiMemberAccess[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [creator, setCreator] = useState("");
  const [signers, setSigners] = useState<string[]>([]);

  useEffect(() => {
    if (!open || !nodeId) return;
    let cancelled = false;
    setCreator(node?.owned_by ?? "");
    setSigners(node?.critical_signers ?? []);
    setLoading(true);
    setMessage("");
    void wikiService
      .access(workspaceSlug, nodeId)
      .then((items) => {
        if (!cancelled) setMembers(items);
        return undefined;
      })
      .catch(() => {
        if (!cancelled) setMessage(t("workspace_wiki.forbidden"));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // `t` is a new function every render; depending on it retriggers this effect forever.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId, open, workspaceSlug]);

  const changeAccess = (memberId: string, value: string) => {
    if (!nodeId || members.find((member) => member.id === memberId)?.access_locked) return;
    const access = value === "inherit" ? null : (value as TWikiAccess);
    setMessage("");
    void wikiService
      .updateAccess(workspaceSlug, nodeId, { member_id: memberId, access })
      .then(() => wikiService.access(workspaceSlug, nodeId))
      .then((items) => {
        setMembers(items);
        return undefined;
      })
      .catch(() => setMessage(t("workspace_wiki.forbidden")));
  };

  const saveSettings = (data: { owned_by?: string; critical_signers?: string[] }) => {
    if (!nodeId || saving) return;
    setMessage("");
    setSaving(true);
    void wikiService
      .update(workspaceSlug, nodeId, data)
      .then(onChanged)
      .then(onClose)
      .catch(() => setMessage(t("workspace_wiki.forbidden")))
      .finally(() => setSaving(false));
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent size="md" aria-label={t("workspace_wiki.permissions")}>
        <DialogCloseGroup>
          <IconButton
            variant="ghost"
            size="xs"
            aria-label={t("close")}
            icon={<Icon icon={CloseOutline} />}
            render={<DialogClose />}
          />
        </DialogCloseGroup>
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>{t("workspace_wiki.permissions")}</DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <DialogBody tabIndex={0}>
            <div className="flex flex-col gap-3">
              {node && <p className="truncate text-body-sm-medium text-primary">{node.name}</p>}
              {!loading && node?.can_transfer && (
                <div className="flex items-end gap-2">
                  <label className="flex flex-1 flex-col gap-1">
                    {t("workspace_wiki.transfer_creator")}
                    <select
                      value={creator}
                      onChange={(event) => setCreator(event.target.value)}
                      className="h-8 rounded-md border border-subtle bg-layer-1 px-2"
                    >
                      <option value="">{t("workspace_wiki.select_creator")}</option>
                      <option value={node.workspace_owner ?? ""}>{t("workspace_wiki.transfer_to_self")}</option>
                      {members.map((member) => (
                        <option key={member.id} value={member.id}>
                          {member.display_name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    variant="primary"
                    size="sm"
                    stretch="auto"
                    label={t("workspace_wiki.transfer_creator")}
                    disabled={saving || !creator || creator === node.owned_by}
                    onClick={() => saveSettings({ owned_by: creator })}
                  />
                </div>
              )}
              {!loading && node?.can_configure_critical && (
                <fieldset className="flex flex-col gap-2 rounded border border-subtle p-2">
                  <legend>{t("workspace_wiki.critical_signers")}</legend>
                  {members.map((member) => (
                    <label key={member.id} className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={signers.includes(member.id)}
                        onChange={(event) =>
                          setSigners(
                            event.target.checked ? [...signers, member.id] : signers.filter((id) => id !== member.id)
                          )
                        }
                      />
                      {member.display_name}
                    </label>
                  ))}
                  <Button
                    variant="primary"
                    size="sm"
                    stretch="auto"
                    label={t("workspace_wiki.save_signers")}
                    disabled={saving}
                    onClick={() =>
                      saveSettings({
                        critical_signers: signers.filter((id) => members.some((member) => member.id === id)),
                      })
                    }
                  />
                </fieldset>
              )}
              {loading && <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.loading")}</p>}
              {message && <p className="text-body-sm-regular text-danger-primary">{message}</p>}
              {!loading &&
                members.map((member) => (
                  <label key={member.id} className="flex items-center justify-between gap-3">
                    <span className="truncate text-body-sm-regular">{member.display_name || member.email}</span>
                    <select
                      value={
                        member.access_locked
                          ? "editable"
                          : member.explicit_access === "invisible" && member.can_set_invisible === false
                            ? "legacy-invisible"
                            : (member.explicit_access ?? "inherit")
                      }
                      disabled={member.access_locked}
                      className="h-8 rounded-md border border-subtle bg-layer-1 px-2 text-body-sm-regular disabled:cursor-not-allowed disabled:opacity-60"
                      onChange={(event) => changeAccess(member.id, event.target.value)}
                    >
                      {member.explicit_access === "invisible" && member.can_set_invisible === false && (
                        <option value="legacy-invisible" disabled hidden>
                          {t("workspace_wiki.access.invisible")}
                        </option>
                      )}
                      {ACCESS_OPTIONS.filter(
                        (option) => option.value !== "invisible" || member.can_set_invisible !== false
                      ).map((option) => (
                        <option key={option.value} value={option.value}>
                          {t(option.label)}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
            </div>
          </DialogBody>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
}

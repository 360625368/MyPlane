/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@makeplane/propel/components/dialog";
import { useTranslation } from "@plane/i18n";
import { WikiService } from "@/services/wiki.service";
import type { TWikiAuditPage } from "@/services/wiki.service";

const wikiService = new WikiService();

export function WikiAuditDialog({ workspaceSlug, onClose }: { workspaceSlug: string; onClose: () => void }) {
  const { t } = useTranslation();
  const [filters, setFilters] = useState(new URLSearchParams());
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<TWikiAuditPage>();
  const [delegate, setDelegate] = useState("");
  const [error, setError] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    setError(false);
    setResult(undefined);
    const query = new URLSearchParams(filters);
    query.set("page", String(page));
    void wikiService.audit(workspaceSlug, query).then(
      (data) => {
        if (active) {
          setResult(data);
          setDelegate(data.delegate_id ?? "");
        }
      },
      () => active && setError(true)
    );
    return () => {
      active = false;
    };
  }, [filters, page, workspaceSlug]);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent size="lg" aria-label={t("workspace_wiki.audit.title")}>
        <DialogHeader>
          <DialogTitle>{t("workspace_wiki.audit.title")}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const query = new URLSearchParams();
            new FormData(event.currentTarget).forEach((value, key) => {
              if (typeof value === "string" && value.trim()) query.set(key, value.trim());
            });
            setPage(1);
            setFilters(query);
          }}
        >
          <label>
            {t("workspace_wiki.audit.node")} <input className="rounded border border-subtle p-1" name="node_id" />
          </label>
          <label>
            {t("workspace_wiki.audit.from")} <input name="from_date" type="date" />
          </label>
          <label>
            {t("workspace_wiki.audit.to")} <input name="to_date" type="date" />
          </label>
          <button type="submit">{t("workspace_wiki.audit.filter")}</button>
        </form>
        {error && <p role="alert">{t("workspace_wiki.audit.error")}</p>}
        {result && (
          <>
            <form
              className="flex flex-wrap items-center gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                setSaving(true);
                setError(false);
                void wikiService
                  .setAuditDelegate(workspaceSlug, delegate.trim() || null)
                  .then(
                    () => setFilters(new URLSearchParams(filters)),
                    () => setError(true)
                  )
                  .finally(() => setSaving(false));
              }}
            >
              <label>
                {t("workspace_wiki.audit.delegate")}{" "}
                <input
                  className="rounded border border-subtle p-1"
                  value={delegate}
                  onChange={(event) => setDelegate(event.target.value)}
                />
              </label>
              <button type="submit" disabled={saving}>
                {t("workspace_wiki.audit.save")}
              </button>
            </form>
            <ul className="max-h-80 overflow-auto">
              {result.results.map((item) => (
                <li key={item.id} className="border-b border-subtle py-2 text-body-sm-regular">
                  <strong>{t(`workspace_wiki.audit.actions.${item.action}`)}</strong> · {item.node_name} ·{" "}
                  <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString()}</time>
                  <div className="break-all text-tertiary">
                    {item.node_id} · {item.actor_name || item.actor_id}
                  </div>
                </li>
              ))}
            </ul>
            {result.results.length === 0 && <p>{t("workspace_wiki.audit.empty")}</p>}
            <div className="flex gap-3">
              <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>
                {t("workspace_wiki.audit.previous")}
              </button>
              <button type="button" disabled={!result.next_page} onClick={() => setPage(page + 1)}>
                {t("workspace_wiki.audit.next")}
              </button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

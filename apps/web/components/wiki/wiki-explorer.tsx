/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { WikiAuditDialog } from "@/components/wiki/wiki-audit-dialog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import type { MouseEvent } from "react";
import { Button } from "@makeplane/propel/components/button";
import {
  Dialog,
  DialogContent,
  DialogMain,
  DialogHeader,
  DialogHeading,
  DialogTitle,
  DialogBody,
} from "@makeplane/propel/components/dialog";
import { useWikiFileNavigation } from "@/components/wiki/use-wiki-file-navigation";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { ListItem, ListItemLabel } from "@makeplane/propel/components/list";
import { Tab, Tabs, TabsList } from "@makeplane/propel/components/tabs";
import { ListItemLink } from "@makeplane/propel/elements/list";
import {
  ArrowCollapseOutline,
  ArrowExpandOutline,
  ChevronDownOutline,
  DeleteOutline,
  FileOutline,
  FolderOutline,
  RestoreOutline,
  ShowOutline,
} from "@makeplane/propel/icons";
import { Logo } from "@plane/blocks/emoji-icon-picker";
import { setToast } from "@plane/blocks/toast";
import { useTranslation } from "@plane/i18n";
import type { TTranslationKeys } from "@plane/i18n";
import type { JSONContent } from "@plane/types";
import { cn } from "@plane/utils";
import { DocumentEditor } from "@/components/editor/document/editor";
import { PageHead } from "@/components/core/page-title";
import { WikiCommentsDialog } from "@/components/wiki/wiki-comments-dialog";
import { WikiDraggableRow } from "@/components/wiki/wiki-draggable-row";
import { WikiDocument } from "@/components/wiki/wiki-document";
import { useWikiHeaderActions } from "@/components/wiki/wiki-header-actions";
import { WikiNodeMenu } from "@/components/wiki/wiki-node-menu";
import { WikiPermissionsDialog } from "@/components/wiki/wiki-permissions-dialog";
import { WikiLogoControl, wikiLogo } from "@/components/wiki/wiki-logo";
import type { TWikiNode, TWikiNodeType, TWikiTrashNode } from "@/services/wiki.service";
import { WikiService } from "@/services/wiki.service";

const wikiService = new WikiService();

type Props = {
  workspaceSlug: string;
  nodeId?: string;
};

type TWikiExplorerTab = "wiki" | "trash" | "archive" | "recent";

const ERROR_KEYS: Record<string, TTranslationKeys> = {
  folder_has_critical_files: "workspace_wiki.folder_has_critical_files",
  folder_has_active_nodes: "workspace_wiki.permanent_delete_active_nodes",
  folder_has_other_creators: "workspace_wiki.delete_blocked",
  invalid_parent: "workspace_wiki.invalid_parent",
  cannot_elevate: "workspace_wiki.cannot_elevate",
  forbidden: "workspace_wiki.forbidden",
  parent_deleted: "workspace_wiki.parent_deleted",
  not_found: "workspace_wiki.not_found",
  locked: "workspace_wiki.locked",
  archived: "workspace_wiki.archived_banner",
};

function errorMessage(error: unknown, t: (key: TTranslationKeys) => string) {
  const code = error && typeof error === "object" && "error" in error ? String(error.error) : "";
  const key = ERROR_KEYS[code];
  return key ? t(key) : t("workspace_wiki.not_found");
}

function descendantIds(nodeId: string, nodes: TWikiNode[]) {
  const children = new Map<string, string[]>();
  nodes.forEach((node) => {
    if (!node.parent_id) return;
    const list = children.get(node.parent_id) ?? [];
    list.push(node.id);
    children.set(node.parent_id, list);
  });
  const pending = [...(children.get(nodeId) ?? [])];
  const found = new Set<string>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (!current || found.has(current)) continue;
    found.add(current);
    pending.push(...(children.get(current) ?? []));
  }
  return found;
}

export function WikiHeader() {
  const { t } = useTranslation();
  const actions = useWikiHeaderActions();
  return (
    <div className="flex w-full items-center justify-between gap-2">
      <span className="text-body-sm-medium">{t("sidebar.wiki")}</span>
      {actions}
    </div>
  );
}

function nodeGlyph(node: TWikiNode) {
  const logo = wikiLogo(node.logo_props);
  if (logo) return <Logo logo={logo} size={16} type="lucide" />;
  return <Icon icon={node.node_type === "folder" ? FolderOutline : FileOutline} size="inherit" tint="secondary" />;
}

export function WikiExplorer({ workspaceSlug, nodeId }: Props) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const fileNavigation = useWikiFileNavigation(workspaceSlug, nodeId, navigate);
  const openNode = (event: MouseEvent, node: TWikiNode) => {
    if (
      node.node_type !== "file" ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    void fileNavigation.openFile(node);
  };
  const [searchParams, setSearchParams] = useSearchParams();
  const [commentsNode, setCommentsNode] = useState<TWikiNode | null>(null);
  const commentId = searchParams.get("comment");
  const [moving, setMoving] = useState(false);
  const moveInFlight = useRef(false);
  const [nodes, setNodes] = useState<TWikiNode[]>([]);
  const [trashPreview, setTrashPreview] = useState<
    (Awaited<ReturnType<WikiService["previewTrash"]>> & { id: string }) | null
  >(null);
  const [trash, setTrash] = useState<TWikiTrashNode[]>([]);
  const [explorerTab, setExplorerTab] = useState<TWikiExplorerTab>("wiki");
  const [showAudit, setShowAudit] = useState(false);
  const [showTrash, setShowTrash] = useState(false);
  const [showArchive, setShowArchive] = useState(false);
  const [archivedNodes, setArchivedNodes] = useState<TWikiNode[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<TWikiNode[] | null>(null);
  const [directNode, setDirectNode] = useState<TWikiNode | null>(null);
  const [permissionsNode, setPermissionsNode] = useState<TWikiNode | null>(null);
  const [permissionsRevision, setPermissionsRevision] = useState(0);
  const [missing, setMissing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState("");
  const [draftName, setDraftName] = useState("");
  const [rename, setRename] = useState("");
  const [moveTarget, setMoveTarget] = useState("");
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());

  const nodesById = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);
  const root = nodes.find((node) => node.is_root);
  const selected = nodeId ? (nodesById.get(nodeId) ?? (directNode?.id === nodeId ? directNode : undefined)) : root;

  const load = useCallback(async () => {
    setLoading(true);
    setMessage("");
    try {
      const nextNodes = await wikiService.list(workspaceSlug);
      setNodes(nextNodes);
      setMissing(false);
      if (nodeId && !nextNodes.some((node) => node.id === nodeId)) {
        try {
          setDirectNode(await wikiService.retrieve(workspaceSlug, nodeId));
          setMissing(false);
        } catch {
          setDirectNode(null);
          setMissing(true);
        }
      } else setDirectNode(null);
    } catch {
      setNodes([]);
      setMissing(true);
    } finally {
      setLoading(false);
    }
  }, [nodeId, workspaceSlug]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    setRename(selected?.name ?? "");
    setMoveTarget("");
  }, [selected?.id, selected?.name]);

  useEffect(() => {
    setExpandedIds(new Set());
  }, [workspaceSlug]);

  const childrenOf = useCallback(
    (parentId: string) =>
      nodes
        .filter((node) => {
          if (node.is_root) return false;
          const parent = nodesById.get(node.parent_id ?? "");
          const anchor = parent ? node.parent_id : root?.id;
          return anchor === parentId;
        })
        .sort((left, right) => left.sort_order - right.sort_order || left.name.localeCompare(right.name)),
    [nodes, nodesById, root?.id]
  );

  const run = async (action: () => Promise<void>) => {
    setMessage("");
    try {
      await action();
      await load();
    } catch (error) {
      setMessage(errorMessage(error, t));
    }
  };

  const createNode = (nodeType: TWikiNodeType) => {
    const parent = selected?.node_type === "folder" && selected.can_create_child ? selected : undefined;
    if (!parent || !draftName.trim()) return;
    void run(async () => {
      await wikiService.create(workspaceSlug, { parent_id: parent.id, name: draftName.trim(), node_type: nodeType });
      setDraftName("");
    });
  };

  const openTrash = async () => {
    setExplorerTab("trash");
    setShowTrash(true);
    setShowArchive(false);
    setSearchResults(null);
    try {
      setTrash(await wikiService.trash(workspaceSlug));
    } catch (error) {
      setMessage(errorMessage(error, t));
    }
  };

  const toggleFolder = (id: string, open: boolean) => {
    setExpandedIds((current) => {
      const next = new Set(current);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const permanentlyDeleteNode = (node: TWikiTrashNode) => {
    if (!window.confirm(t("workspace_wiki.permanent_delete_confirmation", { name: node.name }))) return;
    void run(async () => {
      await wikiService.permanentlyDelete(workspaceSlug, node.id);
      setTrash(await wikiService.trash(workspaceSlug));
    });
  };

  const deleteNode = (node: TWikiNode) => {
    if (!window.confirm(t(node.is_critical ? "workspace_wiki.request_delete" : "workspace_wiki.delete"))) return;
    void run(async () => {
      const result = await wikiService.remove(workspaceSlug, node.id);
      if (result?.change_id) {
        setToast({ type: "success", title: t("workspace_wiki.delete_requested") });
        return;
      }
      if (selected?.id === node.id) {
        navigate(node.parent_id ? `/${workspaceSlug}/wiki/${node.parent_id}` : `/${workspaceSlug}/wiki`);
      }
    });
  };

  const requestPermissions = (node: TWikiNode) => {
    setPermissionsNode(node);
  };

  const dropNode = async (id: string, data: { parent_id: string; sort_order: number }) => {
    if (moveInFlight.current) return;
    moveInFlight.current = true;
    setMoving(true);
    try {
      await run(async () => {
        await wikiService.update(workspaceSlug, id, data);
        toggleFolder(data.parent_id, true);
      });
    } finally {
      moveInFlight.current = false;
      setMoving(false);
    }
  };

  const renderNode = (node: TWikiNode) => {
    const isSelected = selected?.id === node.id;
    const href = `/${workspaceSlug}/wiki/${node.id}`;
    const menu = (
      <WikiNodeMenu
        node={node}
        revealed={isSelected}
        hoverGroup={node.node_type === "folder" ? "wiki-node" : "list-item"}
        onPermissions={() => requestPermissions(node)}
        onComments={() => setCommentsNode(node)}
        onDelete={() => deleteNode(node)}
      />
    );
    if (node.node_type === "folder") {
      const children = childrenOf(node.id);
      const open = expandedIds.has(node.id);
      return (
        <div key={node.id}>
          <WikiDraggableRow
            node={node}
            nodes={nodes}
            workspaceSlug={workspaceSlug}
            busy={moving}
            onMove={dropNode}
            onExpand={() => toggleFolder(node.id, true)}
          >
            <div
              className={cn(
                "group/wiki-node grid h-8 grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-x-1 rounded-lg px-2 [--node-size:var(--control-glyph-lg)] hover:bg-layer-transparent-hover",
                isSelected && "bg-layer-transparent-selected text-primary"
              )}
            >
              <Link
                to={href}
                draggable={false}
                className={cn(
                  "flex min-w-0 items-center gap-2 text-body-xs-semibold text-tertiary",
                  isSelected && "text-primary"
                )}
              >
                {nodeGlyph(node)}
                <span className="truncate">{node.name}</span>
              </Link>
              {menu}
              <button
                type="button"
                className="flex size-4 items-center justify-center text-tertiary"
                aria-expanded={open}
                aria-label={node.name}
                onClick={() => toggleFolder(node.id, !open)}
              >
                <Icon
                  icon={<ChevronDownOutline className={cn("transition-transform", !open && "-rotate-90")} />}
                  size="inherit"
                  tint="secondary"
                />
              </button>
            </div>
          </WikiDraggableRow>
          {open && children.length > 0 && <div className="flex flex-col gap-px ps-4">{children.map(renderNode)}</div>}
        </div>
      );
    }

    return (
      <WikiDraggableRow
        key={node.id}
        node={node}
        nodes={nodes}
        workspaceSlug={workspaceSlug}
        busy={moving}
        onMove={dropNode}
      >
        <ListItem density="comfortable">
          <ListItemLink
            href={href}
            render={<Link to={href} draggable={false} onClick={(event) => openNode(event, node)} />}
            aria-current={isSelected ? "page" : undefined}
          >
            {nodeGlyph(node)}
            <ListItemLabel>{node.name}</ListItemLabel>
          </ListItemLink>
          {menu}
        </ListItem>
      </WikiDraggableRow>
    );
  };

  const destinations = selected
    ? nodes.filter(
        (node) =>
          node.node_type === "folder" &&
          node.can_create_child &&
          node.id !== selected.id &&
          !descendantIds(selected.id, nodes).has(node.id)
      )
    : [];

  const discussionNode = commentsNode ?? (commentId && selected?.node_type === "file" ? selected : null);

  return (
    <>
      <Dialog
        open={moving || fileNavigation.loadingName !== null}
        onOpenChange={(open) => {
          if (!open && !moving) fileNavigation.cancel();
        }}
      >
        <DialogContent size="sm" aria-label={t("workspace_wiki.loading")}>
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{t("workspace_wiki.loading")}</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <DialogBody>
              <div className="flex items-center gap-3 py-4" role="status" aria-busy={moving}>
                <span
                  className="size-5 animate-spin rounded-full border-2 border-subtle border-t-accent-strong"
                  aria-hidden="true"
                />
                <span className="truncate">{moving ? t("workspace_wiki.move") : fileNavigation.loadingName}</span>
              </div>
              {!moving && (
                <div className="flex justify-end">
                  <Button
                    stretch="auto"
                    variant="secondary"
                    size="sm"
                    label={t("common.cancel")}
                    onClick={fileNavigation.cancel}
                  />
                </div>
              )}
            </DialogBody>
          </DialogMain>
        </DialogContent>
      </Dialog>
      {fileNavigation.failed && (
        <p role="alert" className="px-4 py-2 text-danger-primary">
          {t("workspace_wiki.not_found")}
        </p>
      )}
      {discussionNode && (
        <WikiCommentsDialog
          key={`${workspaceSlug}/${discussionNode.id}`}
          workspaceSlug={workspaceSlug}
          nodeId={discussionNode.id}
          nodeName={discussionNode.name}
          targetId={discussionNode.id === nodeId ? commentId : null}
          onClose={() => {
            setCommentsNode(null);
            if (commentId) {
              const next = new URLSearchParams(searchParams);
              next.delete("comment");
              setSearchParams(next, { replace: true });
            }
          }}
        />
      )}
      <WikiPermissionsDialog
        workspaceSlug={workspaceSlug}
        nodeId={permissionsNode?.id ?? null}
        node={permissionsNode}
        onChanged={async () => {
          await load();
          if (permissionsNode?.id === selected?.id) setPermissionsRevision((revision) => revision + 1);
        }}
        open={permissionsNode !== null}
        onClose={() => setPermissionsNode(null)}
      />
      {showAudit && <WikiAuditDialog workspaceSlug={workspaceSlug} onClose={() => setShowAudit(false)} />}
      {trashPreview && (
        <Dialog open onOpenChange={(open) => !open && setTrashPreview(null)}>
          <DialogContent size="lg" aria-label={trashPreview.name}>
            <DialogMain>
              <DialogHeader>
                <DialogHeading>
                  <DialogTitle>{trashPreview.name}</DialogTitle>
                </DialogHeading>
              </DialogHeader>
              <DialogBody tabIndex={0}>
                <DocumentEditor
                  id={trashPreview.id}
                  editable={false}
                  workspaceId={trashPreview.workspace_id}
                  workspaceSlug={workspaceSlug}
                  value={
                    Object.keys(trashPreview.description_json ?? {}).length > 0
                      ? (trashPreview.description_json as JSONContent)
                      : trashPreview.description_html
                  }
                />
                <Button
                  size="sm"
                  variant="secondary"
                  stretch="auto"
                  label={t("close")}
                  onClick={() => setTrashPreview(null)}
                />
              </DialogBody>
            </DialogMain>
          </DialogContent>
        </Dialog>
      )}
      <PageHead title={t("sidebar.wiki")} />
      <div className="flex h-full min-h-0 w-full">
        <aside className="flex w-72 shrink-0 flex-col gap-2 overflow-y-auto border-r border-subtle p-3">
          <Tabs
            variant="underline"
            value={explorerTab}
            onValueChange={(value) => {
              const next = value as TWikiExplorerTab;
              if (next === "wiki") {
                setExplorerTab("wiki");
                setShowTrash(false);
                setShowArchive(false);
                setSearchResults(null);
                return;
              }
              if (next === "trash") {
                void openTrash();
                return;
              }
              if (next === "archive") {
                setExplorerTab("archive");
                void wikiService.list(workspaceSlug, true).then((items) => {
                  setArchivedNodes(items);
                  setShowArchive(true);
                  setShowTrash(false);
                  setSearchResults(null);
                  return undefined;
                });
                return;
              }
              setExplorerTab("recent");
              void wikiService.recent(workspaceSlug).then((items) => {
                setShowArchive(false);
                setShowTrash(false);
                setSearchResults(items);
                return undefined;
              });
            }}
          >
            <TabsList aria-label={t("sidebar.wiki")}>
              <Tab value="wiki" label={t("sidebar.wiki")} />
              <Tab value="trash" label={t("workspace_wiki.trash")} />
              <Tab value="archive" label={t("workspace_wiki.archive")} />
              <Tab value="recent" label={t("workspace_wiki.recent")} />
            </TabsList>
          </Tabs>
          {root?.workspace_owner && (
            <button type="button" onClick={() => setShowAudit(true)} className="text-body-sm-medium">
              {t("workspace_wiki.audit.title")}
            </button>
          )}
          <div className="flex items-center gap-1">
            <form
              className="min-w-0 flex-1"
              onSubmit={(event) => {
                event.preventDefault();
                void wikiService.search(workspaceSlug, searchQuery).then((items) => {
                  setExplorerTab("wiki");
                  setSearchResults(items);
                  setShowTrash(false);
                  setShowArchive(false);
                  return undefined;
                });
              }}
            >
              <input
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder={t("workspace_wiki.search_placeholder")}
                className="h-8 w-full rounded-md border border-subtle bg-layer-1 px-2 text-body-sm-regular"
              />
            </form>
            {!showTrash && !showArchive && (
              <div className="flex shrink-0 items-center gap-1">
                <IconButton
                  variant="ghost"
                  size="sm"
                  aria-label={t("workspace_wiki.collapse_all")}
                  showTooltip
                  icon={<Icon icon={ArrowCollapseOutline} />}
                  onClick={() => setExpandedIds(new Set())}
                />
                <IconButton
                  variant="ghost"
                  size="sm"
                  aria-label={t("workspace_wiki.expand_all")}
                  showTooltip
                  icon={<Icon icon={ArrowExpandOutline} />}
                  onClick={() =>
                    setExpandedIds(new Set(nodes.filter((node) => node.node_type === "folder").map((node) => node.id)))
                  }
                />
              </div>
            )}
          </div>
          {searchResults && (
            <div className="flex flex-col gap-1">
              {searchResults.length === 0 && (
                <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.no_results")}</p>
              )}
              {searchResults.map((node) => (
                <Link
                  key={node.id}
                  to={`/${workspaceSlug}/wiki/${node.id}`}
                  onClick={(event) => openNode(event, node)}
                  className="truncate text-body-sm-regular"
                >
                  {node.name}
                </Link>
              ))}
            </div>
          )}
          {showArchive ? (
            <div className="flex flex-col gap-2">
              {archivedNodes.map((node) => (
                <div key={node.id} className="flex items-center justify-between gap-2">
                  <Link
                    to={`/${workspaceSlug}/wiki/${node.id}`}
                    onClick={(event) => openNode(event, node)}
                    className="truncate text-body-sm-regular"
                  >
                    {node.name}
                  </Link>
                  {(node.can_archive ?? node.is_creator) && (
                    <button
                      type="button"
                      className="text-caption-sm-medium"
                      onClick={() =>
                        void wikiService.updateState(workspaceSlug, node.id, { archived: false }).then(() => load())
                      }
                    >
                      {t("workspace_wiki.unarchive")}
                    </button>
                  )}
                </div>
              ))}
            </div>
          ) : showTrash ? (
            trash.length === 0 ? (
              <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-subtle px-3 py-6 text-center">
                <span className="grid size-9 place-items-center rounded-lg bg-layer-1" aria-hidden>
                  <Icon icon={DeleteOutline} tint="secondary" />
                </span>
                <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.no_trash")}</p>
              </div>
            ) : (
              <ul className="flex flex-col gap-1">
                {trash.map((node) => (
                  <li
                    key={node.id}
                    className="flex min-w-0 items-center gap-2 rounded-lg border border-subtle bg-layer-1 p-1.5 hover:bg-layer-1-hover"
                  >
                    <span
                      className="grid size-7 shrink-0 place-items-center rounded-md border border-subtle"
                      aria-hidden
                    >
                      <Icon icon={node.node_type === "folder" ? FolderOutline : FileOutline} tint="secondary" />
                    </span>
                    <span className="min-w-0 flex-1 truncate text-body-sm-medium" title={node.name}>
                      {node.name}
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      {node.can_preview && (
                        <IconButton
                          variant="ghost"
                          size="sm"
                          aria-label={t("workspace_wiki.preview_trash")}
                          showTooltip
                          icon={<Icon icon={ShowOutline} />}
                          onClick={() => {
                            void wikiService
                              .previewTrash(workspaceSlug, node.id)
                              .then((preview) => setTrashPreview({ ...preview, id: node.id }))
                              .catch((error) => setMessage(errorMessage(error, t)));
                          }}
                        />
                      )}
                      <IconButton
                        variant="ghost"
                        size="sm"
                        aria-label={t("workspace_wiki.restore")}
                        showTooltip
                        icon={<Icon icon={RestoreOutline} />}
                        onClick={() =>
                          void run(async () => {
                            await wikiService.restore(workspaceSlug, node.id);
                            setTrash(await wikiService.trash(workspaceSlug));
                          })
                        }
                      />
                      {node.can_preview && (
                        <IconButton
                          variant="ghost"
                          size="sm"
                          aria-label={t("workspace_wiki.permanent_delete")}
                          showTooltip
                          icon={<Icon icon={DeleteOutline} tint="danger" />}
                          onClick={() => permanentlyDeleteNode(node)}
                        />
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )
          ) : (
            root && <div className="flex flex-col gap-px">{childrenOf(root.id).map(renderNode)}</div>
          )}
        </aside>
        <section
          className={`flex min-h-0 min-w-0 flex-1 flex-col ${
            selected && !missing && selected.node_type === "file" ? "overflow-hidden" : "gap-4 overflow-y-auto p-6"
          }`}
        >
          {loading && <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.loading")}</p>}
          {!loading && (missing || !selected) && (
            <p className="text-body-sm-regular">{t("workspace_wiki.not_found")}</p>
          )}
          {selected && !missing && selected.node_type === "file" && (
            <WikiDocument
              workspaceSlug={workspaceSlug}
              nodeId={selected.id}
              onChanged={load}
              permissionsRevision={permissionsRevision}
              onDeleted={async () => {
                await load();
                navigate(`/${workspaceSlug}/wiki`);
              }}
              initialNode={
                fileNavigation.loaded?.workspace === workspaceSlug && fileNavigation.loaded.node.id === selected.id
                  ? fileNavigation.loaded.node
                  : undefined
              }
            />
          )}
          {selected && !missing && selected.node_type !== "file" && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                {selected.is_creator && !selected.is_root && (
                  <WikiLogoControl
                    logo={selected.logo_props}
                    editable
                    onChange={(logo_props) => {
                      void run(() =>
                        wikiService.update(workspaceSlug, selected.id, { logo_props }).then(() => undefined)
                      );
                    }}
                  />
                )}
                <h1 className="text-heading-sm-medium">{selected.name}</h1>
                <span className="text-caption-sm-medium text-tertiary">
                  {selected.node_type === "folder" ? t("workspace_wiki.folder") : t("workspace_wiki.file")}
                </span>
              </div>
              {selected.archived_at && (
                <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.archived_banner")}</p>
              )}
              {selected.node_type === "folder" && selected.is_creator && !selected.is_root && (
                <button
                  type="button"
                  className="w-fit text-caption-sm-medium"
                  onClick={() =>
                    void run(() =>
                      wikiService
                        .updateState(workspaceSlug, selected.id, { archived: !selected.archived_at })
                        .then(() => undefined)
                    )
                  }
                >
                  {selected.archived_at ? t("workspace_wiki.unarchive") : t("workspace_wiki.archive")}
                </button>
              )}
              {selected.can_create_child && (
                <form
                  className="flex flex-wrap items-center gap-2"
                  onSubmit={(event) => {
                    event.preventDefault();
                    createNode("folder");
                  }}
                >
                  <input
                    value={draftName}
                    onChange={(event) => setDraftName(event.target.value)}
                    placeholder={t("workspace_wiki.name_placeholder")}
                    maxLength={255}
                    className="h-8 rounded-md border border-subtle bg-layer-1 px-2 text-body-sm-regular"
                  />
                  <button
                    type="submit"
                    className="rounded-md bg-accent-primary px-2 py-1 text-caption-sm-medium text-on-color"
                  >
                    {t("workspace_wiki.new_folder")}
                  </button>
                  <button
                    type="button"
                    className="rounded-md border border-subtle px-2 py-1 text-caption-sm-medium"
                    onClick={() => createNode("file")}
                  >
                    {t("workspace_wiki.new_file")}
                  </button>
                </form>
              )}
              {selected.can_rename && (
                <form
                  className="flex items-center gap-2"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (!rename.trim()) return;
                    void run(() =>
                      wikiService.update(workspaceSlug, selected.id, { name: rename.trim() }).then(() => undefined)
                    );
                  }}
                >
                  <input
                    value={rename}
                    onChange={(event) => setRename(event.target.value)}
                    maxLength={255}
                    className="h-8 rounded-md border border-subtle bg-layer-1 px-2 text-body-sm-regular"
                  />
                  <button type="submit" className="text-caption-sm-medium">
                    {t("workspace_wiki.rename")}
                  </button>
                </form>
              )}
              {selected.can_move && (
                <form
                  className="flex items-center gap-2"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (!moveTarget) return;
                    void run(() =>
                      wikiService.update(workspaceSlug, selected.id, { parent_id: moveTarget }).then(() => undefined)
                    );
                  }}
                >
                  <select
                    value={moveTarget}
                    onChange={(event) => setMoveTarget(event.target.value)}
                    className="h-8 rounded-md border border-subtle bg-layer-1 px-2 text-body-sm-regular"
                  >
                    <option value="">{t("workspace_wiki.move_destination")}</option>
                    {destinations.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name}
                      </option>
                    ))}
                  </select>
                  <button type="submit" className="text-caption-sm-medium">
                    {t("workspace_wiki.move")}
                  </button>
                </form>
              )}
              {selected.is_root && (
                <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.root_permissions")}</p>
              )}
              {selected.node_type === "folder" && childrenOf(selected.id).length === 0 && (
                <p className="text-body-sm-regular text-tertiary">{t("workspace_wiki.empty")}</p>
              )}
            </>
          )}
          {message && <p className="text-body-sm-regular text-danger-primary">{message}</p>}
        </section>
      </div>
    </>
  );
}

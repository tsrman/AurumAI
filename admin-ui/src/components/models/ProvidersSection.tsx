"use client";

import { useState } from "react";
import { Plug, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { Badge, Button, ConfirmDialog, Field, Toggle } from "@/components/primitives";
import {
  EmptyState,
  Modal,
  Notice,
  RowAction,
  RowActions,
  Section,
  Table,
  Td,
  Th,
  Tr,
} from "@/components/ui";
import {
  useCheckLlmProvider,
  useCreateLlmProvider,
  useDeleteLlmProvider,
  useLlmProviders,
  useUpdateLlmProvider,
} from "@/hooks/useAdminModels";
import { useErrorMessage } from "@/lib/errors";
import type { LlmProvider } from "@/lib/api";

const SLUG = /^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$/;

function slugOf(name: string) {
  return name
    .toLocaleLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
}

/** Providers an administrator adds next to the environment's gateway (OpenAI-compatible APIs). */
export function ProvidersSection({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("models.providers");
  const errorMessage = useErrorMessage();
  const providers = useLlmProviders();
  const update = useUpdateLlmProvider();
  const check = useCheckLlmProvider();
  const remove = useDeleteLlmProvider();
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<LlmProvider | null>(null);
  const [checked, setChecked] = useState<Record<string, string>>({});

  const rows = providers.data?.data ?? [];

  async function runCheck(provider: LlmProvider) {
    setChecked((current) => ({ ...current, [provider.id]: t("checking") }));
    try {
      const result = await check.mutateAsync(provider.id);
      const { status, models } = result.data;
      setChecked((current) => ({
        ...current,
        [provider.id]: status === "available" ? t("checkOk", { count: models }) : t("checkFailed"),
      }));
    } catch (error) {
      setChecked((current) => ({ ...current, [provider.id]: errorMessage(error) }));
    }
  }

  return (
    <Section
      title={t("title")}
      description={t("hint")}
      actions={
        canWrite ? (
          <Button type="button" onClick={() => setAdding(true)}>
            <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
            {t("add")}
          </Button>
        ) : null
      }
    >
      {providers.error ? <Notice tone="error">{errorMessage(providers.error)}</Notice> : null}
      {rows.length === 0 && !providers.isLoading ? (
        <EmptyState icon={<Plug className="h-8 w-8" aria-hidden="true" />} title={t("empty")} />
      ) : (
        <Table label={t("title")} className="shadow-none">
          <thead>
            <tr>
              <Th>{t("columns.name")}</Th>
              <Th>{t("columns.address")}</Th>
              <Th>{t("columns.key")}</Th>
              <Th>{t("columns.enabled")}</Th>
              <Th className="text-right">{t("columns.actions")}</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((provider) => (
              <Tr key={provider.id}>
                <Td>
                  <span className="text-sm text-aurum-text">{provider.name}</span>
                  <span className="ml-2 font-mono text-xs text-aurum-text-3">{provider.slug}/</span>
                </Td>
                <Td>
                  <span className="font-mono text-xs text-aurum-text-2">{provider.baseUrl}</span>
                  {checked[provider.id] ? (
                    <span role="status" className="ml-2 text-xs text-aurum-text-3">
                      {checked[provider.id]}
                    </span>
                  ) : null}
                </Td>
                <Td>
                  <Badge color={provider.hasApiKey ? "green" : "amber"}>
                    {provider.hasApiKey ? t("keySet") : t("keyNone")}
                  </Badge>
                </Td>
                <Td>
                  <Toggle
                    checked={provider.enabled}
                    disabled={!canWrite || update.isPending}
                    aria-label={t("enabledAria", { name: provider.name })}
                    onChange={(enabled) => update.mutate({ id: provider.id, changes: { enabled } })}
                  />
                </Td>
                <Td className="text-right">
                  <RowActions>
                    <RowAction
                      icon={<RefreshCw className="h-4 w-4" aria-hidden="true" />}
                      label={t("check")}
                      ariaLabel={t("checkAria", { name: provider.name })}
                      onClick={() => void runCheck(provider)}
                    />
                    {canWrite ? (
                      <RowAction
                        icon={<Trash2 className="h-4 w-4" aria-hidden="true" />}
                        label={t("remove")}
                        ariaLabel={t("removeAria", { name: provider.name })}
                        tone="danger"
                        onClick={() => setRemoving(provider)}
                      />
                    ) : null}
                  </RowActions>
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      <AddProviderDialog open={adding} onClose={() => setAdding(false)} />
      <ConfirmDialog
        open={removing !== null}
        title={t("removeTitle", { name: removing?.name ?? "" })}
        description={t("removeBody")}
        confirmLabel={t("remove")}
        destructive
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) remove.mutate(removing.id);
          setRemoving(null);
        }}
      />
    </Section>
  );
}

function AddProviderDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const t = useTranslations("models.providers");
  const errorMessage = useErrorMessage();
  const create = useCreateLlmProvider();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");

  const effectiveSlug = slugEdited ? slug : slugOf(name);
  const valid = name.trim() !== "" && SLUG.test(effectiveSlug) && baseUrl.trim() !== "";

  function close() {
    setName("");
    setSlug("");
    setSlugEdited(false);
    setBaseUrl("");
    setApiKey("");
    create.reset();
    onClose();
  }

  return (
    <Modal
      open={open}
      size="md"
      title={t("addTitle")}
      description={t("addHint")}
      onClose={close}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={close}>
            {t("cancel")}
          </Button>
          <Button
            type="button"
            disabled={!valid || create.isPending}
            onClick={() =>
              create.mutate(
                { slug: effectiveSlug, name: name.trim(), baseUrl: baseUrl.trim(), apiKey: apiKey || null },
                { onSuccess: close },
              )
            }
          >
            {t("save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {create.error ? <Notice tone="error">{errorMessage(create.error)}</Notice> : null}
        <Field label={t("fields.name")} value={name} onChange={(event) => setName(event.target.value)} />
        <Field
          label={t("fields.slug")}
          value={effectiveSlug}
          onChange={(event) => {
            setSlug(event.target.value);
            setSlugEdited(true);
          }}
        />
        <p className="-mt-2 text-xs text-aurum-text-3">{t("slugHint", { slug: effectiveSlug || "slug" })}</p>
        <Field
          label={t("fields.baseUrl")}
          value={baseUrl}
          placeholder="https://api.example.com/v1"
          onChange={(event) => setBaseUrl(event.target.value)}
        />
        <Field
          label={t("fields.apiKey")}
          type="password"
          autoComplete="off"
          value={apiKey}
          onChange={(event) => setApiKey(event.target.value)}
        />
        <p className="-mt-2 text-xs text-aurum-text-3">{t("keyHint")}</p>
      </div>
    </Modal>
  );
}

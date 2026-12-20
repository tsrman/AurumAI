"use client";

import { useMemo, useState } from "react";
import { Cpu, KeyRound, Settings2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { Badge, Button, Slider, Toggle } from "@/components/primitives";
import { AccessDialog, type AccessTarget } from "@/components/authorization/AccessDialog";
import { ModelSettingsDialog } from "@/components/models/ModelSettingsDialog";
import { ProvidersSection } from "@/components/models/ProvidersSection";
import {
  AdminGate,
  EmptyState,
  Notice,
  PageBody,
  PageHeader,
  RowAction,
  SearchInput,
  Section,
  SettingRow,
  Table,
  Td,
  Th,
  Tr,
  controlClass,
} from "@/components/ui";
import {
  useAdminModels,
  useOrganizationHermesSettings,
  useOrganizationImageModels,
  useUpdateOrganizationHermesSettings,
  useUpdateOrganizationImageModels,
  useUpdateModelSettings,
  useUpdateOrganizationModelSettings,
} from "@/hooks/useAdminModels";
import { useErrorMessage } from "@/lib/errors";
import type { AdminModelSettings, HermesEgressMode, HermesSandboxVariant } from "@/lib/api";

const DEFAULT_TEMPERATURE_IF_ENABLED = 0.7;

export default function AdminModelsPage() {
  const t = useTranslations("models");
  return (
    <>
      <PageHeader title={t("title")} description={t("subtitle")} />
      <AdminGate>{({ canWrite }) => <ModelsContent canWrite={canWrite} />}</AdminGate>
    </>
  );
}

function ModelsContent({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("models");
  const errorMessage = useErrorMessage();
  const models = useAdminModels();
  const [access, setAccess] = useState<AccessTarget | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  if (models.isLoading) return <p role="status" className="p-6 text-sm text-aurum-text-3">{t("loading")}</p>;
  if (models.error || !models.data) {
    return (
      <PageBody>
        <Notice tone="error">{models.error ? errorMessage(models.error) : t("loadFailed")}</Notice>
      </PageBody>
    );
  }
  const settings = models.data.data;
  const openAccess = (id: string) => setAccess({ resourceType: "model", resourceId: id, label: id });

  return (
    <PageBody>
      <GatewayNotice settings={settings} />
      <ProvidersSection canWrite={canWrite} />
      <DefaultsSection settings={settings} canWrite={canWrite} onGrantAccess={openAccess} />
      <ImageModelsSection canWrite={canWrite} />
      <HermesSection settings={settings} canWrite={canWrite} />
      <CatalogSection settings={settings} canWrite={canWrite} onAccess={openAccess} onEdit={setEditing} />
      <AccessDialog target={access} onClose={() => setAccess(null)} />
      <ModelSettingsDialog modelId={editing} onClose={() => setEditing(null)} />
    </PageBody>
  );
}

function GatewayNotice({ settings }: { settings: AdminModelSettings }) {
  const t = useTranslations("models");
  if (settings.gatewayStatus === "available") {
    return <Notice tone="success">{t("gateway.available")}</Notice>;
  }
  if (settings.gatewayStatus === "mock") {
    return <Notice tone="info" title={t("gateway.mock")}>{t("gatewayMockHint")}</Notice>;
  }
  return (
    <Notice tone="warning" title={t("gateway.unavailable")}>
      {t("gatewayUnavailableHint")}
    </Notice>
  );
}

function DefaultsSection({
  settings,
  canWrite,
  onGrantAccess,
}: {
  settings: AdminModelSettings;
  canWrite: boolean;
  onGrantAccess: (id: string) => void;
}) {
  const t = useTranslations("models");
  const errorMessage = useErrorMessage();
  const update = useUpdateOrganizationModelSettings();
  const savedDefault = settings.defaultModel;
  const savedValue = savedDefault ?? "";
  const savedTemperature = settings.defaultTemperature;
  // Drafts remember the saved value they were made against, so a refetch
  // that changes the saved value discards a stale draft.
  const [draft, setDraft] = useState<{ baseline: string; value: string } | null>(null);
  const [temperatureDraft, setTemperatureDraft] = useState<{
    baseline: number | null;
    value: number | null;
  } | null>(null);
  const selected = draft?.baseline === savedValue ? draft.value : savedValue;
  const selectedTemperature =
    temperatureDraft?.baseline === savedTemperature ? temperatureDraft.value : savedTemperature;

  const isStale = savedDefault !== null && !settings.models.some((model) => model.id === savedDefault);
  const changed = selected !== savedValue;
  const selectedDefault = selected || null;
  const selectedModel = settings.models.find((model) => model.id === selectedDefault);
  const requiresGrant = Boolean(selectedModel && !selectedModel.organizationReadable);
  const temperatureChanged = selectedTemperature !== savedTemperature;
  const unavailableSelection = settings.gatewayStatus === "unavailable" && selectedDefault !== null;
  const saveDisabled =
    !canWrite || (!changed && !temperatureChanged) || update.isPending || requiresGrant || unavailableSelection;

  return (
    <Section title={t("defaultsTitle")} description={t("grantsHint")}>
      <SettingRow label={t("defaultModel")} description={t("defaultModelHint")} htmlFor="organization-default-model">
        <select
          id="organization-default-model"
          value={selected}
          disabled={!canWrite}
          onChange={(event) => setDraft({ baseline: savedValue, value: event.target.value })}
          className={controlClass}
        >
          <option value="">{t("noDefault")}</option>
          {isStale ? (
            <option value={savedDefault ?? ""} disabled>
              {t("unavailable", { model: savedDefault ?? "" })}
            </option>
          ) : null}
          {settings.models.map((model) => (
            <option key={model.id} value={model.id}>
              {model.organizationReadable ? model.id : t("requiresAccess", { model: model.id })}
            </option>
          ))}
        </select>
        {savedDefault !== null && !settings.defaultAvailable ? (
          <p className="mt-2 text-xs text-c-amber-fg">{t("staleDefault")}</p>
        ) : null}
      </SettingRow>

      {requiresGrant && selectedModel ? (
        <Notice tone="warning" className="mb-4">
          <p>{t("grantAccessHint")}</p>
          <Button variant="secondary" className="mt-2" onClick={() => onGrantAccess(selectedModel.id)}>
            <KeyRound className="h-4 w-4" aria-hidden="true" />
            {t("grantAccess")}
          </Button>
        </Notice>
      ) : null}

      <SettingRow label={t("defaultTemperature")} description={t("temperatureHint")}>
        <div className="flex items-center gap-3">
          <Toggle
            aria-label={t("overrideTemperature")}
            checked={selectedTemperature !== null}
            disabled={!canWrite}
            onChange={(checked) =>
              setTemperatureDraft({
                baseline: savedTemperature,
                value: checked ? DEFAULT_TEMPERATURE_IF_ENABLED : null,
              })
            }
          />
          {selectedTemperature !== null ? (
            <>
              <Slider
                aria-label={t("defaultTemperature")}
                value={selectedTemperature}
                min={0}
                max={2}
                step={0.1}
                onChange={(value) => setTemperatureDraft({ baseline: savedTemperature, value })}
              />
              <span className="w-8 text-right text-sm tabular-nums text-aurum-text-2">
                {selectedTemperature.toFixed(1)}
              </span>
            </>
          ) : (
            <span className="text-xs text-aurum-text-3">{t("temperatureUnset")}</span>
          )}
        </div>
      </SettingRow>

      {update.isError ? <Notice tone="error" className="mt-4">{errorMessage(update.error)}</Notice> : null}

      {canWrite ? (
        <div className="mt-5 flex justify-end">
          <Button
            disabled={saveDisabled}
            onClick={() =>
              update.mutate(
                { defaultModel: selectedDefault, defaultTemperature: selectedTemperature },
                {
                  onSuccess: () => {
                    setDraft(null);
                    setTemperatureDraft(null);
                  },
                }
              )
            }
          >
            {update.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      ) : null}
    </Section>
  );
}

function ImageModelsSection({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("models.images");
  const errorMessage = useErrorMessage();
  const query = useOrganizationImageModels();
  const update = useUpdateOrganizationImageModels();
  const saved = query.data?.data;
  const savedVision = useMemo(() => saved?.visionModels ?? [], [saved?.visionModels]);
  const baseline = [saved?.generationModel ?? "", saved?.editModel ?? "", ...savedVision].join("\u0000");
  const [draft, setDraft] = useState<{
    baseline: string;
    generation: string;
    edit: string;
    vision: string[];
  } | null>(null);
  const current = draft?.baseline === baseline ? draft : null;
  const generation = current ? current.generation : (saved?.generationModel ?? "");
  const edit = current ? current.edit : (saved?.editModel ?? "");
  const vision = current ? current.vision : savedVision;
  const change = (next: { generation?: string; edit?: string; vision?: string[] }) =>
    setDraft({
      baseline,
      generation: next.generation ?? generation,
      edit: next.edit ?? edit,
      vision: next.vision ?? vision,
    });

  if (query.isLoading) return null;
  if (query.error || !saved) {
    return (
      <Section title={t("title")}>
        <Notice tone="error">{query.error ? errorMessage(query.error) : t("loadFailed")}</Notice>
      </Section>
    );
  }
  const visionChanged =
    vision.length !== savedVision.length || vision.some((model) => !savedVision.includes(model));
  const changed =
    generation !== (saved.generationModel ?? "") || edit !== (saved.editModel ?? "") || visionChanged;
  // Marked models the gateway no longer publishes stay listed so they can be cleared.
  const visionChoices = [...saved.chatModels, ...vision.filter((model) => !saved.chatModels.includes(model))];
  const options = (current: string) => (
    <>
      <option value="">{t("off")}</option>
      {current && !saved.models.includes(current) ? (
        <option value={current} disabled>{t("unavailable", { model: current })}</option>
      ) : null}
      {saved.models.map((model) => (
        <option key={model} value={model}>{model}</option>
      ))}
    </>
  );

  return (
    <Section title={t("title")} description={t("description")}>
      {!saved.enabled ? <Notice tone="warning" className="mb-4">{t("operatorOff")}</Notice> : null}
      <SettingRow label={t("generation")} description={t("generationHint")} htmlFor="image-generation-model">
        <select
          id="image-generation-model"
          value={generation}
          disabled={!canWrite}
          onChange={(event) => change({ generation: event.target.value })}
          className={controlClass}
        >
          {options(generation)}
        </select>
      </SettingRow>
      <SettingRow label={t("edit")} description={t("editHint")} htmlFor="image-edit-model">
        <select
          id="image-edit-model"
          value={edit}
          disabled={!canWrite}
          onChange={(event) => change({ edit: event.target.value })}
          className={controlClass}
        >
          {options(edit)}
        </select>
      </SettingRow>
      <SettingRow label={t("vision")} description={t("visionHint")}>
        {visionChoices.length === 0 ? (
          <p className="text-sm text-aurum-text-3">{t("noChatModels")}</p>
        ) : (
          <fieldset className="flex max-h-56 flex-col gap-2 overflow-y-auto" aria-label={t("vision")}>
            {visionChoices.map((model) => (
              <label key={model} className="flex items-center gap-2 text-sm text-aurum-text">
                <input
                  type="checkbox"
                  checked={vision.includes(model)}
                  disabled={!canWrite}
                  onChange={(event) =>
                    change({
                      vision: event.target.checked
                        ? [...vision, model]
                        : vision.filter((selected) => selected !== model),
                    })
                  }
                />
                <span className="font-mono text-xs">
                  {saved.chatModels.includes(model) ? model : t("unavailable", { model })}
                </span>
              </label>
            ))}
          </fieldset>
        )}
      </SettingRow>
      <p className="mt-4 text-xs leading-5 text-aurum-text-3">{t("capabilityHint")}</p>
      {update.isError ? <Notice tone="error" className="mt-4">{errorMessage(update.error)}</Notice> : null}
      {canWrite ? (
        <div className="mt-5 flex justify-end">
          <Button
            disabled={!changed || update.isPending}
            onClick={() =>
              update.mutate(
                { generationModel: generation || null, editModel: edit || null, visionModels: vision },
                { onSuccess: () => setDraft(null) }
              )
            }
          >
            {update.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      ) : null}
    </Section>
  );
}

const EGRESS_MODES: HermesEgressMode[] = ["none", "packages", "public"];

function HermesSection({ settings, canWrite }: { settings: AdminModelSettings; canWrite: boolean }) {
  const t = useTranslations("models.hermes");
  const errorMessage = useErrorMessage();
  const query = useOrganizationHermesSettings();
  const update = useUpdateOrganizationHermesSettings();
  const saved = query.data?.data;
  const baseline = `${saved?.model ?? ""}\u0000${saved?.egressMode ?? ""}\u0000${saved?.sandboxVariant ?? ""}`;
  const [draft, setDraft] = useState<{
    baseline: string;
    model: string;
    egressMode: HermesEgressMode;
    sandboxVariant: HermesSandboxVariant | "";
  } | null>(null);

  if (query.isLoading) return null;
  if (query.error || !saved) {
    return (
      <Section title={t("title")}>
        <Notice tone="error">{query.error ? errorMessage(query.error) : t("loadFailed")}</Notice>
      </Section>
    );
  }
  const current = draft?.baseline === baseline ? draft : null;
  const model = current ? current.model : (saved.model ?? "");
  const egressMode = current ? current.egressMode : saved.egressMode;
  const sandboxVariant = current ? current.sandboxVariant : (saved.sandboxVariant ?? "");
  const change = (next: { model?: string; egressMode?: HermesEgressMode; sandboxVariant?: HermesSandboxVariant | "" }) =>
    setDraft({
      baseline,
      model: next.model ?? model,
      egressMode: next.egressMode ?? egressMode,
      sandboxVariant: next.sandboxVariant ?? sandboxVariant,
    });
  const changed =
    model !== (saved.model ?? "") ||
    egressMode !== saved.egressMode ||
    sandboxVariant !== (saved.sandboxVariant ?? "");
  const readable = settings.models.filter((entry) => entry.organizationReadable).map((entry) => entry.id);
  const maximum = EGRESS_MODES.indexOf(saved.egressMaxMode);

  return (
    <Section title={t("title")} description={t("description")}>
      {!saved.enabled ? <Notice tone="warning" className="mb-4">{t("operatorOff")}</Notice> : null}
      <SettingRow label={t("model")} description={t("modelHint")} htmlFor="hermes-model">
        <select
          id="hermes-model"
          value={model}
          disabled={!canWrite}
          onChange={(event) => change({ model: event.target.value })}
          className={controlClass}
        >
          <option value="">{t("off")}</option>
          {model && !readable.includes(model) ? (
            <option value={model} disabled>{t("unavailable", { model })}</option>
          ) : null}
          {readable.map((id) => (
            <option key={id} value={id}>{id}</option>
          ))}
        </select>
      </SettingRow>
      <SettingRow label={t("egress")} description={t("egressHint")} htmlFor="hermes-egress">
        <select
          id="hermes-egress"
          value={egressMode}
          disabled={!canWrite}
          onChange={(event) => change({ egressMode: event.target.value as HermesEgressMode })}
          className={controlClass}
        >
          {EGRESS_MODES.map((mode, index) => (
            <option key={mode} value={mode} disabled={index > maximum}>
              {index > maximum ? t("aboveMaximum", { mode: t(`egressModes.${mode}`) }) : t(`egressModes.${mode}`)}
            </option>
          ))}
        </select>
      </SettingRow>
      {saved.sandboxVariants.length > 1 ? (
        <SettingRow label={t("sandbox")} description={t("sandboxHint")} htmlFor="hermes-sandbox">
          <select
            id="hermes-sandbox"
            value={sandboxVariant}
            disabled={!canWrite}
            onChange={(event) => change({ sandboxVariant: event.target.value as HermesSandboxVariant | "" })}
            className={controlClass}
          >
            <option value="">{t("sandboxVariants.default")}</option>
            {saved.sandboxVariants.map((variant) => (
              <option key={variant} value={variant}>{t(`sandboxVariants.${variant}`)}</option>
            ))}
          </select>
        </SettingRow>
      ) : null}
      <p className="mt-4 text-xs leading-5 text-aurum-text-3">{t("capabilityHint")}</p>
      {update.isError ? <Notice tone="error" className="mt-4">{errorMessage(update.error)}</Notice> : null}
      {canWrite ? (
        <div className="mt-5 flex justify-end">
          <Button
            disabled={!changed || update.isPending}
            onClick={() =>
              update.mutate(
                {
                  model: model || null,
                  egressMode,
                  ...(saved.sandboxVariants.length > 1 ? { sandboxVariant: sandboxVariant || null } : {}),
                },
                { onSuccess: () => setDraft(null) },
              )
            }
          >
            {update.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      ) : null}
    </Section>
  );
}

function CatalogSection({
  settings,
  canWrite,
  onAccess,
  onEdit,
}: {
  settings: AdminModelSettings;
  canWrite: boolean;
  onAccess: (id: string) => void;
  onEdit: (id: string) => void;
}) {
  const t = useTranslations("models");
  const hide = useUpdateModelSettings();
  const [search, setSearch] = useState("");
  const filtered = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    return query
      ? settings.models.filter((model) =>
          `${model.id} ${model.displayName ?? ""}`.toLocaleLowerCase().includes(query),
        )
      : settings.models;
  }, [settings.models, search]);

  return (
    <Section title={t("catalogTitle")} description={t("catalogHint")}>
      <SearchInput value={search} onChange={setSearch} placeholder={t("search")} className="mb-4" />
      {filtered.length === 0 ? (
        <EmptyState icon={<Cpu className="h-8 w-8" aria-hidden="true" />} title={settings.models.length ? t("noMatches") : t("empty")} />
      ) : (
        <Table label={t("catalogTitle")} className="shadow-none">
          <thead>
            <tr>
              <Th>{t("columns.model")}</Th>
              <Th>{t("columns.availability")}</Th>
              <Th>{t("columns.shown")}</Th>
              <Th className="text-right">{t("columns.actions")}</Th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((model) => (
              <Tr key={model.id}>
                <Td>
                  {model.displayName ? <span className="mr-2 text-sm text-aurum-text">{model.displayName}</span> : null}
                  <span className="font-mono text-xs text-aurum-text">{model.id}</span>
                  {model.isDefault ? <Badge color="amber" className="ml-2">{t("defaultBadge")}</Badge> : null}
                </Td>
                <Td>
                  {model.organizationReadable ? (
                    <Badge color="green">{t("orgReadable")}</Badge>
                  ) : (
                    <Badge color="rose">{t("restricted")}</Badge>
                  )}
                </Td>
                <Td>
                  <Toggle
                    checked={!model.hidden}
                    disabled={!canWrite || hide.isPending}
                    aria-label={t("shownAria", { model: model.id })}
                    onChange={(shown) => hide.mutate({ modelId: model.id, changes: { hidden: !shown } })}
                  />
                </Td>
                <Td className="text-right">
                  {canWrite ? (
                    <RowAction
                      icon={<Settings2 className="h-4 w-4" aria-hidden="true" />}
                      label={t("configure")}
                      ariaLabel={t("configureAria", { model: model.id })}
                      onClick={() => onEdit(model.id)}
                    />
                  ) : null}
                  {canWrite ? (
                    <RowAction
                      icon={<KeyRound className="h-4 w-4" aria-hidden="true" />}
                      label={t("access")}
                      ariaLabel={t("accessAria", { model: model.id })}
                      onClick={() => onAccess(model.id)}
                    />
                  ) : null}
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
    </Section>
  );
}

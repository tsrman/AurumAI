"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { Button, Field, Textarea } from "@/components/primitives";
import { Modal, Notice, controlClass } from "@/components/ui";
import { useModelSettings, useUpdateModelSettings } from "@/hooks/useAdminModels";
import { useErrorMessage } from "@/lib/errors";
import type { ModelSettings, ReasoningEffort } from "@/lib/api";

const EFFORTS: ReasoningEffort[] = ["minimal", "low", "medium", "high"];

interface Draft {
  displayName: string;
  temperature: string;
  topP: string;
  maxTokens: string;
  reasoningEffort: string;
  systemPrompt: string;
}

function draftOf(saved: ModelSettings | undefined): Draft {
  return {
    displayName: saved?.displayName ?? "",
    temperature: saved?.temperature?.toString() ?? "",
    topP: saved?.topP?.toString() ?? "",
    maxTokens: saved?.maxTokens?.toString() ?? "",
    reasoningEffort: saved?.reasoningEffort ?? "",
    systemPrompt: saved?.systemPrompt ?? "",
  };
}

const number = (value: string) => (value.trim() === "" ? null : Number(value));

/** A model's display name, default parameters and system prompt. Empty means "not set". */
export function ModelSettingsDialog({ modelId, onClose }: { modelId: string | null; onClose: () => void }) {
  if (modelId === null) return null;
  return <Form key={modelId} modelId={modelId} onClose={onClose} />;
}

function Form({ modelId, onClose }: { modelId: string; onClose: () => void }) {
  const t = useTranslations("models.settings");
  const errorMessage = useErrorMessage();
  const settings = useModelSettings();
  const update = useUpdateModelSettings();
  const saved = settings.data?.data.find((row) => row.modelId === modelId);
  const [draft, setDraft] = useState<Draft | null>(null);
  const value = draft ?? draftOf(saved);
  const set = (patch: Partial<Draft>) => setDraft({ ...value, ...patch });

  const numbers = [value.temperature, value.topP, value.maxTokens].map(number);
  const invalid =
    numbers.some((n) => n !== null && Number.isNaN(n)) ||
    (numbers[0] !== null && (numbers[0] < 0 || numbers[0] > 2)) ||
    (numbers[1] !== null && (numbers[1] < 0 || numbers[1] > 1)) ||
    (numbers[2] !== null && (!Number.isInteger(numbers[2]) || numbers[2] < 1));

  return (
    <Modal
      open
      size="lg"
      title={t("title", { model: modelId })}
      description={t("hint")}
      onClose={onClose}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button
            type="button"
            disabled={invalid || update.isPending || settings.isLoading}
            onClick={() =>
              update.mutate(
                {
                  modelId,
                  changes: {
                    displayName: value.displayName.trim() || null,
                    temperature: numbers[0],
                    topP: numbers[1],
                    maxTokens: numbers[2],
                    reasoningEffort: (value.reasoningEffort || null) as ReasoningEffort | null,
                    systemPrompt: value.systemPrompt.trim() || null,
                  },
                },
                { onSuccess: onClose },
              )
            }
          >
            {t("save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {update.error ? <Notice tone="error">{errorMessage(update.error)}</Notice> : null}
        <Field
          label={t("displayName")}
          value={value.displayName}
          placeholder={modelId}
          onChange={(event) => set({ displayName: event.target.value })}
        />
        <p className="-mt-2 text-xs text-aurum-text-3">{t("displayNameHint")}</p>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <Field
            label={t("temperature")}
            inputMode="decimal"
            value={value.temperature}
            placeholder="0–2"
            onChange={(event) => set({ temperature: event.target.value })}
          />
          <Field
            label={t("topP")}
            inputMode="decimal"
            value={value.topP}
            placeholder="0–1"
            onChange={(event) => set({ topP: event.target.value })}
          />
          <Field
            label={t("maxTokens")}
            inputMode="numeric"
            value={value.maxTokens}
            onChange={(event) => set({ maxTokens: event.target.value })}
          />
        </div>
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium text-aurum-text-2">{t("reasoningEffort")}</span>
          <select
            className={controlClass}
            value={value.reasoningEffort}
            onChange={(event) => set({ reasoningEffort: event.target.value })}
          >
            <option value="">{t("notSet")}</option>
            {EFFORTS.map((effort) => (
              <option key={effort} value={effort}>
                {effort}
              </option>
            ))}
          </select>
        </label>
        <p className="-mt-2 text-xs text-aurum-text-3">{t("parametersHint")}</p>
        <Textarea
          label={t("systemPrompt")}
          rows={6}
          value={value.systemPrompt}
          onChange={(event) => set({ systemPrompt: event.target.value })}
        />
      </div>
    </Modal>
  );
}

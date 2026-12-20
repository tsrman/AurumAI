"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  checkLlmProvider,
  createLlmProvider,
  deleteLlmProvider,
  getAdminModels,
  getLlmProviders,
  getModelSettings,
  putModelSettings,
  updateLlmProvider,
  type LlmProviderInput,
  type LlmProviderUpdate,
  type ModelSettingsUpdate,
  getOrganizationHermesSettings,
  getOrganizationImageModels,
  putOrganizationHermesSettings,
  putOrganizationImageModels,
  putOrganizationModelSettings,
} from "@/lib/api";


export function useAdminModels() {
  return useQuery({
    queryKey: ["admin-models"],
    queryFn: getAdminModels,
  });
}


export function useUpdateOrganizationModelSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (settings: { defaultModel: string | null; defaultTemperature: number | null }) =>
      putOrganizationModelSettings(settings),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin-models"] }),
        queryClient.invalidateQueries({ queryKey: ["models"] }),
      ]);
    },
  });
}


export function useOrganizationImageModels() {
  return useQuery({
    queryKey: ["admin-image-models"],
    queryFn: getOrganizationImageModels,
  });
}


export function useUpdateOrganizationImageModels() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (settings: Parameters<typeof putOrganizationImageModels>[0]) =>
      putOrganizationImageModels(settings),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin-image-models"] }),
  });
}


export function useOrganizationHermesSettings() {
  return useQuery({
    queryKey: ["admin-hermes-settings"],
    queryFn: getOrganizationHermesSettings,
  });
}


export function useUpdateOrganizationHermesSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (settings: Parameters<typeof putOrganizationHermesSettings>[0]) =>
      putOrganizationHermesSettings(settings),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin-hermes-settings"] }),
  });
}


/** What changes when providers or model settings do: the catalog, the pickers, the settings. */
async function refreshCatalog(queryClient: ReturnType<typeof useQueryClient>) {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ["admin-models"] }),
    queryClient.invalidateQueries({ queryKey: ["admin-llm-providers"] }),
    queryClient.invalidateQueries({ queryKey: ["admin-model-settings"] }),
    queryClient.invalidateQueries({ queryKey: ["models"] }),
  ]);
}


export function useLlmProviders() {
  return useQuery({ queryKey: ["admin-llm-providers"], queryFn: getLlmProviders });
}


export function useCreateLlmProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: LlmProviderInput) => createLlmProvider(input),
    onSuccess: () => refreshCatalog(queryClient),
  });
}


export function useUpdateLlmProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: LlmProviderUpdate }) =>
      updateLlmProvider(id, changes),
    onSuccess: () => refreshCatalog(queryClient),
  });
}


export function useDeleteLlmProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteLlmProvider(id),
    onSuccess: () => refreshCatalog(queryClient),
  });
}


export function useCheckLlmProvider() {
  return useMutation({ mutationFn: (id: string) => checkLlmProvider(id) });
}


export function useModelSettings() {
  return useQuery({ queryKey: ["admin-model-settings"], queryFn: getModelSettings });
}


export function useUpdateModelSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ modelId, changes }: { modelId: string; changes: ModelSettingsUpdate }) =>
      putModelSettings(modelId, changes),
    onSuccess: () => refreshCatalog(queryClient),
  });
}

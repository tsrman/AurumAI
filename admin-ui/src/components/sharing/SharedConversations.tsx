"use client";

import { useState } from "react";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Share2, UserX, Users } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { formatDate } from "@/components/people/format";
import { Button } from "@/components/primitives/Button";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { EmptyState, Notice, PageBody, PageHeader, RowAction, RowActions, Table, Td, Th, Tr } from "@/components/ui";
import { getConversationShares, revokeConversationShare, type AdminConversationShare } from "@/lib/api";
import { useErrorMessage } from "@/lib/errors";

const KEY = ["conversation-shares"] as const;

export function SharedConversations({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("sharingAdmin");
  const locale = useLocale();
  const errorMessage = useErrorMessage();
  const queryClient = useQueryClient();
  const [revoking, setRevoking] = useState<AdminConversationShare | null>(null);
  const shares = useInfiniteQuery({
    queryKey: KEY,
    queryFn: ({ pageParam }: { pageParam?: string }) => getConversationShares(pageParam),
    getNextPageParam: (last) => (last.pagination.hasMore ? (last.pagination.cursor ?? undefined) : undefined),
    initialPageParam: undefined,
  });
  // A refusal may mean the owner removed the share meanwhile, so the list is read again.
  const revoke = useMutation({
    mutationFn: (shareId: string) => revokeConversationShare(shareId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  const rows = shares.data?.pages.flatMap((page) => page.data) ?? [];
  const recipient = (share: AdminConversationShare) => share.user?.name ?? share.group?.name ?? "";
  const failure = shares.error ?? revoke.error;

  return (
    <>
      <PageHeader title={t("title")} description={t("subtitle")} />
      <PageBody>
        {failure ? <Notice tone="error">{errorMessage(failure)}</Notice> : null}
        {shares.isLoading ? (
          <p role="status" className="text-sm text-aurum-text-3">{t("loading")}</p>
        ) : shares.data && rows.length === 0 ? (
          <EmptyState icon={<Share2 className="h-8 w-8" aria-hidden="true" />} title={t("empty")} />
        ) : rows.length > 0 ? (
          <Table label={t("title")}>
            <thead>
              <tr>
                <Th>{t("columns.owner")}</Th>
                <Th>{t("columns.recipient")}</Th>
                <Th>{t("columns.role")}</Th>
                <Th>{t("columns.conversation")}</Th>
                <Th>{t("columns.since")}</Th>
                <Th className="text-right">{t("columns.actions")}</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((share) => (
                <Tr key={share.id}>
                  <Td>
                    <p className="font-medium text-aurum-text">{share.owner.name}</p>
                    <p className="text-xs text-aurum-text-3">{share.owner.email}</p>
                  </Td>
                  <Td>
                    <p className="flex items-center gap-1.5 font-medium text-aurum-text">
                      {share.group ? <Users className="h-4 w-4 text-aurum-text-3" aria-hidden="true" /> : null}
                      {recipient(share)}
                    </p>
                    <p className="text-xs text-aurum-text-3">{share.user?.email ?? t("group")}</p>
                  </Td>
                  <Td>{t(share.role)}</Td>
                  <Td className="font-mono text-xs">
                    <span title={share.conversationId}>{share.conversationId.slice(0, 8)}</span>
                  </Td>
                  <Td className="whitespace-nowrap">{formatDate(share.createdAt, locale)}</Td>
                  <Td>
                    {canWrite ? (
                      <RowActions>
                        <RowAction
                          tone="danger"
                          icon={<UserX className="h-4 w-4" aria-hidden="true" />}
                          label={t("revoke")}
                          ariaLabel={t("revokeOf", { name: recipient(share) })}
                          disabled={revoke.isPending}
                          onClick={() => setRevoking(share)}
                        />
                      </RowActions>
                    ) : null}
                  </Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        ) : null}
        {shares.hasNextPage ? (
          <Button
            type="button"
            variant="secondary"
            className="self-center"
            disabled={shares.isFetchingNextPage}
            onClick={() => void shares.fetchNextPage()}
          >
            {t("more")}
          </Button>
        ) : null}
      </PageBody>
      <ConfirmDialog
        open={revoking !== null}
        title={t("confirmTitle")}
        description={revoking ? t("confirm", { recipient: recipient(revoking), owner: revoking.owner.name }) : undefined}
        confirmLabel={t("revoke")}
        destructive
        onConfirm={() => {
          if (revoking) revoke.mutate(revoking.id);
          setRevoking(null);
        }}
        onCancel={() => setRevoking(null)}
      />
    </>
  );
}

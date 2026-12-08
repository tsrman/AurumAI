"use client";

import { useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2, UserCog, Users } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { formatDate } from "@/components/people/format";
import { Button } from "@/components/primitives/Button";
import { ConfirmDialog } from "@/components/primitives/ConfirmDialog";
import { EmptyState, Modal, Notice, PageBody, PageHeader, RowAction, RowActions, SearchInput, Table, Td, Th, Tr } from "@/components/ui";
import { useAdminUsers } from "@/hooks/useAdminAnalytics";
import {
  deleteAdminSpace,
  getAdminSpaceMembers,
  getAdminSpaces,
  nameSpaceManager,
  removeSpaceMember,
  type AdminSpace,
} from "@/lib/api";
import { useErrorMessage } from "@/lib/errors";

const KEY = ["admin-spaces"] as const;

export function SpacesAdmin({ canWrite }: { canWrite: boolean }) {
  const t = useTranslations("spacesAdmin");
  const locale = useLocale();
  const errorMessage = useErrorMessage();
  const queryClient = useQueryClient();
  const [deleting, setDeleting] = useState<AdminSpace | null>(null);
  const [managing, setManaging] = useState<AdminSpace | null>(null);
  const spaces = useInfiniteQuery({
    queryKey: KEY,
    queryFn: ({ pageParam }: { pageParam?: string }) => getAdminSpaces(pageParam),
    getNextPageParam: (last) => (last.pagination.hasMore ? (last.pagination.cursor ?? undefined) : undefined),
    initialPageParam: undefined,
  });
  // A refusal may mean somebody changed the space meanwhile, so the list is read again.
  const remove = useMutation({
    mutationFn: (spaceId: string) => deleteAdminSpace(spaceId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  const rows = spaces.data?.pages.flatMap((page) => page.data) ?? [];
  const failure = spaces.error ?? remove.error;

  return (
    <>
      <PageHeader title={t("title")} description={t("subtitle")} />
      <PageBody>
        {failure ? <Notice tone="error">{errorMessage(failure)}</Notice> : null}
        {spaces.isLoading ? (
          <p role="status" className="text-sm text-aurum-text-3">{t("loading")}</p>
        ) : spaces.data && rows.length === 0 ? (
          <EmptyState icon={<Users className="h-8 w-8" aria-hidden="true" />} title={t("empty")} />
        ) : rows.length > 0 ? (
          <Table label={t("title")}>
            <thead>
              <tr>
                <Th>{t("columns.name")}</Th>
                <Th>{t("columns.creator")}</Th>
                <Th>{t("columns.members")}</Th>
                <Th>{t("columns.conversations")}</Th>
                <Th>{t("columns.since")}</Th>
                {canWrite ? <Th className="text-right">{t("columns.actions")}</Th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((space) => (
                <Tr key={space.id}>
                  <Td className="font-medium text-aurum-text">
                    {space.name}
                    {space.managerCount === 0 ? (
                      <p className="text-xs font-normal text-aurum-err-fg">{t("noManager")}</p>
                    ) : null}
                  </Td>
                  <Td>
                    {space.creator ? (
                      <>
                        <p className="text-aurum-text">{space.creator.name}</p>
                        <p className="text-xs text-aurum-text-3">{space.creator.email}</p>
                      </>
                    ) : (
                      <span className="text-aurum-text-3">{t("creatorGone")}</span>
                    )}
                  </Td>
                  <Td>{space.memberCount}</Td>
                  <Td>{space.conversationCount}</Td>
                  <Td className="whitespace-nowrap">{formatDate(space.createdAt, locale)}</Td>
                  {canWrite ? (
                    <Td>
                      <RowActions>
                        <RowAction
                          icon={<UserCog className="h-4 w-4" aria-hidden="true" />}
                          label={t("members")}
                          ariaLabel={t("membersOf", { name: space.name })}
                          onClick={() => setManaging(space)}
                        />
                        <RowAction
                          tone="danger"
                          icon={<Trash2 className="h-4 w-4" aria-hidden="true" />}
                          label={t("delete")}
                          ariaLabel={t("deleteOf", { name: space.name })}
                          disabled={remove.isPending}
                          onClick={() => setDeleting(space)}
                        />
                      </RowActions>
                    </Td>
                  ) : null}
                </Tr>
              ))}
            </tbody>
          </Table>
        ) : null}
        {spaces.hasNextPage ? (
          <Button
            type="button"
            variant="secondary"
            className="self-center"
            disabled={spaces.isFetchingNextPage}
            onClick={() => void spaces.fetchNextPage()}
          >
            {t("more")}
          </Button>
        ) : null}
      </PageBody>
      <ConfirmDialog
        open={deleting !== null}
        title={t("confirmTitle")}
        description={deleting ? t("confirm", { name: deleting.name, count: deleting.conversationCount }) : undefined}
        confirmLabel={t("delete")}
        destructive
        onConfirm={() => {
          if (deleting) remove.mutate(deleting.id);
          setDeleting(null);
        }}
        onCancel={() => setDeleting(null)}
      />
      <MembersDialog space={managing} onClose={() => setManaging(null)} />
    </>
  );
}

/** Who is in a space, to remove one, and a person to name a manager when it has none. */
function MembersDialog({ space, onClose }: { space: AdminSpace | null; onClose: () => void }) {
  const t = useTranslations("spacesAdmin.dialog");
  const errorMessage = useErrorMessage();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const id = space?.id ?? "";
  const members = useQuery({ queryKey: ["admin-space-members", id], queryFn: () => getAdminSpaceMembers(id), enabled: space !== null });
  const people = useAdminUsers({ limit: 8, offset: 0, search: search.trim().length >= 2 ? search.trim() : undefined });
  const changed = () => {
    void queryClient.invalidateQueries({ queryKey: ["admin-space-members", id] });
    void queryClient.invalidateQueries({ queryKey: KEY });
  };
  const name = useMutation({ mutationFn: (userId: string) => nameSpaceManager(id, userId), onSettled: changed });
  const drop = useMutation({ mutationFn: (memberId: string) => removeSpaceMember(id, memberId), onSettled: changed });
  const failure = members.error ?? name.error ?? drop.error;
  const label = (person: { name: string } | null, group: { name: string } | null) => person?.name ?? group?.name ?? "";

  return (
    <Modal open={space !== null} title={space ? t("title", { name: space.name }) : ""} onClose={onClose} size="lg">
      <div className="space-y-4">
        {failure ? <Notice tone="error">{errorMessage(failure)}</Notice> : null}
        {members.isLoading ? <p role="status" className="text-sm text-aurum-text-3">{t("loading")}</p> : null}
        {members.data ? (
          <Table label={t("members")}>
            <thead>
              <tr>
                <Th>{t("name")}</Th>
                <Th>{t("role")}</Th>
                <Th className="text-right">{t("actions")}</Th>
              </tr>
            </thead>
            <tbody>
              {members.data.map((member) => (
                <Tr key={member.id}>
                  <Td>
                    <p className="font-medium text-aurum-text">{label(member.user, member.group)}</p>
                    <p className="text-xs text-aurum-text-3">{member.user?.email ?? t("group")}</p>
                  </Td>
                  <Td>{t(member.role)}</Td>
                  <Td className="text-right">
                    <button
                      type="button"
                      disabled={drop.isPending}
                      onClick={() => drop.mutate(member.id)}
                      aria-label={t("removeAria", { name: label(member.user, member.group) })}
                      className="rounded-btn px-2 py-1.5 text-xs font-medium text-aurum-err-fg hover:bg-aurum-surface-3 disabled:opacity-50"
                    >
                      {t("remove")}
                    </button>
                  </Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        ) : null}
        <section aria-label={t("nameManager")} className="space-y-2">
          <h3 className="text-sm font-semibold text-aurum-text">{t("nameManager")}</h3>
          <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} />
          <ul className="space-y-1">
            {(people.data?.data ?? []).map((person) => (
              <li key={person.id} className="flex items-center justify-between gap-2 text-sm">
                <span>
                  <span className="font-medium text-aurum-text">{person.fullName || person.email}</span>
                  {person.fullName ? <span className="ml-2 text-xs text-aurum-text-3">{person.email}</span> : null}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={name.isPending}
                  aria-label={t("makeManagerAria", { name: person.fullName || person.email })}
                  onClick={() => name.mutate(person.id)}
                >
                  {t("makeManager")}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </Modal>
  );
}

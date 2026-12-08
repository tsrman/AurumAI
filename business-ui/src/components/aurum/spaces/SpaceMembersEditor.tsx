"use client";

import { useEffect, useState } from "react";
import { User, Users, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useSpaceMembers } from "@/hooks/useSpaces";
import { SHARE_SEARCH_MINIMUM, useRecipientSearch } from "@/hooks/useSharing";
import { useErrorMessage } from "@/lib/errors";
import { membersOf, type Space, type SpaceMember, type SpaceRole } from "@/lib/spaces-api";
import { useAuth } from "@/providers/AuthProvider";

const SEARCH_DELAY_MS = 300;

/** The whole set with one member moved to another role. */
function withRole(members: SpaceMember[], memberId: string, role: SpaceRole) {
  return membersOf(members.map((member) => (member.id === memberId ? { ...member, role } : member)));
}

function Who({ group, name, detail }: { group: boolean; name: string; detail?: string }) {
  const Icon = group ? Users : User;
  return (
    <>
      <Icon className="h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
      <span className="min-w-0 flex-1 truncate">
        {name}
        {detail && <span className="ml-2 text-xs text-aurum-text-3">{detail}</span>}
      </span>
    </>
  );
}

/** Who is in a space and with which role; a manager changes it, every member reads it. */
export function SpaceMembersEditor({ space }: { space: Space }) {
  const t = useTranslations("spaces.members");
  const tRole = useTranslations("spaces.role");
  const errorMessage = useErrorMessage();
  const { hasCapability, user } = useAuth();
  const manager = space.role === "manager";
  const maySearch = manager && (hasCapability("spaces.create") || hasCapability("conversations.share"));
  const { members, replace, remove } = useSpaceMembers(space.id);
  const [term, setTerm] = useState("");
  const [search, setSearch] = useState("");
  const found = useRecipientSearch(search);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(term), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [term]);

  const current = members.data ?? [];
  const kept = membersOf(current);
  const named = new Set([...kept.managerUserIds, ...kept.participantUserIds, ...kept.viewerUserIds]);
  const namedGroups = new Set([...kept.participantGroupIds, ...kept.viewerGroupIds]);
  // The whole set is sent, so nothing is changed before the current one is known.
  const busy = !members.isSuccess || members.isFetching || replace.isPending || remove.isPending;
  const failure = replace.error ?? remove.error ?? members.error ?? found.error;
  const searching = term.trim().length >= SHARE_SEARCH_MINIMUM && search === term;
  const matches =
    searching && found.data
      ? [
          ...found.data.users
            .filter((person) => !named.has(person.id))
            .map((person) => ({ id: person.id, name: person.name, detail: person.email, group: false })),
          ...found.data.groups
            .filter((group) => !namedGroups.has(group.id))
            .map((group) => ({ id: group.id, name: group.name, detail: t("group"), group: true })),
        ]
      : [];
  const me = current.find((member) => member.user?.id === user?.userId);

  function add(match: { id: string; group: boolean }) {
    replace.mutate(
      {
        ...kept,
        viewerUserIds: match.group ? kept.viewerUserIds : [...kept.viewerUserIds, match.id],
        viewerGroupIds: match.group ? [...kept.viewerGroupIds, match.id] : kept.viewerGroupIds,
      },
      { onSuccess: () => setTerm("") }
    );
  }

  return (
    <section aria-labelledby="space-members" className="flex flex-col gap-2">
      <h2 id="space-members" className="text-sm font-semibold text-aurum-text">
        {t("current")}
      </h2>
      {manager && <p className="text-sm text-aurum-text-2">{t("disclosure", { count: space.conversationCount })}</p>}
      {failure && (
        <p role="alert" className="text-sm text-aurum-err-fg">
          {errorMessage(failure)}
        </p>
      )}

      {maySearch && (
        <div className="flex flex-col gap-1">
          <input
            type="search"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            aria-label={t("search")}
            placeholder={t("search")}
            className="rounded-input border border-aurum-border bg-aurum-bg px-3 py-2 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
          />
          {searching && found.data && matches.length === 0 && (
            <p role="status" className="px-1 text-sm text-aurum-text-3">
              {t("noMatches")}
            </p>
          )}
          <div className="flex max-h-40 flex-col overflow-y-auto">
            {matches.map((match) => (
              <button
                key={match.id}
                type="button"
                disabled={busy}
                onClick={() => add(match)}
                aria-label={t("add", { name: match.name })}
                className="flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-aurum-text hover:bg-aurum-surface-3 focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
              >
                <Who group={match.group} name={match.name} detail={match.detail} />
              </button>
            ))}
          </div>
        </div>
      )}

      <ul className="flex flex-col">
        {current.map((member) => {
          const name = member.user?.name ?? member.group?.name ?? "";
          const group = Boolean(member.group);
          return (
            <li key={member.id} className="flex items-center gap-2 px-1 py-1 text-sm text-aurum-text">
              <Who group={group} name={name} detail={member.user?.email ?? t("group")} />
              {manager ? (
                <select
                  value={member.role}
                  disabled={busy}
                  onChange={(e) => replace.mutate(withRole(current, member.id, e.target.value as SpaceRole))}
                  aria-label={t("role", { name })}
                  className="rounded-input border border-aurum-border bg-aurum-bg px-2 py-1 text-xs text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
                >
                  {/* A group is never a manager. */}
                  {!group && <option value="manager">{tRole("manager")}</option>}
                  <option value="participant">{tRole("participant")}</option>
                  <option value="viewer">{tRole("viewer")}</option>
                </select>
              ) : (
                <span className="text-xs text-aurum-text-3">{tRole(member.role)}</span>
              )}
              {(manager || member.id === me?.id) && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => remove.mutate(member.id)}
                  aria-label={t("remove", { name })}
                  className="rounded p-1 text-aurum-text-3 hover:bg-aurum-surface-3 hover:text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50 disabled:opacity-60"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

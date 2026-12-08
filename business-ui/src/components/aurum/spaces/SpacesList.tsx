"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, Users } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/primitives/Button";
import { useCreateSpace, useSpaces } from "@/hooks/useSpaces";
import { useErrorMessage } from "@/lib/errors";
import { useAuth } from "@/providers/AuthProvider";

/** The spaces the user is in, and the form to start one for those who may. */
export function SpacesList() {
  const t = useTranslations("spaces");
  const errorMessage = useErrorMessage();
  const router = useRouter();
  const mayCreate = useAuth().hasCapability("spaces.create");
  const spaces = useSpaces();
  const create = useCreateSpace();
  const [name, setName] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    create.mutate(trimmed, {
      onSuccess: (space) => {
        setName("");
        router.push(`/spaces/${space.id}`);
      },
    });
  }

  const items = spaces.data ?? [];
  const failure = create.error ?? spaces.error;

  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="border-b border-aurum-border-soft bg-aurum-surface px-6 py-4">
        <h1 className="text-base font-semibold text-aurum-text">{t("list.title")}</h1>
        <p className="text-sm text-aurum-text-3">{t("list.subtitle")}</p>
      </header>
      <main className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto flex max-w-3xl flex-col gap-4">
          {failure && (
            <p role="alert" className="text-aurum-err-fg">
              {errorMessage(failure)}
            </p>
          )}

          {mayCreate && (
            <form onSubmit={submit} className="flex gap-2">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={100}
                aria-label={t("list.newLabel")}
                placeholder={t("list.newLabel")}
                className="min-w-0 flex-1 rounded-input border border-aurum-border bg-aurum-bg px-3 py-2 text-sm text-aurum-text focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
              />
              <Button type="submit" disabled={create.isPending || !name.trim()}>
                {t("list.create")}
              </Button>
            </form>
          )}

          {!spaces.data && !spaces.error && (
            <div role="status" className="flex items-center justify-center py-12 text-aurum-text-3">
              <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
              {t("list.loading")}
            </div>
          )}
          {spaces.data && items.length === 0 && (
            <p className="py-12 text-center text-aurum-text-3">
              {t(mayCreate ? "list.empty" : "list.emptyCannotCreate")}
            </p>
          )}
          {items.map((space) => (
            <Link
              key={space.id}
              href={`/spaces/${space.id}`}
              className="flex items-start justify-between gap-4 rounded-card border border-aurum-border bg-aurum-surface p-4 shadow-card transition hover:border-aurum-accent focus:outline-none focus:ring-2 focus:ring-aurum-accent/50"
            >
              <span className="flex min-w-0 items-start gap-3">
                <Users className="mt-1 h-4 w-4 shrink-0 text-aurum-text-3" aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block truncate text-base font-semibold text-aurum-text">{space.name}</span>
                  <span className="block text-sm text-aurum-text-3">
                    {t("list.members", { count: space.memberCount })} ·{" "}
                    {t("list.conversations", { count: space.conversationCount })}
                  </span>
                </span>
              </span>
              <span className="shrink-0 text-xs text-aurum-text-3">{t(`role.${space.role}`)}</span>
            </Link>
          ))}
        </div>
      </main>
    </div>
  );
}

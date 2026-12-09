import { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronDown, Loader2, Wrench } from "lucide-react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/primitives/Badge";
import { getToolDetail, type ToolDetail } from "@/lib/tool-details-api";
import type { ToolCall } from "@/types/aurum";
import { useTranslations } from "next-intl";

export interface ToolCallRowProps {
  tool: ToolCall;
  /** Where the server keeps this call's details, when the person may open them (the sender of the turn). */
  details?: { conversationId: string; turnId: string };
}

type Remote =
  | { status: "idle" | "loading" | "error" }
  | { status: "ready"; detail: ToolDetail };

/** The call's details, asked for the first time the card is opened and kept after that. */
function useRemoteDetail(source: ToolCallRowProps["details"], callId: string | undefined, open: boolean): Remote {
  const [remote, setRemote] = useState<Remote>({ status: "idle" });
  const started = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    if (!open || !source || !callId || started.current) return;
    started.current = true;
    setRemote({ status: "loading" });
    getToolDetail(source.conversationId, source.turnId, callId)
      .then((detail) => mounted.current && setRemote({ status: "ready", detail }))
      .catch(() => mounted.current && setRemote({ status: "error" }));
  }, [open, source, callId]);
  return remote;
}

const HERMES_PREFIX = "hermes.";
// What one section of a card shows; the rest is cut, so that a huge result cannot freeze the page.
const MAX_SHOWN = 50_000;

function pretty(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? "";
  } catch {
    return String(value);
  }
}

function hasContent(value: unknown): boolean {
  if (value === undefined || value === null || value === "") return false;
  if (typeof value === "object") return Object.keys(value as object).length > 0;
  return true;
}

/** What a skill or tool returned: its text if that is what it returned, else the whole result. */
function resultText(result: unknown): string {
  if (typeof result === "object" && result !== null && "output" in result) {
    const output = (result as { output: unknown }).output;
    if (typeof output === "string") return output;
  }
  return pretty(result);
}

function Section({ title, text, cutNote }: { title: string; text: string; cutNote: string }) {
  const cut = text.length > MAX_SHOWN;
  return (
    <section className="flex flex-col gap-1">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-aurum-text-3">{title}</h4>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md bg-aurum-surface-3 px-2 py-1.5 font-mono text-xs text-aurum-text-2">
        {cut ? text.slice(0, MAX_SHOWN) : text}
      </pre>
      {cut ? <p className="text-xs text-aurum-text-3">{cutNote}</p> : null}
    </section>
  );
}

function RemotePanel({ remote, hermes }: { remote: Remote; hermes: boolean }) {
  const t = useTranslations("chat.tool");
  if (remote.status === "error") return <p className="text-xs text-aurum-text-3">{t("unavailable")}</p>;
  if (remote.status !== "ready") return <p className="text-xs text-aurum-text-3">{t("loading")}</p>;
  const { detail } = remote;
  const status =
    detail.status === "failed" ? t("statusFailed") : detail.status === "running" ? t("statusRunning") : t("statusCompleted");
  return (
    <>
      <p className="text-xs text-aurum-text-3">
        {typeof detail.durationMs === "number"
          ? t("took", { status, seconds: (detail.durationMs / 1000).toFixed(1) })
          : status}
      </p>
      {detail.arguments ? <Section title={t("request")} text={detail.arguments} cutNote={t("cut")} /> : null}
      {detail.argumentsTruncated ? <p className="text-xs text-aurum-text-3">{t("requestCut")}</p> : null}
      {detail.output ? (
        <Section title={t("result")} text={detail.output} cutNote={t("cut")} />
      ) : hermes ? (
        <p className="text-xs text-aurum-text-3">{t("noOutput")}</p>
      ) : null}
      {detail.outputTruncated ? <p className="text-xs text-aurum-text-3">{t("outputCut")}</p> : null}
    </>
  );
}

export function ToolCallRow({ tool, details }: ToolCallRowProps) {
  const t = useTranslations("chat.tool");
  const state = tool.state ?? "wait";
  // Hermes reports only which kind of tool ran, never its arguments or output.
  const hermesId = tool.toolId?.startsWith(HERMES_PREFIX)
    ? tool.toolId.slice(HERMES_PREFIX.length)
    : null;
  const hermesKey = `hermes.${hermesId}`;
  const name =
    hermesId === null ? tool.name : t.has(hermesKey) ? t(hermesKey) : t("hermes.other");
  const detail = hermesId === null ? tool.detail : "";
  const [open, setOpen] = useState(false);
  const panelId = useId();
  // Hermes reports no arguments, so its cards have nothing to open. A web or image card
  // carries only a status, which is not worth a panel.
  const hasResultText =
    typeof tool.result === "object" &&
    tool.result !== null &&
    "output" in tool.result &&
    hasContent((tool.result as { output: unknown }).output);
  const remoteSource = tool.callId ? details : undefined;
  const expandable =
    remoteSource !== undefined ||
    (hermesId === null && (hasContent(tool.args) || (tool.log?.length ?? 0) > 0 || hasResultText));
  const remote = useRemoteDetail(remoteSource, tool.callId, open);

  const header = (
    <>
      <div
        className={cn(
          "flex h-7 w-7 shrink-0 items-center justify-center rounded-full",
          state === "done"
            ? "bg-aurum-ok-bg text-aurum-ok-fg"
            : state === "run"
            ? "bg-aurum-accent-soft text-aurum-accent-ink"
            : "bg-aurum-surface-3 text-aurum-text-3"
        )}
      >
        {state === "done" ? (
          <Check className="h-4 w-4" />
        ) : state === "run" ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : (
          <Wrench className="h-4 w-4" />
        )}
      </div>

      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-sm font-medium text-aurum-text">
            {name}
          </span>
          {tool.isAgent && tool.tag && tool.badgeColor && (
            <Badge color={tool.badgeColor} className="text-[10px]">
              {tool.tag}
            </Badge>
          )}
        </div>
        {detail ? <p className="truncate text-xs text-aurum-text-3">{detail}</p> : null}
      </div>

      <div className="shrink-0">
        {state === "done" ? (
          <Check className="h-4 w-4 text-aurum-ok-fg" />
        ) : state === "run" ? (
          <Loader2 className="h-4 w-4 animate-spin text-aurum-accent" />
        ) : (
          <span className="h-2 w-2 rounded-full bg-aurum-text-3/40" />
        )}
      </div>
    </>
  );
  const frame = "rounded-lg border border-aurum-border-soft bg-aurum-surface";

  if (!expandable) {
    return (
      <div className={cn(frame, "flex items-center gap-3 px-3 py-2")} aria-label={`${name}: ${t(state)}`}>
        {header}
      </div>
    );
  }
  return (
    <div className={frame}>
      <button
        type="button"
        aria-label={`${name}: ${t(state)}`}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center gap-3 px-3 py-2 text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-aurum-accent/50"
      >
        {header}
        <ChevronDown
          className={cn("h-4 w-4 shrink-0 text-aurum-text-3 transition-transform", open && "rotate-180")}
          aria-hidden="true"
        />
      </button>
      {open ? (
        <div
          id={panelId}
          role="region"
          aria-label={t("detailsOf", { name })}
          className="flex flex-col gap-3 border-t border-aurum-border-soft px-3 py-3"
        >
          {remoteSource ? (
            <RemotePanel remote={remote} hermes={hermesId !== null} />
          ) : (
            <>
              {hasContent(tool.args) ? <Section title={t("request")} text={pretty(tool.args)} cutNote={t("cut")} /> : null}
              {tool.log && tool.log.length > 0 ? (
                <Section title={t("commands")} text={tool.log.join("\n")} cutNote={t("cut")} />
              ) : null}
              {hasContent(tool.result) ? (
                <Section title={t("result")} text={resultText(tool.result)} cutNote={t("cut")} />
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}


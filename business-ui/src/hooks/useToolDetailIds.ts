"use client";

import { useEffect, useState } from "react";
import { listToolDetails } from "@/lib/tool-details-api";

const NONE: ReadonlySet<string> = new Set();

/** The ids of the calls of a finished turn that the person may open. The server lists only the
 * sender's own, so for anyone else the set stays empty; a list that cannot be loaded is empty. */
export function useToolDetailIds(
  conversationId: string | null,
  turnId: string | undefined,
  enabled: boolean
): ReadonlySet<string> {
  const [ids, setIds] = useState<ReadonlySet<string>>(NONE);
  useEffect(() => {
    if (!enabled || !conversationId || !turnId) return;
    let live = true;
    (async () => {
      let found: ReadonlySet<string> = NONE;
      try {
        found = new Set((await listToolDetails(conversationId, turnId)).map((row) => row.callId));
      } catch {
        // Details are an extra: a list that cannot be loaded leaves the cards as they are.
      }
      if (live) setIds(found);
    })();
    return () => {
      live = false;
    };
  }, [conversationId, turnId, enabled]);
  return ids;
}

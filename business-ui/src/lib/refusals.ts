import { LocalizedError, type ErrorMessageKey } from "@/lib/errors";

async function refusalCode(error: unknown): Promise<string | undefined> {
  try {
    const response = (error as { response?: Response }).response;
    const body = (await response?.clone().json()) as { error?: { code?: string } } | undefined;
    return body?.error?.code;
  } catch {
    return undefined;
  }
}

/** Turns a refusal with a known code into text the user can act on. */
export async function explained<T>(
  request: Promise<T>,
  refusals: Record<string, ErrorMessageKey>
): Promise<T> {
  try {
    return await request;
  } catch (error) {
    const key = refusals[(await refusalCode(error)) ?? ""];
    if (key) throw new LocalizedError(key, { cause: error });
    throw error;
  }
}

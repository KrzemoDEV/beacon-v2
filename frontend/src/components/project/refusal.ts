import { ApiError } from "../../api/client";

/**
 * What to tell the person about a failed request: the sentence written for this refusal's `code`
 * when there is one, else the server's own message (it is meant to be shown as it is).
 */
export function refusalText(error: Error, byCode: Readonly<Record<string, string>>): string {
  if (error instanceof ApiError && error.code !== null && error.code in byCode) return byCode[error.code];
  return error.message;
}

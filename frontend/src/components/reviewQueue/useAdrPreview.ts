import { useQuery } from "@tanstack/react-query";
import { kbApi } from "../../api/kb";

export const adrPreviewKey = (slug: string, seq: number) => ["kb", slug, "adr-preview", seq] as const;

/** The ADR page accepting decision `seq` would write. Read when its overlay opens, never cached for long. */
export function useAdrPreview(slug: string, seq: number) {
  return useQuery({
    queryKey: adrPreviewKey(slug, seq),
    queryFn: () => kbApi.adrPreview(slug, seq),
    // A refusal (KB off, private entry, no KB path) is an answer, not something to retry.
    retry: false,
    gcTime: 0,
  });
}

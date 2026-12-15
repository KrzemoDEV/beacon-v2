/** A section title without the colon the agents' text ends it with. */
export function sectionTitle(title: string): string {
  return title.replace(/:\s*$/, "");
}

/**
 * A rough token count (four characters to a token): what an agent's context pays for the digest.
 * Only an estimate, so the panel says "about".
 */
export function approxTokens(chars: number): number {
  return Math.ceil(chars / 4);
}

import type { DigestPreview } from "../../api/ledger";

/** One entry line of the digest, split the way the server writes it (`ledger/digest.py: render_line`). */
export type DigestEntry =
  | {
      parsed: true;
      seq: number;
      type: string;
      status: string | null;
      trust: string;
      who: string;
      /** The entry's subject (`invoices/rounding`), when its text starts with one; else null. */
      subject: string | null;
      /** The entry's summary: its text without the subject. */
      text: string;
    }
  | { parsed: false; text: string };

// "[#117 decision/accepted · trust=human · panel] subject: summary". The server cleans every part,
// so the brackets and the " · " separators cannot come from an entry's own text.
const LINE = /^\[#(\d+) ([^ /\]]+)(?:\/([^ \]]+))? · trust=([^ ·\]]+) · ([^\]]+)\] ?(.*)$/;

/**
 * Splits a digest line for display. A line that does not match (a future format) is kept whole,
 * so nothing is lost; either way the text stays text.
 */
export function parseDigestLine(line: string): DigestEntry {
  const match = LINE.exec(line);
  if (!match) return { parsed: false, text: line };
  const [, seq, type, status, trust, who, rest] = match;
  // "subject: summary". A subject is one token (a ledger subject has no spaces); a summary that
  // merely contains a colon is left whole.
  const colon = rest.indexOf(": ");
  const subject = colon > 0 && !/\s/.test(rest.slice(0, colon)) ? rest.slice(0, colon) : null;
  const text = subject === null ? rest : rest.slice(colon + 2);
  return { parsed: true, seq: Number(seq), type, status: status ?? null, trust, who, subject, text };
}

/** A section title without the colon the agents' text ends it with. */
export function sectionTitle(title: string): string {
  return title.replace(/:\s*$/, "");
}

/** The lines of the digest before the first fence: Beacon's own header and its how-to sentence. */
export function digestHeader(preview: DigestPreview): string | null {
  const first = preview.text.split("\n", 1)[0];
  return first && !first.startsWith("<<<") ? first : null;
}

/**
 * A rough token count (four characters to a token): what an agent's context pays for the digest.
 * Only an estimate, so the panel says "about".
 */
export function approxTokens(chars: number): number {
  return Math.ceil(chars / 4);
}

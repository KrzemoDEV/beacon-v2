/** A count as the panel writes it: "4,821", whatever the browser's language (tests and screens agree). */
export function formatCount(count: number): string {
  return count.toLocaleString("en");
}

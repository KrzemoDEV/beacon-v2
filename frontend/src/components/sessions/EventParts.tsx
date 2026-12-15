/**
 * The mark of a message that was cut: a muted "…" (tooltip and a hidden
 * "(cut)" say why), placed at the end of the text it follows. The text itself
 * has no "…" of its own (`describeEvent` takes it off), so it shows once.
 */
export function CutMark() {
  return (
    <span className="cut" title="The reporter cut this message here">
      <span aria-hidden="true">{"\u2026"}</span>
      <span className="visually-hidden"> (cut)</span>
    </span>
  );
}

/** A file path: the directory muted, the file name strong. */
export function PathText({ path }: { path: { dir: string; name: string } }) {
  return (
    <span className="path mono">
      {path.dir && <span className="path-dir">{path.dir}</span>}
      <strong className="path-name">{path.name}</strong>
    </span>
  );
}

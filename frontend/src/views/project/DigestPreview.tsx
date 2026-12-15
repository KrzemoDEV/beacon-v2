import { useState } from "react";
import { useDigestPreview } from "../../ledger";

// The server's budget bounds (backend/src/beacon/ledger/digest.py).
const MIN_BUDGET = 500;
const MAX_BUDGET = 10_000;

/**
 * Exactly the text every agent gets at session start: shared entries only,
 * never a private one. Previewing moves nobody's "seen up to" cursor.
 */
export function DigestPreview({ slug }: { slug: string }) {
  const [budget, setBudget] = useState(6000);
  const query = useDigestPreview(slug, budget);

  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">Digest preview</h2>
        <span className="spacer" />
        <div className="row-form">
          <label>
            Budget{" "}
            <select value={budget} onChange={(e) => setBudget(Number(e.target.value))}>
              {[MIN_BUDGET, 2000, 5000, 6000, 8000, MAX_BUDGET].map((b) => (
                <option key={b} value={b}>
                  {b} characters
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
      {query.error && <p role="alert">{query.error.message}</p>}
      {query.isPending && <p className="empty">Loading…</p>}
      {query.data !== undefined && (
        <>
          <p className="hint">
            {query.data.length} of {budget} characters.
          </p>
          <pre className="text mono digest" aria-label="Digest">
            {query.data}
          </pre>
        </>
      )}
    </div>
  );
}

"""Status buckets: which entries "need you", are "accepted", "rejected",
"hidden" or "decided".

The panel's status filter on the entry list and its type × status counts
both build their SQL from the fragments here, so a count always equals the
length of the list it labels. Each fragment is a condition on ``t``, a row
of ``queries.entries_sql`` (the entry columns plus the ``retracted`` and
``quarantined`` flags), and uses the bind parameters ``:pid`` (the project)
and ``:vis`` (the visibilities the reader may load) that every such query
already has.

The buckets:

* ``hidden``: retracted, or from a quarantined source. It wins over every
  other bucket, so the others all start with "not hidden".
* ``needs_you``: the proposal waiting in a subject's pending slot
  (``ledger_current.pending_seq``), the one the review queue shows.
* ``accepted`` / ``rejected``: a decision or convention with that status
  (a human's verdict, or the knowledge base's own ending).
* ``decided``: a proposal a human already gave a verdict on (an
  ``accepted`` or ``rejected`` entry with ``trust='human'`` supersedes it),
  the same rule as ``queries.verdicts``.

An entry in none of them (another type, a proposal a newer one displaced, a
``superseded`` decision) counts only under "all".
"""

from typing import Literal, assert_never, get_args

from beacon.ledger.schema import DECIDABLE

StatusBucket = Literal["needs_you", "accepted", "rejected", "hidden", "decided"]
STATUS_BUCKETS: tuple[StatusBucket, ...] = get_args(StatusBucket)

HIDDEN = "(t.retracted OR t.quarantined)"
_DECIDABLE = "t.type IN ({})".format(", ".join(f"'{t}'" for t in sorted(DECIDABLE)))

# Uncorrelated subqueries (they do not refer to ``t``): Postgres runs each once
# and probes the result as a hash, instead of once per row.
_PENDING_SEQS = (
    "SELECT c.pending_seq FROM ledger_current c "
    "WHERE c.project_id = :pid AND c.pending_seq IS NOT NULL"
)
_VERDICT_TARGETS = (
    "SELECT unnest(v.supersedes) FROM ledger v WHERE v.project_id = :pid "
    "AND v.status IN ('accepted', 'rejected') AND v.trust = 'human' "
    "AND v.visibility = ANY(:vis)"
)
# A verdict is written by the panel user, so it never matches a quarantine;
# a retraction is the only way it can be hidden.
_VERDICT_NOT_RETRACTED = (
    " AND NOT EXISTS (SELECT 1 FROM ledger_retracted r "
    "WHERE r.project_id = :pid AND r.entry_id = v.id)"
)

# A question with no answer the reader can see (a retracted answer does not
# count). The digest's "open questions" use the same rule.
UNANSWERED = (
    f"t.type = 'question' AND NOT {HIDDEN} AND NOT EXISTS (SELECT 1 FROM ledger a "
    "WHERE a.project_id = :pid AND a.answers = t.id AND a.visibility = ANY(:vis) "
    "AND NOT EXISTS (SELECT 1 FROM ledger_retracted r "
    "WHERE r.project_id = a.project_id AND r.entry_id = a.id))"
)


def bucket_sql(bucket: StatusBucket, *, include_hidden: bool) -> str:
    """The condition for one bucket.

    ``include_hidden``: whether the reader sees hidden entries. A reader who
    does (the panel) counts a proposal as decided even when its verdict was
    retracted later, as the review queue does; any other reader needs a
    verdict it can see, so it never learns of a hidden one.
    """
    visible = f"NOT {HIDDEN}"
    match bucket:
        case "hidden":
            return HIDDEN
        case "needs_you":
            pending = f"t.status = 'proposed' AND t.seq IN ({_PENDING_SEQS})"
            return f"{visible} AND {_DECIDABLE} AND {pending}"
        case "accepted":
            return f"{visible} AND {_DECIDABLE} AND t.status = 'accepted'"
        case "rejected":
            return f"{visible} AND {_DECIDABLE} AND t.status = 'rejected'"
        case "decided":
            targets = _VERDICT_TARGETS + ("" if include_hidden else _VERDICT_NOT_RETRACTED)
            return f"{visible} AND t.status = 'proposed' AND t.id IN ({targets})"
        case _:
            assert_never(bucket)


def any_bucket_sql(buckets: tuple[StatusBucket, ...], *, include_hidden: bool) -> str:
    """Entries in at least one of ``buckets``."""
    parts = [f"({bucket_sql(b, include_hidden=include_hidden)})" for b in buckets]
    return "(" + " OR ".join(parts) + ")"

"""Reviews of pull requests (docs/github.md).

The operator's side:

* ``service.py``: the page (the pull request's files, read live from
  GitHub) and what every action shares: the pull request, read and
  written back, and the bounds of the operator's input.
* ``drafts.py``: the operator's line-comment drafts.
* ``findings.py``: dismissing what a reviewer found, and sending it on.
* ``submit.py``, ``merge.py``: the verdict on GitHub, and the merge.
* ``consult.py``: asking the session that did the work about a line.
* ``listing.py``: the list of pull requests.

The sessions' side: ``mcp_tools.py``, which only reads.

The reviewers' side, on the operator's machines:

* ``runs.py``: starting reviews and sending them to a machine; ``run_rows.py``:
  how a run moves; ``jobs.py``: the worker's rounds.
* ``brief.py``, ``prompt.py``, ``bundle.py``: what a reviewer is told and given.
* ``results.py``: what it reports.

A reviewer only finds; the operator alone decides. Nothing reaches GitHub until
the operator submits a review.
"""

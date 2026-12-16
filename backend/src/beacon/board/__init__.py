"""The Board: tasks queued for sessions, leased to one session at a time.

* ``tasks.py``, ``leases.py``, ``permissions.py``: every write, with its
  rules and audit rows: tasks (create, file, edit, list), their leases
  (assign, claim, release, status, report, criteria) and tool permissions
  (answer_permission, revoke). HTTP routes, the MCP tools, the worker and
  chat actions all call them.
* ``deletion.py``: deleting a task, refused while anything still works on it.
* ``directives.py``: the outbox, how a brief reaches a running session.
* ``branches.py``: a task's repository, base branch and own branch.
* ``messages.py``: the operator's replies to a session, through the outbox.
* ``grants.py``: tool grants, allow-only and short-lived.
* ``hookout.py``: the two hook-response contributors.
* ``sweep.py``: the lease sweep job.
* ``mcp_tools.py``: the ``task_list``, ``task_claim``, ``task_report`` and
  ``task_create`` MCP tools.

Design and safety notes: ``docs/board.md``.
"""

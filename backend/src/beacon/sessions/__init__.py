"""Agent sessions as the panel and the chat see them.

* ``views.py``: the response models (summary, detail, events, counts) and how
  to build them from rows.
* ``service.py``: summaries in batches, the panel announcement and the alert
  acknowledgement shared by the panel route and the chat's ``ack_session``.
* ``clauses.py``: the SQL spellings of "stale" and "alerting" and the counts
  built on them, which agree with ``domain/status`` row for row.
"""

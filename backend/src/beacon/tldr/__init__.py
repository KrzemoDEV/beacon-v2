"""Summaries of long texts, in Polish and English (docs/summaries.md).

``sources`` reads the text a summary is of, ``content`` holds the shape of a
summary and its caps, ``prompts`` is the model's side, ``service`` the writes
the routes call, and ``jobs`` the worker side.

"tldr" in the code, because "summarize" is taken twice: by the chat's folding
of old messages (``ai/summaries.py``) and by the session list
(``sessions/service.py``). The panel says "Summarize".
"""

"""Execution specs: a model's plan for a task, written before a session takes it.

See ``docs/specs.md``. ``content`` holds the shapes and caps, ``tiers`` the
model tiers (pure, read by ``config``), ``store`` the rows the board reads
(no import of the board, so ``board.service`` can use it), ``service`` the
writes the routes call, and ``jobs`` the worker side.
"""

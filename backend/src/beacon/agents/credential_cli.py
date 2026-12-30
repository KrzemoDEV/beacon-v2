"""``beacon-agent-credential``: issue or revoke a machine agent's credential.

For the operator, inside the container (it reads the same settings as the app):

    docker compose exec app beacon-agent-credential issue studio
    docker compose exec app beacon-agent-credential revoke studio

``issue`` prints the new credential on stdout, once; Beacon keeps only its
hash. Store it on the machine with ``beacon-agent set-token``. Audited as
``human``/``cli``, like ``beacon-agent-dispatch``.
"""

import argparse
import asyncio
import sys

from sqlalchemy import or_, select

from beacon.agents import credentials
from beacon.agents.cli import CLI
from beacon.clock import utcnow
from beacon.config import get_settings
from beacon.db import create_engine, create_session_factory
from beacon.models import Machine


async def run(command: str, machine: str) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            machine_id = await db.scalar(
                select(Machine.machine_id).where(
                    or_(Machine.machine_id == machine, Machine.name == machine),
                    Machine.revoked_at.is_(None),
                )
            )
            if machine_id is None:
                print(f"no live machine {machine!r}", file=sys.stderr)
                return 2
            if command == "issue":
                row, token = await credentials.issue(db, machine_id, CLI, utcnow())
                await db.commit()
                print(token)
                print(
                    f"The agent credential of {row.name}, shown once. On that machine, run "
                    "`beacon-agent set-token` and paste it.",
                    file=sys.stderr,
                )
            else:
                row = await credentials.revoke(db, machine_id, CLI, utcnow())
                await db.commit()
                print(f"{row.name} has no agent credential now; its reporter goes on.")
        return 0
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="beacon-agent-credential", description=__doc__)
    parser.add_argument("command", choices=["issue", "revoke"])
    parser.add_argument("machine", help="machine name or id")
    args = parser.parse_args(argv)
    sys.exit(asyncio.run(run(args.command, args.machine)))

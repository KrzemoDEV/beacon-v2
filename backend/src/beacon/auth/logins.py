"""Server-side logout: the logins revoked before their cookie expired.

A login cookie is valid when its signature is right, it has not expired
(``cookies.verify``) and its nonce is not listed here.
"""

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.cookies import Login
from beacon.models import RevokedLogin


async def is_revoked(db: AsyncSession, login: Login) -> bool:
    found = await db.scalar(select(RevokedLogin.login_id).where(RevokedLogin.login_id == login.id))
    return found is not None


async def revoke(db: AsyncSession, login: Login, now: datetime) -> None:
    """List ``login`` until its cookie expires (the caller commits).

    Rows whose cookie has expired since are deleted on the way: such a cookie
    is refused anyway, so the table holds only logins that could still be used.
    """
    await db.execute(delete(RevokedLogin).where(RevokedLogin.expires_at <= now))
    expires_at = datetime.fromtimestamp(login.expires_at, UTC)
    if expires_at > now:
        # A second logout with the same cookie (two tabs) lists it once.
        await db.execute(
            insert(RevokedLogin)
            .values(login_id=login.id, expires_at=expires_at)
            .on_conflict_do_nothing()
        )

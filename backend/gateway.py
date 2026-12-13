"""Loopback HTTP service for system nginx. Reuse the primary subscription router."""

import asyncio
from urllib.parse import urlsplit

from fastapi import FastAPI, Response
from sqlalchemy import select

from .connect import allowed_upstream, origin, router
from .core import db, now, reveal
from .schema import subs, users

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
app.include_router(router)


@app.get("/api/connect/health")
async def health():
    if not origin():
        return Response(status_code=503)
    async with db.connect() as d:
        await d.scalar(select(subs.c.id).limit(1))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


async def preflight():
    if not origin():
        raise SystemExit("Проверьте SUBSCRIPTION_PUBLIC_ORIGIN")
    q = (
        select(subs.c.link)
        .join(users)
        .where(
            ~users.c.blocked,
            subs.c.status == "active",
            subs.c.end > now(),
            ~subs.c.transition,
            subs.c.link != "",
        )
    )
    unknown = set()
    async with db.connect() as d:
        async for encrypted in await d.stream_scalars(q):
            raw = reveal(encrypted)
            if not allowed_upstream(raw):
                host = urlsplit(raw).hostname or ""
                unknown.add(
                    host
                    if host.isascii() and all(c.isalnum() or c in ".-" for c in host)
                    else "?"
                )
    if unknown:
        raise SystemExit(
            "Проверьте SUBSCRIPTION_UPSTREAM_HOSTS в .env. Обнаружены домены "
            + ", ".join(sorted(unknown))
        )


if __name__ == "__main__":
    asyncio.run(preflight())

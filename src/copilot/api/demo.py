"""Tenants' screens at their own address, `/tenant/<home id>/`, so one laptop can show them all.

A tenant's screen is normally connected once, with a code. Staff who are signed in can open the
address of a home that is on Demo. With `--demo` anyone who has the link can open every home, on
Live too: that is for the online version, so it must never be used where people really live.
"""

from __future__ import annotations

import secrets

from starlette.responses import RedirectResponse

PREFIX = "/tenant/"


def passcode() -> str:
    """New at every start, and shown on the sign-in page of a demo. Never the one from `.env`."""
    return f"demo-{secrets.randbelow(900000) + 100000}"


class TenantAddresses:
    """`/tenant/flat-101/api/home` is `/api/home` for that home. It opens no staff pages."""

    def __init__(self, app, homes, demo: bool = False):
        self.app, self.homes, self.demo = app, set(homes), demo

    async def __call__(self, scope, receive, send):
        if self.demo and scope["type"] == "http" and scope["path"] == "/":
            return await RedirectResponse("/dashboard/")(scope, receive, send)
        if scope["type"] == "http" and scope["path"].startswith(PREFIX):
            home_id, slash, rest = scope["path"][len(PREFIX):].partition("/")
            if home_id in self.homes:
                if not slash:
                    return await RedirectResponse(f"{PREFIX}{home_id}/")(scope, receive, send)
                path = f"/{rest}"
                scope = scope | {"path": path, "raw_path": path.encode(),
                                 "state": {**scope.get("state", {}), "address_home": home_id}}
        await self.app(scope, receive, send)

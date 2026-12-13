import asyncio
import getpass
import sys

import pyotp
from argon2 import PasswordHasher

from backend.core import add, db, env, one, require, seal
from backend.schema import admins, audit, roles, users


async def main():
    tg = int(sys.argv[1])
    require(str(tg) in env("ADMIN_IDS", "").split(","))
    pw = getpass.getpass("Пароль (от 14 символов): ")
    require(len(pw) >= 14)
    otp = pyotp.random_base32()
    print("Добавьте вручную в приложение TOTP:", otp)
    require(pyotp.TOTP(otp).verify(getpass.getpass("Проверочный код: ")))
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == tg)
        require(u, "Сначала /start")
        for role in ["owner", "support"]:
            if not await one(d, roles, roles.c.role == role):
                await add(d, roles, role=role)
        r = await one(
            d, roles, roles.c.role == ("support" if "support" in sys.argv else "owner")
        )
        await add(
            d,
            admins,
            uid=u.id,
            role_id=r.id,
            password=PasswordHasher().hash(pw),
            otp=seal(otp),
        )
        await add(d, audit, uid=u.id, action="bootstrap")


asyncio.run(main())

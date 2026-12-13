from pathlib import Path
from struct import unpack

from sqlalchemy import select

from backend.schema import assets

root = Path("assets")
files = {p.name for p in root.glob("*.png")}
# 01–27 are screens. Never let a same-named icon win by filesystem order.
images = {}
for path in sorted(root.glob("[0-9][0-9]_*.png")):
    number, key = path.stem.split("_", 1)
    if 28 <= int(number) <= 49:
        images["icon_" + key] = path.name
        if key == "logo":
            images[key] = path.name
    else:
        images[key] = path.name


def wide(name):
    with (root / name).open("rb") as f:
        header = f.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    width, height = unpack(">II", header[16:])
    return height > 0 and width >= 2 * height


banners = {f for f in files if wide(f)}


def valid(section, name):
    return (
        section in images
        and name in files
        and (images[section] not in banners or name in banners)
    )


images.update(
    {
        k: k + ".png"
        for k in [
            "avatar",
            "profile",
            "buy",
            "plans",
            "subscriptions",
            "payment",
            "home",
        ]
    }
)


async def manifest(d):
    return images | {
        x.section: x.file
        for x in (await d.execute(select(assets)))
        if valid(x.section, x.file)
    }

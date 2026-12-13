from pathlib import Path

from sqlalchemy import select

from backend.schema import assets

root = Path("assets")
files = {p.name for p in root.glob("*.png")}
images = {p.stem[3:]: p.name for p in root.glob("[0-9][0-9]_*.png")}
images["settings"] = "24_settings.png"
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
        x.section: x.file for x in (await d.execute(select(assets))) if x.file in files
    }

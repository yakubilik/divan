"""A notification on the admin's phone, in the site's words.

    push_admin.py SOURCE SECTION KEY [name=value ...]

The title and body are SECTION.KEY_title and SECTION.KEY_body of the installed
messages (/etc/divan-people/messages.json, which `divan-people install` copies
from the site pack; English when the pack says nothing), with the {name}
fields filled in. KEY "" means plain "title" and "body". Prints the line it
sent, then sends it to every device of the admin's daemon that has a push
token. Run with the admin's daemon Python and DIVAN_HOME set to the admin's.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sitepack  # noqa: E402


def words(section: str, key: str, values: dict) -> tuple:
    m = sitepack.read_messages().get(section, {})
    t, b = (f"{key}_title", f"{key}_body") if key else ("title", "body")
    return sitepack.fill(m.get(t, ""), **values), sitepack.fill(m.get(b, ""), **values)


def main(argv: list) -> int:
    source, section, key = argv[:3]
    values = dict(a.split("=", 1) for a in argv[3:] if "=" in a)
    title, body = words(section, key, values)
    print(f"push: {title} - {body}", flush=True)
    from divan.config import Config
    from divan.push import send_push
    cfg = Config.load()
    tokens = [d.push_token for d in cfg.devices.values() if getattr(d, "push_token", None)]
    asyncio.run(send_push(tokens, title, body, {"source": source}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

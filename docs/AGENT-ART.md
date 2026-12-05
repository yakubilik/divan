# Agent art

The pictures an agent is drawn with on the panel's roster and the phone's
come from the daemon, not from either client. The daemon ships a set of
defaults (`daemon/divan/agent_art/`, Skola Labs' Evren students; see
[NOTICE.md](../NOTICE.md)), and each computer may lay a pack of its own over
them. Both clients ask the daemon for the list (`agent.looks`) and fetch each
picture from it (`GET /agent-art`, [PROTOCOL.md](PROTOCOL.md)).

## Where the pack goes

```
<DIVAN_HOME>/agent-art/          ~/.divan/agent-art/ on most computers
```

It is the owner's folder: no update writes there, and the repository never
sees it. Each person's daemon (`DIVAN_HOME`) has its own. It is read on every
ask, so there is nothing to restart: the next time the roster is loaded the
version changes and both clients fetch the new pictures.

## Replacing a picture

Put a PNG in the folder with the default's file name. That one picture is
replaced; every other stays the default.

| look | files |
|---|---|
| `doctor`, `engineer` (posed) | `<id>-face.png`, `<id>-front.png` (thinking), `<id>-back.png` (a routine running), `<id>-walk-front.png` (news), `head-<id>.png` |
| `avatar-1` … `avatar-8` (one picture) | `<id>.png`, `head-<id>.png` |

The characters are drawn on a 96×128 frame (3:4) with the figure standing on
the bottom edge, and the heads square; pixel art at those sizes stays crisp.

## Adding a look

A `looks.json` in the folder names new looks, or renames a default:

```json
{
  "looks": [
    {"id": "pirate", "label": "Pirate", "poses": ["face", "front", "back", "walk-front"]},
    {"id": "robot", "label": "Robot"}
  ]
}
```

- `id`: lower-case letters, digits and dashes, at most 40. It is what an agent
  stores as its `character`.
- `label`: what the look picker calls it. Defaults to the id.
- `poses`: leave it out for a look drawn in one picture (`<id>.png`). With it,
  each pose is `<id>-<pose>.png`; `face` is required, and a pose the look has
  no picture for is drawn with `face`.
- `head-<id>.png` is the face in a list; without it the whole figure is used.

New looks come after the defaults, in the order the manifest lists them.

## What is ignored

Nothing in a pack can take the roster down: a manifest that is not JSON or not
this shape is ignored (the defaults and any replaced pictures still apply), a
look with a bad id or without its `face` picture is skipped, and a file that is
not a PNG, is larger than 4 MB, or is a symbolic link is not used — the
default of that name is. Only file names the list hands out are ever served.

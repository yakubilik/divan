# The relay

One file, for a server of your own. It joins a phone that is away from home to
the link door on your computer, and cannot read what it carries. What it is and
exactly what it sees is in [`docs/LINK.md`](../docs/LINK.md).

You do not need this if your phone and computer share a tailnet, or only ever
meet on the same Wi-Fi.

## Run it

Any machine both the phone and the computer can reach: the smallest VPS there
is will do. Python 3.11 or newer.

```bash
pip install "cryptography>=42"
python divan_relay.py --name your.server:8793 --allow <fingerprint>
```

or

```bash
docker build -t divan-relay .
docker run -d --restart unless-stopped -p 8793:8793 divan-relay \
  --name your.server:8793 --allow <fingerprint>
```

`--name` is the address computers are told to dial, exactly as it will be
written in their `link_relay`. A computer signs that name when it registers,
and the relay refuses a proof made for any other, so one relay cannot pass
itself off as your computer at another.

`<fingerprint>` is the `fp` in the link `divan pair --link` prints, one per
computer that may use this relay; each is 64 hex characters. Leave `--allow`
out altogether and the relay carries for any daemon that can reach it, which
on the open internet means for strangers too. (`--allow` with nothing after it
is an error, not "everybody".)

Open the port in the server's firewall, then on the computer:

```toml
# ~/.divan/config.toml
link = true
link_relay = "your.server:8793"
```

Restart the daemon and pair with `divan pair --link`.

## What it keeps

Nothing on disk. In memory: which daemons are connected, by fingerprint, and
the connections it is carrying. Its log names a daemon by the first eight
characters of its fingerprint and the address it came from, and says nothing
about phones.

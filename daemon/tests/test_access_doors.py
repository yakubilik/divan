"""One daemon behind two Access applications on two Cloudflare accounts: a
token from either door passes for a listed mail, one from anywhere else does
not, and each team's keys are kept rather than refetched at every switch."""
import asyncio
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from divan.config import Config
from divan.security import AccessRefused, TunnelAccess

KEYS = {team: rsa.generate_private_key(public_exponent=65537, key_size=2048) for team in ("one", "two", "evil")}


def jwks(team):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEYS[team].public_key()))
    return {"keys": [{**jwk, "kid": f"k-{team}", "alg": "RS256"}]}


def token(team, aud, mail="p@x.com", signer=None):
    claims = {"iss": f"https://{team}.cloudflareaccess.com", "aud": aud, "email": mail,
              "exp": int(time.time()) + 600}
    return jwt.encode(claims, KEYS[signer or team], algorithm="RS256", headers={"kid": f"k-{team}"})


def access():
    fetched = []

    async def fetch(url):
        fetched.append(url)
        return jwks(url.split("//")[1].split(".")[0])
    return TunnelAccess(fetch=fetch), fetched


def doors(**over):
    cfg = Config(tunnel_access_team="One", tunnel_access_aud="aud1",
                 tunnel_access_emails=["P@x.com"], tunnel_access_doors=["two:aud2"])
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg.tunnel_access()


def test_config_lists_every_door():
    assert doors() == ([("one", "aud1"), ("two", "aud2")], {"p@x.com"})
    assert doors(tunnel_access_doors=["https://two.cloudflareaccess.com:aud2"])[0][1] == ("two", "aud2")
    assert doors(tunnel_access_doors=[]) == ([("one", "aud1")], {"p@x.com"})
    assert doors(tunnel_access_team="", tunnel_access_aud="") == ([("two", "aud2")], {"p@x.com"})


def test_a_token_from_either_door_passes_and_keys_are_kept():
    a, fetched = access()
    want = doors()
    for _ in range(2):
        assert asyncio.run(a.email_from(token("one", "aud1"), *want)) == "p@x.com"
        assert asyncio.run(a.email_from(token("two", "aud2"), *want)) == "p@x.com"
    assert len(fetched) == 2


@pytest.mark.parametrize("tok", [
    token("evil", "aud1"),                 # a team that is no door
    token("two", "aud1"),                  # the other door's aud
    token("two", "aud2", mail="q@x.com"),  # a mail off the list
    token("two", "aud2", signer="evil"),   # not signed by the team it names
    "",
])
def test_anything_else_is_refused(tok):
    a, _ = access()
    with pytest.raises(AccessRefused):
        asyncio.run(a.email_from(tok, *doors()))


def test_one_door_behaves_as_before():
    a, _ = access()
    want = doors(tunnel_access_doors=[])
    assert asyncio.run(a.email_from(token("one", "aud1"), *want)) == "p@x.com"
    with pytest.raises(AccessRefused):
        asyncio.run(a.email_from(token("two", "aud2"), *want))

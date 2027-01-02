"""Relay lifecycle checks with in-memory streams and a disposable identity."""
import asyncio
import base64
import datetime
import hashlib
import importlib.util
import selectors
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

spec = importlib.util.spec_from_file_location(
    "review_relay", Path(__file__).resolve().parents[2] / "relay" / "divan_relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


@pytest.mark.parametrize("cancel", [False, True])
def test_registration_ack_failure_releases_host(cancel):
    async def run():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "dummy")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(1)
                .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
                .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER))
        reader = asyncio.StreamReader()
        registered = asyncio.Event()
        fail_write = asyncio.Event()
        class Writer:
            def write(self, data):
                if data.startswith(b"NONCE"):
                    signature = key.sign(relay.PROOF_CONTEXT + b"dummy:8793:" + data.split()[1],
                                         ec.ECDSA(hashes.SHA256()))
                    reader.feed_data(b"PROOF " + base64.b64encode(cert) + b" "
                                     + base64.b64encode(signature) + b"\n")
                else:
                    registered.set()
            async def drain(self):
                if registered.is_set():
                    if cancel:
                        await asyncio.Event().wait()
                    await fail_write.wait()
                    raise ConnectionError("dummy writer closed")
        service = relay.Relay()
        task = asyncio.create_task(service._host(
            b"dummy:8793", reader, Writer(), "dummy", lambda: None,
            asyncio.get_running_loop().time() + 1))
        await registered.wait()
        assert hashlib.sha256(cert).hexdigest() in service.hosts
        if cancel:
            task.cancel()
        else:
            fail_write.set()
        with pytest.raises(asyncio.CancelledError if cancel else ConnectionError):
            await task
        assert not service.hosts
    asyncio.run(run())


def test_both_drains_are_bounded_by_shared_idle_deadline():
    async def run():
        readers = [asyncio.StreamReader(), asyncio.StreamReader()]
        for reader in readers:
            reader.feed_data(b"dummy")
        cancelled = []
        class Writer:
            def write(self, data):
                pass
            async def drain(self):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.append(True)
        await asyncio.wait_for(relay.splice(readers[0], Writer(), readers[1], Writer(), .03), .5)
        assert len(cancelled) == 2
    asyncio.run(run())


class SkippedWaits(selectors.DefaultSelector):
    """The loop's clock moves by exactly what it would have waited, so a loaded machine
    cannot stretch a 10 ms read past a 40 ms idle limit."""
    now = 0.0

    def select(self, timeout=None):
        self.now += timeout or 0
        return super().select(0)


def _loop_on_its_own_clock():
    waits = SkippedWaits()
    loop = asyncio.SelectorEventLoop(waits)
    loop.time = lambda: waits.now
    return loop


def test_progressing_one_way_transfer_outlives_idle_interval():
    async def run():
        idle = .04
        silent = asyncio.StreamReader()
        class Download:
            count = 0
            async def read(self, size):
                await asyncio.sleep(.01)
                self.count += 1
                return b"dummy" if self.count <= 20 else b""
        class Writer:
            data = b""
            def write(self, data):
                self.data += data
            async def drain(self):
                await asyncio.sleep(.001)
        destination = Writer()
        await asyncio.wait_for(relay.splice(Download(), Writer(), silent, destination, idle), 1)
        assert destination.data == b"dummy" * 20
    with asyncio.Runner(loop_factory=_loop_on_its_own_clock) as runner:
        runner.run(run())


def _client_hello(fp: str) -> tuple[bytes, bytes]:
    sni = f"{fp[:32]}.{fp[32:]}{relay.NAME_SUFFIX}".encode("ascii")
    sni_entry = b"\x00" + len(sni).to_bytes(2, "big") + sni
    sni_ext = (0).to_bytes(2, "big") + (len(sni_entry) + 2).to_bytes(2, "big") + len(sni_entry).to_bytes(2, "big") + sni_entry
    body = (
        b"\x03\x03" + b"\x00" * 32 + b"\x00"
        + (2).to_bytes(2, "big") + b"\x13\x01"
        + b"\x01\x00"
        + len(sni_ext).to_bytes(2, "big") + sni_ext
    )
    hello = b"\x01" + len(body).to_bytes(3, "big") + body
    head = b"\x16\x03\x01" + len(hello).to_bytes(2, "big")
    return head, hello


def test_parked_caps_and_busiest_eviction(monkeypatch):
    monkeypatch.setattr(relay, "PARKED_PER_SOURCE", 2)
    monkeypatch.setattr(relay, "PARKED_PER_HOST", 3)
    monkeypatch.setattr(relay, "PARKED_MAX", 4)
    monkeypatch.setattr(relay, "HELLO_S", 5)

    class Transport:
        def is_closing(self):
            return True
        def get_write_buffer_size(self):
            return 0
        def abort(self):
            pass

    class MemWriter:
        def __init__(self):
            self.sent = bytearray()
            self.lines = asyncio.Queue()
            self.transport = Transport()
        def write(self, data):
            self.sent.extend(data)
            if data.startswith(b"CONN "):
                self.lines.put_nowait(data.decode().split()[1])
        async def drain(self):
            pass
        def close(self):
            pass
        async def wait_closed(self):
            pass

    async def run():
        service = relay.Relay()
        qa_fp, qb_fp, live_fp = "a" * 64, "b" * 64, "c" * 64
        qa_w, qb_w, live_w = MemWriter(), MemWriter(), MemWriter()
        service.hosts[qa_fp] = relay.Host(qa_fp, qa_w)
        service.hosts[qb_fp] = relay.Host(qb_fp, qb_w)
        service.hosts[live_fp] = relay.Host(live_fp, live_w)

        def call(fp: str, addr: str, extra: bytes = b""):
            head, hello = _client_hello(fp)
            r = asyncio.StreamReader()
            r.feed_data(hello + extra)
            if not extra:
                r.feed_eof()
            w = MemWriter()
            t = asyncio.create_task(service._phone(
                head, r, w, addr, lambda: None, asyncio.get_running_loop().time() + 5))
            return t, r, w

        # Per-source cap: one source parks 2 calls across 2 quiet daemons; 3rd is refused.
        t1, _, w1 = call(qa_fp, "198.51.100.1")
        cid1 = await asyncio.wait_for(qa_w.lines.get(), 1)
        t2, _, w2 = call(qb_fp, "198.51.100.1")
        await asyncio.wait_for(qb_w.lines.get(), 1)
        t_src, _, w_src = call(qb_fp, "198.51.100.1")
        await asyncio.wait_for(t_src, 1)
        assert bytes(w_src.sent) == relay.ALERT_UNKNOWN_NAME

        # Per-daemon cap: quiet daemon qa reaches 3 parked calls; 4th from a new source is refused.
        t3, _, _ = call(qa_fp, "198.51.100.2")
        await asyncio.wait_for(qa_w.lines.get(), 1)
        t4, _, _ = call(qa_fp, "198.51.100.3")
        await asyncio.wait_for(qa_w.lines.get(), 1)
        t_host, _, w_host = call(qa_fp, "198.51.100.4")
        await asyncio.wait_for(t_host, 1)
        assert bytes(w_host.sent) == relay.ALERT_UNKNOWN_NAME

        # Global cap (4) is now full (3 on qa, 1 on qb). A newcomer for live_fp
        # evicts qa's oldest call (cid1) and gets spliced with live_fp.
        assert len(service.parked) == 4 and cid1 in service.parked
        t_live, r_live, w_live = call(live_fp, "203.0.113.9", extra=b"ping")
        r_live.feed_eof()
        live_cid = await asyncio.wait_for(live_w.lines.get(), 1)
        assert cid1 not in service.parked
        await asyncio.wait_for(t1, 1)
        assert bytes(w1.sent) == relay.ALERT_UNKNOWN_NAME

        d_reader = asyncio.StreamReader()
        d_reader.feed_data(b"pong")
        d_reader.feed_eof()
        d_writer = MemWriter()
        await asyncio.wait_for(service._accept(live_cid, d_reader, d_writer, lambda: None), 1)
        await asyncio.wait_for(t_live, 1)
        head, hello = _client_hello(live_fp)
        assert bytes(d_writer.sent) == head + hello + b"ping"
        assert bytes(w_live.sent) == b"pong"

        for cid in list(service.parked):
            fetched, *_ = service.parked.pop(cid)
            fetched.set_exception(asyncio.TimeoutError())
        for t in (t2, t3, t4):
            try:
                await asyncio.wait_for(t, 1)
            except asyncio.TimeoutError:
                pass
        assert not service.parked
        assert all(h.open == 0 and not h.by_source for h in service.hosts.values())

    asyncio.run(run())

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

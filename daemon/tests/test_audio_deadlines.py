"""Audio deadlines release requests while workers retain their own inputs."""
import asyncio
import threading

import pytest

from divan import server, transcribe, workers
from test_runtime_revision import upload_server, upload, multipart


def test_voice_processing_does_not_hold_upload_capacity(upload_server, monkeypatch):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        async def transcript(path):
            entered.set()
            await release.wait()
            return {"text": "Dummy"}
        monkeypatch.setattr(server, "transcribe", transcript)
        monkeypatch.setattr(server, "peaks", lambda _: None)
        def part(name):
            return multipart(b"dummy").replace(b"note.txt", name)
        voices = [asyncio.create_task(upload(upload_server, [part(b"voice.wav")])) for _ in range(2)]
        try:
            await asyncio.wait_for(entered.wait(), 1)
            status, _, _ = await asyncio.wait_for(upload(upload_server, [part(b"photo.png")]), .2)
            assert status == 200 and not upload_server._uploads.locked()
        finally:
            release.set()
            await asyncio.gather(*voices)
    asyncio.run(run())


@pytest.mark.parametrize("cancel", [False, True])
def test_voice_timeout_or_cancel_preserves_private_worker_input(tmp_path, monkeypatch, cancel):
    source = tmp_path / "voice.wav"
    source.write_bytes(b"dummy recording")
    entered, finish = threading.Event(), threading.Event()
    paths, reads = [], []
    def slow(path, prompt):
        paths.append(path)
        entered.set()
        assert finish.wait(3)
        reads.append(path.read_bytes())
        return {"text": "Dummy"}
    monkeypatch.setattr(transcribe, "available", lambda: True)
    monkeypatch.setattr(transcribe, "_backend", lambda: "mlx")
    monkeypatch.setattr(transcribe, "_transcribe_sync", slow)
    wait_for = asyncio.wait_for
    monkeypatch.setattr(transcribe.asyncio, "wait_for", lambda aw, timeout: wait_for(aw, .05))
    async def run():
        task = asyncio.create_task(transcribe.transcribe(source))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            if cancel:
                task.cancel()
            done, _ = await asyncio.wait({task}, timeout=.3)
            assert done, "The model thread must not delay the request deadline"
            if cancel:
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                assert await task is None
            source.unlink()
            assert paths[0] != source and paths[0].exists()
            assert await workers.run(lambda: True)
        finally:
            finish.set()
            await asyncio.gather(task, return_exceptions=True)
            # Worker cleanup completes independently of the expired request.
            for _ in range(100):
                if reads and not paths[0].exists():
                    break
                await asyncio.sleep(.005)
        assert reads == [b"dummy recording"]
        assert not paths[0].exists()
    asyncio.run(run())


@pytest.mark.parametrize("stage", ["available", "pcm"])
def test_dictation_deadline_includes_backend_probe(monkeypatch, stage):
    entered, finish = threading.Event(), threading.Event()
    def slow(*args):
        entered.set()
        assert finish.wait(3)
        return True
    monkeypatch.setattr(transcribe, "available", slow if stage == "available" else lambda: True)
    monkeypatch.setattr(transcribe, "pcm", slow if stage == "pcm" else
                        lambda *a: pytest.fail("Timed-out work must not start"))
    wait_for = asyncio.wait_for
    monkeypatch.setattr(transcribe.asyncio, "wait_for", lambda aw, timeout: wait_for(aw, .03))
    async def run():
        task = asyncio.create_task(transcribe.dictate(b"dummy"))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            done, _ = await asyncio.wait({task}, timeout=.2)
            assert done and await task is None
        finally:
            finish.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_expired_audio_keeps_one_model_worker_and_bounded_admission(monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    calls = []
    def slow(index):
        calls.append(index)
        entered.set()
        assert finish.wait(3)
    async def run():
        jobs = [asyncio.create_task(transcribe._audio_work(slow, index, timeout=.05))
                for index in range(workers.LIMIT * 3)]
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            done, _ = await asyncio.wait(jobs, timeout=.3)
            assert len(done) == len(jobs)
            results = await asyncio.gather(*jobs, return_exceptions=True)
            assert sum(isinstance(result, TimeoutError) for result in results) == workers.LIMIT
            assert sum(result is None for result in results) == workers.LIMIT * 2
            await asyncio.sleep(0)
            assert len(transcribe._audio_tasks) == 1 and calls == [0]
            assert await workers.run(lambda: True)
        finally:
            finish.set()
            await asyncio.gather(*jobs, return_exceptions=True)
            await asyncio.gather(*transcribe._audio_tasks, return_exceptions=True)
        assert calls == [0]
        assert not transcribe._audio_tasks
    asyncio.run(run())


def test_cancelled_voice_upload_removes_upload_after_snapshot(upload_server, monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    private_paths, reads = [], []
    def slow(path, prompt):
        private_paths.append(path)
        entered.set()
        assert finish.wait(3)
        reads.append(path.read_bytes())
    monkeypatch.setattr(transcribe, "available", lambda: True)
    monkeypatch.setattr(transcribe, "_backend", lambda: "mlx")
    monkeypatch.setattr(transcribe, "_transcribe_sync", slow)
    monkeypatch.setattr(server, "peaks", lambda _: None)
    async def run():
        task = asyncio.create_task(upload(upload_server, [multipart(b"dummy").replace(b"note.txt", b"voice.wav")]))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            assert len(list(server.UPLOAD_DIR.glob("**/*.wav"))) == 1
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=.3)
            assert done
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not list(server.UPLOAD_DIR.glob("**/*.wav"))
            assert private_paths[0].exists()
            assert not upload_server._uploads.locked()
        finally:
            finish.set()
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.gather(*transcribe._audio_tasks, return_exceptions=True)
        assert reads == [b"dummy"] and not private_paths[0].exists()
    asyncio.run(run())


def test_cancelled_snapshot_copy_finishes_read_before_releasing_ownership(tmp_path, monkeypatch):
    source = tmp_path / "voice.wav"
    source.write_bytes(b"dummy")
    entered, finish = threading.Event(), threading.Event()
    folders = []
    mkdtemp, copyfile = transcribe.tempfile.mkdtemp, transcribe.shutil.copyfile
    def folder(**kwargs):
        path = mkdtemp(dir=tmp_path, **kwargs)
        folders.append(path)
        return path
    def copy(src, dst):
        entered.set()
        assert finish.wait(3)
        return copyfile(src, dst)
    def no_link(*args):
        raise OSError("Dummy cross-device link")
    monkeypatch.setattr(transcribe.tempfile, "mkdtemp", folder)
    monkeypatch.setattr(transcribe.os, "link", no_link)
    monkeypatch.setattr(transcribe.shutil, "copyfile", copy)
    async def run():
        task = asyncio.create_task(transcribe._audio_work(
            lambda _: pytest.fail("Cancelled copy must not start a model"), source=source, timeout=1))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            task.cancel()
            await asyncio.sleep(.02)
            assert not task.done()
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list(tmp_path.glob("divan-transcribe-*")) and folders
        assert transcribe._audio_admission.get(asyncio.get_running_loop()) is None or \
            transcribe._audio_admission[asyncio.get_running_loop()]._value == workers.LIMIT
    asyncio.run(run())


def test_cancelled_snapshot_waiter_releases_audio_admission(tmp_path):
    source = tmp_path / "voice.wav"
    source.write_bytes(b"dummy")
    async def run():
        loop = asyncio.get_running_loop()
        workers._slots[loop] = asyncio.Semaphore(0)
        task = asyncio.create_task(transcribe._audio_work(lambda _: None, source=source, timeout=1))
        await asyncio.sleep(0)
        slots = transcribe._audio_admission[loop]
        assert slots._value == workers.LIMIT - 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert slots._value == workers.LIMIT
        assert not transcribe._audio_tasks
    asyncio.run(run())


def test_expired_before_dispatch_still_removes_private_snapshot(tmp_path, monkeypatch):
    source = tmp_path / "voice.wav"
    source.write_bytes(b"dummy")
    mkdtemp = transcribe.tempfile.mkdtemp
    monkeypatch.setattr(transcribe.tempfile, "mkdtemp", lambda **kw: mkdtemp(dir=tmp_path, **kw))
    async def run():
        with pytest.raises(TimeoutError):
            await transcribe._audio_work(
                lambda _: pytest.fail("Expired work must not start"), source=source, timeout=0)
        await asyncio.gather(*transcribe._audio_tasks, return_exceptions=True)
        assert not list(tmp_path.glob("divan-transcribe-*"))
        assert not transcribe._audio_tasks
    asyncio.run(run())

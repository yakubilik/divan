"""Short-lived helper processes own their process tree until it is reaped."""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import logging
from contextlib import asynccontextmanager

GRACE_S = 2.0
log = logging.getLogger("divan.processes")


async def stop(proc, job=None, *, grace_s: float = GRACE_S) -> None:
    async def drain(stream):
        if stream is not None:
            while await stream.read(65536):
                pass
    # Cancellation of communicate/readline leaves pipes owned by us. Drain
    # while terminating so a full pipe cannot prevent wait from completing.
    readers = [asyncio.create_task(drain(stream)) for stream in (proc.stdout, proc.stderr)]
    try:
        await _stop_tree(proc, job, grace_s=grace_s)
    finally:
        done, pending = await asyncio.wait(readers, timeout=grace_s)
        for task in pending:
            task.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        # An inherited pipe must not keep the subprocess transport alive after
        # the deadline. asyncio Process has no public pipe-close operation.
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            transport.close()


async def _stop_tree(proc, job=None, *, grace_s: float = GRACE_S) -> None:
    if os.name == "nt":
        # Job ownership survives an exited parent and does not depend on
        # taskkill being installed, succeeding, or finding the original PID.
        if job is not None:
            job.close()
        elif proc.returncode is None:
            # Only for direct stop() callers; owned() always supplies a job.
            try:
                proc.kill()
            except ProcessLookupError:
                pass
    else:
        # The group may outlive its leader. Always stop it, including after a
        # successful parent exit, before its temporary working folder goes.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), grace_s)
        except asyncio.TimeoutError:
            pass
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    try:
        await asyncio.wait_for(proc.wait(), grace_s)
    except asyncio.TimeoutError:
        log.warning("helper did not finish pipe shutdown before the cleanup deadline")


@asynccontextmanager
async def owned(*args, grace_s: float = GRACE_S, **kwargs):
    job = None
    if os.name == "nt":
        from .windows_job import Job
        job = Job()
        args = job.command(args)
    group = ({"start_new_session": True} if os.name != "nt" else
             {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP})
    spawning = asyncio.create_task(asyncio.create_subprocess_exec(*args, **group, **kwargs))
    proc = None
    try:
        proc = await asyncio.shield(spawning)
        yield proc
    finally:
        async def finish():
            nonlocal proc
            try:
                if proc is None:
                    proc = await spawning
                await stop(proc, job, grace_s=grace_s)
            finally:
                if job is not None:
                    job.close()
        cleanup = asyncio.create_task(finish())
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            cleanup.result()
            raise

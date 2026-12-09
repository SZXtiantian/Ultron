"""Cancellation-preserving deadlines, including Python 3.10 notification races."""
import asyncio

async def bounded(awaitable,timeout):
    # asyncio.wait_for on Python 3.10 can consume caller cancellation when its
    # child finishes at the same moment. A swallowed stop can leave a request
    # queued forever or allow it to dispatch after cancellation.
    job=asyncio.ensure_future(awaitable)
    try:
        done,_=await asyncio.wait({job},timeout=timeout)
        if done:return job.result()
        job.cancel()
        await asyncio.gather(job,return_exceptions=True)
        raise asyncio.TimeoutError
    except asyncio.CancelledError:
        job.cancel()
        # Drain the child before the caller can release resources. In particular,
        # a cancelled Condition.wait must reacquire its lock before its parent exits.
        await asyncio.gather(job,return_exceptions=True)
        raise

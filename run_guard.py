"""One writer per run across MCP processes, without keeping a SQL transaction open."""
from contextlib import contextmanager
import errno
import os

if os.name == "nt":
    import msvcrt

    def _claim(fd):
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def _claim(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def try_claim(directory):
    # Always keep the same inode. Closing the descriptor (including process exit)
    # releases the OS lock. A leftover empty file never blocks a new worker.
    with (directory / "operation.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            _claim(handle.fileno())
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
        else:
            yield True


def busy_result(directory):
    return {"run_id": directory.name, "status": "in_progress",
            "next_action": "Another call is active. Wait using get_retrieval_summary(wait_seconds=20). "
                           "Do not start another run or submit duplicate calls."}

"""Export items in batches and stop at the first batch that Honeycomb does not accept. Keep runs.log honest around a send."""
from . import runlog

BATCH = 500


class SendError(Exception):
    """A batch was not accepted. `accepted` of `total` batches went out before it; the failed batch may still have reached Honeycomb
    (a timeout after Honeycomb took it looks the same), so a window with a SendError may hold data."""

    def __init__(self, accepted, total):
        super().__init__(f"{accepted} of {total} batches were accepted")
        self.accepted, self.total = accepted, total

    @property
    def status(self):
        return "partial" if self.accepted else "failed"


def send_all(jobs):
    """jobs: (exporter, items) pairs. Exports each in batches of 500, in order; returns the number of batches sent. Raises SendError at the
    first batch that is not accepted (or that raises), and sends nothing after it."""
    batches = [(ex, items[i:i + BATCH]) for ex, items in jobs for i in range(0, len(items), BATCH)]
    for n, (ex, batch) in enumerate(batches):
        try:
            ok = ex.export(batch).name == "SUCCESS"
        except Exception:
            ok = False
        if not ok:
            raise SendError(n, len(batches))
    return len(batches)


def run_send(kind, summary, send_fn):
    """Call send_fn() between a pending line and the final line of runs.log. If it raises SendError the line becomes `status=failed` or
    `status=partial`, and the run exits; the window stays blocked in every case, even when the process dies and the pending line stays."""
    runlog.start_run(kind, summary)
    try:
        send_fn()
    except SendError as e:
        runlog.settle_run(kind, summary, f"status={e.status} batches={e.accepted}/{e.total}")
        raise SystemExit(f"Honeycomb did not accept every batch ({e.accepted} of {e.total} went out). runs.log marks the window {e.status}, "
                         "so it stays blocked: check what is in Honeycomb before you send it again.")
    print(summary)
    runlog.settle_run(kind, summary)

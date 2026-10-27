"""Export items in batches and stop at the first batch that Honeycomb does not accept."""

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

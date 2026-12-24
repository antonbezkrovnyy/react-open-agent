"""Background lease renewal plus synchronous fences before external mutations."""

from collections.abc import Callable
import threading


class LeaseHeartbeat:
    """Renew one durable owner lease and make loss visible before the next mutation."""

    def __init__(self, renew: Callable[[], bool], *, lease_seconds: int, error_code: str):
        self._renew = renew
        self._interval = max(1.0, lease_seconds / 3.0)
        self._error_code = error_code
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.fence()
        self._thread = threading.Thread(target=self._run, name="taxonomy-lease-heartbeat", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            if self._lost.is_set():
                return
            try:
                valid = self._renew()
            except Exception:
                valid = False
            if not valid:
                self._lost.set()
                return

    def fence(self) -> None:
        if self._lost.is_set():
            raise RuntimeError(self._error_code)
        try:
            valid = self._renew()
        except Exception:
            valid = False
        if not valid:
            self._lost.set()
            raise RuntimeError(self._error_code)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(2.0, self._interval + 1.0))

import atexit
import json
import logging
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.error import HTTPError
from urllib.request import Request, urlopen

log = logging.getLogger("pq_sdk")

# The platform refuses a whole report when one field is longer than this.
LIMITS = {
    "environment": 20, "version": 50, "page": 500, "user_ref": 255,
    "device": 255, "os": 100, "browser": 100,
}


class PQClient:
    """Client for the PQ Platform ingestion API.

    Usage:
        from pq_sdk import PQClient

        pq = PQClient(
            api_key="your_api_key_here",
            base_url="http://localhost:8000",
        )

        # Manually report an error
        pq.capture_error(
            message="Something broke",
            error_type="ValueError",
            stacktrace="...",
        )

        # Submit feedback
        pq.send_feedback(rating=5, comment="Great product!")

        # Create a ticket
        pq.create_ticket(title="Bug report", description="...", ticket_type="bug")
    """

    def __init__(self, api_key, base_url="http://localhost:8000", timeout=5, async_send=True,
                 environment="", version=""):
        """`environment` and `version` go with every error report that does not name its own."""
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.async_send = async_send
        self.defaults = {k: v for k, v in (("environment", environment), ("version", version)) if v}
        self._pending = set()
        self._lock = threading.Lock()
        self._warned = False
        self._executor = None
        if async_send:
            self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pq_sdk")
            atexit.register(self._shutdown)

    def _shutdown(self):
        self.flush()
        self._executor.shutdown(wait=False)

    def flush(self, timeout=10):
        """Wait until the reports that are on their way have been sent, at most `timeout` seconds."""
        with self._lock:
            pending = list(self._pending)
        if pending:
            wait(pending, timeout=timeout)

    def _done(self, future):
        with self._lock:
            self._pending.discard(future)

    def _failed(self, endpoint, reason):
        # Once is enough: a platform that is down would fill the log of the app.
        level = logging.DEBUG if self._warned else logging.WARNING
        self._warned = True
        log.log(level, "PQ Platform did not take a report (%s): %s", endpoint.strip("/"), reason)

    def _post(self, endpoint, data):
        try:
            body = json.dumps(data, default=str).encode("utf-8")
            req = Request(f"{self.base_url}/api/v1/{endpoint}", data=body, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {self.api_key}")
            resp = urlopen(req, timeout=self.timeout)
            return json.loads(resp.read().decode())
        except HTTPError as exc:
            self._failed(endpoint, f"{exc.code} {exc.read(300).decode(errors='replace')}")
        except Exception as exc:
            self._failed(endpoint, f"{type(exc).__name__}: {exc}")
        return None

    def _send(self, endpoint, data):
        if self._executor:
            try:
                future = self._executor.submit(self._post, endpoint, data)
            except RuntimeError as exc:  # the program is ending
                return self._failed(endpoint, exc)
            with self._lock:
                self._pending.add(future)
            future.add_done_callback(self._done)
        else:
            return self._post(endpoint, data)

    # ── Error capture ─────────────────────────────────────────────

    def capture_error(self, message, error_type="", stacktrace="", **kwargs):
        """Report an error to the platform.

        Args:
            message: Error message (required).
            error_type: Exception class name (e.g. "ValueError").
            stacktrace: Stack trace string.
            **kwargs: Optional fields — environment, version, page,
                      user_ref, device, os, browser, request_payload, extra.

        What follows the "?" in `page` is left out: tokens and personal data live there.
        """
        data = {
            # An error without a text, like a bare KeyError(), would be refused.
            "message": str(message)[:1000].strip() or error_type or "Error",
            "error_type": error_type[:255],
            "stacktrace": stacktrace if isinstance(stacktrace, str) else "".join(stacktrace),
            **self.defaults,
            **{k: v for k, v in kwargs.items() if v is not None},
        }
        if data.get("page"):
            data["page"] = str(data["page"]).split("?")[0]
        for name, limit in LIMITS.items():
            if name in data:
                data[name] = str(data[name])[:limit]
        return self._send("errors/capture/", data)

    def capture_exception(self, exc_info=None, **kwargs):
        """Report a caught exception.

        Args:
            exc_info: The exception, or a tuple from sys.exc_info(). Defaults to current exception.
            **kwargs: Extra fields passed to capture_error.
        """
        if exc_info is None:
            exc_info = sys.exc_info()
        elif isinstance(exc_info, BaseException):
            exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
        exc_type, exc_value, exc_tb = exc_info
        if exc_type is None:
            return None
        stacktrace = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        return self.capture_error(
            message=str(exc_value),
            error_type=exc_type.__name__,
            stacktrace=stacktrace,
            **kwargs,
        )

    # ── Feedback ──────────────────────────────────────────────────

    def send_feedback(self, rating, comment="", user_ref="", **kwargs):
        """Submit user feedback (rating 1-5).

        Args:
            rating: Integer 1-5.
            comment: Free text comment.
            user_ref: Identifier for the user giving feedback.
            **kwargs: Optional fields — version, screenshot_url.
        """
        data = {
            "rating": rating,
            "comment": comment,
            "user_ref": user_ref,
            **kwargs,
        }
        return self._send("feedback/", data)

    # ── Tickets ───────────────────────────────────────────────────

    def create_ticket(self, title, description="", ticket_type="bug", user_ref="", **kwargs):
        """Create a support ticket.

        Args:
            title: Ticket title.
            description: Detailed description.
            ticket_type: One of "bug", "feature", "question".
            user_ref: Identifier for the user reporting.
            **kwargs: Optional fields — external_id, metadata.
        """
        data = {
            "title": title[:500],
            "description": description,
            "ticket_type": ticket_type,
            "user_ref": user_ref,
            **kwargs,
        }
        return self._send("tickets/", data)

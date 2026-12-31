import sys

from pq_sdk.client import PQClient
from pq_sdk.hooks import install_hook


def get_client_from_django_settings():
    """Build a PQClient from Django settings.

    Add to your settings.py:
        PQ_SDK = {
            "api_key": "your_key",
            "base_url": "http://localhost:8000",
            "environment": "production",
            "version": "1.4.0",
        }
    """
    from django.conf import settings
    cfg = getattr(settings, "PQ_SDK", {})
    return PQClient(
        api_key=cfg.get("api_key", ""),
        base_url=cfg.get("base_url", "http://localhost:8000"),
        timeout=cfg.get("timeout", 5),
        async_send=cfg.get("async_send", True),
        environment=cfg.get("environment", ""),
        version=cfg.get("version", ""),
    )


def page_of(request):
    """The address without its query. Not build_absolute_uri: that fails for a host that is not allowed."""
    host = request.META.get("HTTP_HOST") or request.META.get("SERVER_NAME", "")
    return f"{request.scheme}://{host}{request.path}"


class DjangoMiddleware:
    """Django middleware that captures unhandled exceptions automatically.

    Covers:
      - Exceptions that end as a 500 (got_request_exception), each of them once.
        A 404 or a refused permission is not an error.
      - Other responses with a status of 500 and above
      - Background threads (via threading.excepthook)

    Celery catches the errors of its tasks itself. Report those from its
    task_failure signal: client.capture_exception(exception)

    Add to MIDDLEWARE in settings.py:
        "pq_sdk.integrations.django.DjangoMiddleware",

    Settings (optional):
        PQ_SDK = {
            "api_key": "your_key",
            "base_url": "http://localhost:8000",
            "environment": "production",
        }
    """

    _hook_installed = False

    def __init__(self, get_response):
        self.get_response = get_response
        self.client = get_client_from_django_settings()

        from django.core.signals import got_request_exception
        got_request_exception.connect(self.on_exception, dispatch_uid="pq_sdk")

        # Install sys.excepthook + threading.excepthook once
        if not DjangoMiddleware._hook_installed:
            install_hook(self.client)
            DjangoMiddleware._hook_installed = True

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code >= 500 and not getattr(request, "_pq_reported", False):
            self.client.capture_error(
                message=f"{request.method} {request.path} returned {response.status_code}",
                error_type="ServerError",
                page=page_of(request),
                extra={
                    "status_code": response.status_code,
                    "method": request.method,
                    "path": request.path,
                },
            )
        return response

    def on_exception(self, sender, request=None, **kwargs):
        exception = sys.exc_info()[1]
        if exception is None or request is None:
            return
        request._pq_reported = True
        self.client.capture_exception(
            exception,
            page=page_of(request),
            extra={
                "method": request.method,
                "path": request.path,
            },
        )

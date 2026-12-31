from flask import Flask, g, request
from werkzeug.exceptions import HTTPException

from pq_sdk.client import PQClient
from pq_sdk.hooks import install_hook


class FlaskIntegration:
    """Flask integration that captures ALL unhandled exceptions automatically.

    Covers:
      - View exceptions (teardown_request with exception)
      - 500 status responses (after_request check)
      - Startup crashes (via sys.excepthook)
      - Background threads (via threading.excepthook)

    Usage:
        from pq_sdk.integrations.flask import FlaskIntegration
        from pq_sdk import PQClient

        app = Flask(__name__)
        pq = PQClient(api_key="your_key", base_url="http://localhost:8000")
        FlaskIntegration(app, pq)

    Or with config dict:
        FlaskIntegration(app, settings={
            "api_key": "your_key",
            "base_url": "http://localhost:8000",
        })
    """

    _hook_installed = False

    def __init__(self, app=None, client=None, settings=None):
        if client:
            self.client = client
        elif settings:
            self.client = PQClient(
                api_key=settings.get("api_key", ""),
                base_url=settings.get("base_url", "http://localhost:8000"),
                timeout=settings.get("timeout", 5),
                async_send=settings.get("async_send", True),
                environment=settings.get("environment", ""),
                version=settings.get("version", ""),
            )
        else:
            raise ValueError("Provide either 'client' or 'settings' to FlaskIntegration")

        if app is not None:
            self.init_app(app)

    def init_app(self, app):
        app.extensions["pq_sdk"] = self.client

        # Install sys.excepthook + threading.excepthook once
        if not FlaskIntegration._hook_installed:
            install_hook(self.client)
            FlaskIntegration._hook_installed = True

        # after_request runs before teardown_request, and only teardown knows the exception.
        # So the status waits, and one failed request makes one report.
        @app.after_request
        def _pq_after_request(response):
            g._pq_status = response.status_code
            return response

        @app.teardown_request
        def _pq_teardown(exc):
            status = g.pop("_pq_status", 0)
            if exc is not None and not isinstance(exc, HTTPException):
                self.client.capture_exception(
                    exc,
                    page=request.base_url,
                    extra={"method": request.method, "path": request.path},
                )
            elif status >= 500:
                self.client.capture_error(
                    message=f"{request.method} {request.path} returned {status}",
                    error_type="ServerError",
                    page=request.base_url,
                    extra={"status_code": status},
                )

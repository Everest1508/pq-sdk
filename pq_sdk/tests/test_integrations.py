"""One failed request makes one report, with its cause, and nothing else is reported."""
import subprocess
import sys
from unittest.mock import patch

import pytest

from pq_sdk.client import PQClient


@pytest.fixture
def sent():
    """What would go to the platform. No thread, no network."""
    reports = []
    with patch.object(PQClient, "_send", lambda self, endpoint, data: reports.append(data)):
        yield reports


def assert_one(sent, text="boom"):
    assert [r["message"] for r in sent] == [text]
    report = sent[0]
    assert report["error_type"] == "ValueError"
    assert "raise ValueError" in report["stacktrace"]
    assert report["environment"] == "staging"
    assert report["page"].endswith("/boom")
    assert "SECRET" not in str({k: v for k, v in report.items() if k != "stacktrace"})


CONFIG = {"api_key": "k", "base_url": "http://localhost", "environment": "staging"}


def test_django(sent):
    django = pytest.importorskip("django")
    from django.conf import settings
    if not settings.configured:
        settings.configure(SECRET_KEY="x", ALLOWED_HOSTS=["*"], ROOT_URLCONF=__name__, LOGGING_CONFIG=None, PQ_SDK=CONFIG,
                           MIDDLEWARE=["pq_sdk.integrations.django.DjangoMiddleware"])
        django.setup()
    from django.core.exceptions import PermissionDenied
    from django.http import Http404, HttpResponse
    from django.test import Client
    from django.urls import path

    def boom(request):
        raise ValueError("boom")

    def missing(request):
        raise Http404

    def refused(request):
        raise PermissionDenied

    global urlpatterns
    urlpatterns = [path("boom", boom), path("missing", missing), path("refused", refused), path("busy", lambda r: HttpResponse(status=503))]
    client = Client(raise_request_exception=False)
    assert [client.get(p).status_code for p in ("/missing", "/refused", "/boom?token=SECRET")] == [404, 403, 500]
    assert_one(sent)
    sent.clear()
    assert client.get("/busy").status_code == 503
    assert [r["message"] for r in sent] == ["GET /busy returned 503"]


def test_flask(sent):
    flask = pytest.importorskip("flask")
    from pq_sdk.integrations.flask import FlaskIntegration
    app = flask.Flask(__name__)
    FlaskIntegration(app, settings=CONFIG)

    @app.get("/boom")
    def boom():
        raise ValueError("boom")

    app.add_url_rule("/busy", view_func=lambda: ("", 503), endpoint="busy")
    client = app.test_client()
    assert [client.get(p).status_code for p in ("/missing", "/boom?token=SECRET")] == [404, 500]
    assert_one(sent)
    sent.clear()
    client.get("/busy")
    assert [r["message"] for r in sent] == ["GET /busy returned 503"]


def test_fastapi(sent):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from pq_sdk.integrations.fastapi import FastAPIMiddleware
    app = fastapi.FastAPI()
    app.add_middleware(FastAPIMiddleware, settings=CONFIG)

    @app.get("/boom")
    def boom():
        raise ValueError("boom")

    client = TestClient(app, raise_server_exceptions=False)
    assert [client.get(p).status_code for p in ("/missing", "/boom?token=SECRET")] == [404, 500]
    assert_one(sent)


@pytest.mark.skipif(sys.platform == "win32", reason="no such signal")
def test_a_segfault_still_ends_the_process():
    code = "import ctypes; from pq_sdk import PQClient; from pq_sdk.hooks import install_hook; install_hook(PQClient('k', 'http://127.0.0.1:9')); ctypes.string_at(0)"
    assert subprocess.run([sys.executable, "-c", code], timeout=20, stderr=subprocess.DEVNULL).returncode == -11

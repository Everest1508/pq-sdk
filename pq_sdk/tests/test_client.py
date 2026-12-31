import json
import time
from unittest.mock import MagicMock, patch

from pq_sdk.client import PQClient


class TestPQClient:
    def setup_method(self):
        self.client = PQClient(
            api_key="test_key_123",
            base_url="http://localhost:8000",
            async_send=False,
        )

    @patch("pq_sdk.client.urlopen")
    def test_capture_error(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"id": 1}).encode()
        mock_urlopen.return_value = mock_resp

        result = self.client.capture_error(
            message="Test error",
            error_type="ValueError",
            stacktrace="line 1",
        )

        assert result == {"id": 1}
        call_args = mock_urlopen.call_args
        req = call_args[0][0]
        assert req.full_url == "http://localhost:8000/api/v1/errors/capture/"
        assert req.get_header("Authorization") == "Bearer test_key_123"
        body = json.loads(req.data.decode())
        assert body["message"] == "Test error"
        assert body["error_type"] == "ValueError"

    @patch("pq_sdk.client.urlopen")
    def test_capture_exception(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"id": 2}).encode()
        mock_urlopen.return_value = mock_resp

        try:
            raise ValueError("bad value")
        except ValueError:
            result = self.client.capture_exception()

        assert result == {"id": 2}
        body = json.loads(mock_urlopen.call_args[0][0].data.decode())
        assert body["message"] == "bad value"
        assert body["error_type"] == "ValueError"
        assert "Traceback" in body["stacktrace"]

    @patch("pq_sdk.client.urlopen")
    def test_send_feedback(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"id": 3}).encode()
        mock_urlopen.return_value = mock_resp

        result = self.client.send_feedback(rating=5, comment="Great!", user_ref="u1")

        assert result == {"id": 3}
        body = json.loads(mock_urlopen.call_args[0][0].data.decode())
        assert body["rating"] == 5
        assert body["comment"] == "Great!"
        assert body["user_ref"] == "u1"

    @patch("pq_sdk.client.urlopen")
    def test_create_ticket(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"id": 4}).encode()
        mock_urlopen.return_value = mock_resp

        result = self.client.create_ticket(
            title="Bug report",
            description="Login fails",
            ticket_type="bug",
        )

        assert result == {"id": 4}
        body = json.loads(mock_urlopen.call_args[0][0].data.decode())
        assert body["title"] == "Bug report"
        assert body["ticket_type"] == "bug"

    @patch("pq_sdk.client.urlopen", side_effect=Exception("network error"))
    def test_capture_error_returns_none_on_failure(self, mock_urlopen):
        result = self.client.capture_error(message="test")
        assert result is None

    def test_async_send(self):
        client = PQClient(api_key="key", base_url="http://localhost", async_send=True)
        assert client._executor is not None
        client._shutdown()


class TestReports:
    """What the platform would refuse, or what must not get there."""

    def sent(self, call, **options):
        client = PQClient(api_key="k", base_url="http://localhost", async_send=False, **options)
        with patch.object(client, "_post") as post:
            call(client)
        return post.call_args[0][1]

    def test_capture_exception_takes_the_exception(self):
        try:
            raise ValueError("given")
        except ValueError as exc:
            data = self.sent(lambda c: c.capture_exception(exc))
        assert (data["message"], data["error_type"]) == ("given", "ValueError")
        assert "raise ValueError" in data["stacktrace"]

    def test_error_without_text(self):
        assert self.sent(lambda c: c.capture_exception(KeyError()))["message"] == "KeyError"

    def test_defaults_and_limits(self):
        options = {"environment": "staging", "version": "1.2"}
        data = self.sent(lambda c: c.capture_error("x", page="https://a/" + "b" * 600 + "?token=SECRET", user_ref=7), **options)
        assert (data["environment"], data["version"], data["user_ref"]) == ("staging", "1.2", "7")
        assert len(data["page"]) == 500
        assert "SECRET" not in str(data)
        assert self.sent(lambda c: c.capture_error("x", environment="dev"), **options)["environment"] == "dev"

    def test_a_refused_report_is_logged_once(self, caplog):
        client = PQClient(api_key="k", base_url="http://127.0.0.1:9", async_send=False, timeout=1)
        assert client.capture_error("x", extra={"any": object()}) is None
        assert client.capture_error("x") is None
        assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1

    def test_flush_waits(self):
        done = []
        client = PQClient(api_key="k", base_url="http://localhost")
        with patch.object(client, "_post", lambda *a: (time.sleep(0.2), done.append(1))):
            client.capture_error("x")
            client.flush()
        assert done == [1]
        assert not client._pending


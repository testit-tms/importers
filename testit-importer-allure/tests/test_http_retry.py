import io
import unittest
from unittest.mock import patch

import urllib3.exceptions

from adapters_api.exceptions import ApiException
from testit_importer_allure.http_retry import (
    RetryingApiClientMixin,
    is_transient,
    rewind_files,
    with_http_retries,
)


class _Cause(Exception):
    pass


class HttpRetryTest(unittest.TestCase):
    def test_retries_network_errors_then_succeeds(self):
        calls = {"n": 0}

        def action():
            calls["n"] += 1
            if calls["n"] < 15:
                if calls["n"] % 3 == 1:
                    raise urllib3.exceptions.ProtocolError(
                        "Connection reset")
                if calls["n"] % 3 == 2:
                    raise TimeoutError("Read timed out")
                raise ConnectionError("Error writing to server")
            return "ok"

        with patch("testit_importer_allure.http_retry.time.sleep"):
            self.assertEqual(with_http_retries(action, label="probe"), "ok")
        self.assertEqual(calls["n"], 15)

    def test_does_not_retry_api_exception(self):
        calls = {"n": 0}

        def action():
            calls["n"] += 1
            raise ApiException(status=400, reason="bad request")

        with self.assertRaises(ApiException):
            with_http_retries(action, label="probe")
        self.assertEqual(calls["n"], 1)

    def test_detects_transient_cause_chain(self):
        wrapped = _Cause("wrapper")
        wrapped.__cause__ = urllib3.exceptions.ProtocolError(
            "Connection reset")
        self.assertTrue(is_transient(wrapped))
        self.assertTrue(is_transient(TimeoutError("Read timed out")))
        self.assertTrue(is_transient(ConnectionError("write failed")))
        self.assertFalse(is_transient(ApiException(status=500, reason="x")))

    def test_retries_ssl_wrapped_as_api_exception(self):
        calls = {"n": 0}

        def action():
            calls["n"] += 1
            if calls["n"] == 1:
                raise ApiException(status=0, reason="SSLError\nEOF")
            return "ok"

        with patch("testit_importer_allure.http_retry.time.sleep"):
            self.assertEqual(with_http_retries(action, label="probe"), "ok")
        self.assertEqual(calls["n"], 2)

    def test_rewind_files_resets_stream(self):
        stream = io.BytesIO(b"payload")
        stream.read()
        rewind_files({"file": [stream]})
        self.assertEqual(stream.read(), b"payload")

    def test_retrying_client_rewinds_upload_on_retry(self):
        class Parent:
            def __init__(self):
                self.calls = 0

            def call_api(self, resource_path, method, *args, **kwargs):
                self.calls += 1
                body = kwargs["files"]["file"][0].read()
                if self.calls == 1:
                    raise urllib3.exceptions.ProtocolError("reset")
                return body

        class Client(RetryingApiClientMixin, Parent):
            pass

        stream = io.BytesIO(b"abc")
        with patch("testit_importer_allure.http_retry.time.sleep"):
            result = Client().call_api(
                "/attachments", "POST", files={"file": [stream]})
        self.assertEqual(result, b"abc")


if __name__ == "__main__":
    unittest.main()

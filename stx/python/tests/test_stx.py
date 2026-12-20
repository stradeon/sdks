"""Offline checks at the HTTP boundary. No STX account or network required."""

import json
import unittest
from unittest.mock import MagicMock, patch

from stradeon_stx import STX, STXError

RUN = "85376b24-c7a4-4dcb-be1c-05a3bd60e42d"
INFO = {"id": RUN, "image": "workspace", "status": "ready"}
RECEIPT = {"closed": True, "run_id": RUN, "cleanup_ms": 12}
BASE = "/api/v1/sandboxes"
PATH = f"{BASE}/{RUN}"


def reply(data, status=200, **headers):
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = status
    response.headers = headers
    response.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return response


class ClientTests(unittest.TestCase):
    def setUp(self):
        https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = https.return_value
        self.client = STX("fixture-key", base_url="https://stx.example.invalid/api/")

    def test_create_run_and_close(self):
        result = {"output": "work", "exit": 7, "timeout": False, "truncated": True}
        self.conn.getresponse.side_effect = [reply(INFO, 201), reply(result), reply(RECEIPT)]
        with self.client.create_sandbox() as box:
            self.assertEqual(box.id, RUN)
            command = box.run(["tool", "one argument"], seconds=10)
            self.assertEqual((command.exit, command.output), (7, "work"))
            self.assertFalse(command.timeout)
            self.assertTrue(command.truncated)
        self.assertEqual(box.receipt, RECEIPT)
        self.assertEqual(box.close(), RECEIPT)
        create, run, close = self.conn.request.call_args_list
        self.assertEqual(create.args, ("POST", BASE))
        self.assertIsNone(create.kwargs["body"])
        self.assertNotIn("Content-Type", create.kwargs["headers"])
        self.assertEqual(run.args, ("POST", PATH + "/exec"))
        self.assertEqual(run.kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(json.loads(run.kwargs["body"]), {"argv": ["tool", "one argument"], "seconds": 10})
        self.assertEqual(close.args, ("DELETE", PATH))
        for call in (create, run, close):
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer fixture-key")

    def test_discover_list_and_attach(self):
        self.conn.getresponse.side_effect = [
            reply({"images": [{"id": "workspace"}]}),
            reply({"sandboxes": [INFO]}),
            reply(INFO),
        ]
        self.assertEqual(self.client.list_images(), [{"id": "workspace"}])
        box, = self.client.list_sandboxes()
        self.assertEqual(self.client.get_sandbox(box.id).info, INFO)
        self.assertEqual(
            [call.args for call in self.conn.request.call_args_list],
            [("GET", "/api/v1/images"), ("GET", BASE), ("GET", PATH)],
        )

    def test_checkout_is_never_silently_replaced_by_an_empty_start(self):
        with self.assertRaises(ValueError):
            self.client.create_sandbox(archive=b"source")
        with self.assertRaises(ValueError):
            self.client.create_sandbox(repository_id=123)
        self.conn.request.assert_not_called()
        self.conn.getresponse.return_value = reply(INFO, 201)
        revision, tree = "1" * 40, "2" * 40
        self.client.create_sandbox(archive=b"source", repository_id=123, revision=revision, tree=tree)
        sent = self.conn.request.call_args
        self.assertEqual(sent.args, ("POST", f"{BASE}?repository_id=123&revision={revision}&tree={tree}"))
        self.assertEqual(sent.kwargs["headers"]["Content-Type"], "application/gzip")
        self.assertEqual(sent.kwargs["body"], b"source")

    def test_file_chunks_use_byte_offsets_and_encode_paths(self):
        size = 48 * 1024
        payload = b"x" * size + b"\x00"
        self.conn.getresponse.side_effect = [
            reply(INFO), reply({"written": size}), reply({"written": 1}),
            reply(b"\xff\x00", **{"x-stx-truncated": "true"}),
            reply(b"z", **{"x-stx-truncated": "false"}),
        ]
        box = self.client.get_sandbox(RUN)
        self.assertEqual(box.write_file("a/b +&", payload), size + 1)
        self.assertEqual(box.read_file("a/b +&"), b"\xff\x00z")
        _, first, last, read, more = self.conn.request.call_args_list
        prefix = PATH + "/files?path=a%2Fb+%2B%26&offset="
        self.assertEqual(first.args, ("PUT", prefix + "0"))
        self.assertEqual(first.kwargs["headers"]["Content-Type"], "application/octet-stream")
        self.assertEqual(first.kwargs["body"], payload[:size])
        self.assertEqual(last.args, ("PUT", prefix + str(size)))
        self.assertEqual(last.kwargs["body"], b"\x00")
        self.assertEqual(read.args, ("GET", prefix + "0"))
        self.assertEqual(more.args, ("GET", prefix + "2"))

    def test_empty_upload_and_bad_transfer_responses(self):
        self.conn.getresponse.side_effect = [
            reply(INFO), reply({"written": 0}), reply({"written": 1}),
            reply(b"", **{"x-stx-truncated": "true"}), reply(b"missing header"),
        ]
        box = self.client.get_sandbox(RUN)
        self.assertEqual(box.write_file("empty", b""), 0)
        self.assertEqual(self.conn.request.call_args.kwargs["body"], b"")
        with self.assertRaisesRegex(STXError, "write_count_mismatch"):
            box.write_file("file", b"ab")
        for _ in range(2):
            with self.assertRaisesRegex(STXError, "invalid_response"):
                box.read_file("file")

    def test_unconfirmed_cleanup_does_not_hide_an_application_error(self):
        pending = reply({"closed": False, "cleanup": "unconfirmed"}, 202)
        self.conn.getresponse.side_effect = [reply(INFO, 201), pending]
        with self.assertRaisesRegex(RuntimeError, "original") as caught:
            with self.client.create_sandbox() as box:
                raise RuntimeError("original")
        self.assertIsNone(box.receipt)
        self.assertIn("cleanup_unconfirmed", caught.exception.__notes__[0])
        self.assertIn(RUN, caught.exception.__notes__[0])

    def test_pending_or_mismatched_receipts_never_confirm_cleanup(self):
        for response in [reply({"closed": False}, 202), reply({"closed": True, "run_id": "other"})]:
            self.conn.getresponse.side_effect = [reply(INFO), response]
            with self.assertRaisesRegex(STXError, "cleanup_unconfirmed"):
                with self.client.get_sandbox(RUN) as box:
                    box.close()
            self.assertIsNone(box.receipt)

    def test_errors_are_not_replayed_or_redirected(self):
        self.conn.getresponse.side_effect = [
            reply({"error": "worker_unavailable"}, 503),
            reply(b"fixture-key", 307, location="https://other.invalid"),
            TimeoutError(),
        ]
        for status, code in [(503, "worker_unavailable"), (307, "unexpected_response"), (None, "transport_error")]:
            with self.assertRaises(STXError) as caught:
                self.client.create_sandbox()
            self.assertEqual((caught.exception.status, caught.exception.code), (status, code))
            self.assertNotIn("fixture-key", str(caught.exception))
        self.assertEqual(self.conn.request.call_count, 3)

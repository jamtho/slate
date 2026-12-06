import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import listener
import slate


class SlateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "slate.db"
        self.app = self.root / "app"
        self.app.mkdir()
        (self.app / "index.html").write_text("<html><body>First</body></html>")
        slate.initialize(self.db)
        self.server = slate.ThreadingHTTPServer(("127.0.0.1", 0), slate.Handler)
        self.server.database = self.db
        worker = threading.Thread(target=self.server.serve_forever)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, value=None, headers=None):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = json.dumps(value) if method in ("POST", "PUT") else None
            client.request(method, path, body, {"Content-Type": "application/json", **(headers or {})})
            response = client.getresponse()
            return response.status, response.read(), response.getheader("ETag")
        finally:
            client.close()

    def inbox(self, after=0):
        result = subprocess.check_output([sys.executable, slate.__file__, "--db", str(self.db),
                                          "events", "--after", str(after)], text=True)
        return [json.loads(row) for row in result.splitlines()]

    def test_replace_app_retaining_state_and_events(self):
        self.assertIn(b'data-revision="0"', self.request("GET", "/")[1])
        (self.app / "extra.js").write_text("first")
        self.assertEqual(slate.publish(self.db, self.app), 1)
        self.assertIn(b'data-revision="1"', self.request("GET", "/")[1])
        self.assertEqual(self.request("GET", "/extra.js?v=1")[1], b"first")
        state = {"observations": [12, 19]}
        self.assertEqual(self.request("PUT", "/_slate/state", state)[0], 200)
        self.assertEqual(self.inbox(), [])
        event = {"type": "compare", "data": state}
        status, receipt, _ = self.request("POST", "/_slate/events", event)
        self.assertEqual((status, json.loads(receipt)), (201, {"id": 1}))

        (self.app / "extra.js").unlink()
        (self.app / "index.html").write_text("Second")
        self.assertEqual(slate.publish(self.db, self.app), 2)
        page = self.request("GET", "/")[1]
        self.assertIn(b"Second", page)
        self.assertIn(b'data-revision="2"', page)
        self.assertEqual(self.request("GET", "/extra.js")[0], 404)
        self.assertEqual(json.loads(self.request("GET", "/_slate/state")[1]), state)
        row, = self.inbox()
        self.assertEqual((row["id"], row["type"], row["data"]), (1, "compare", state))
        self.assertEqual(self.inbox(after=1), [])

    def test_failed_publication_preserves_previous_files_and_revision(self):
        (self.app / ".hidden").write_text("private")
        slate.publish(self.db, self.app)
        (self.app / "index.html").unlink()
        with self.assertRaisesRegex(ValueError, "index.html"):
            slate.publish(self.db, self.app)
        self.assertIn(b"First", self.request("GET", "/")[1])
        self.assertEqual(self.request("GET", "/_slate/revision")[1], b"1")
        self.assertEqual(self.request("GET", "/.hidden")[0], 404)
        (self.app / "linked").symlink_to(self.db)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            slate.publish(self.db, self.app)

    def test_simultaneous_state_edits_with_same_version(self):
        _, _, version = self.request("GET", "/_slate/state")

        def save(value):
            return self.request("PUT", "/_slate/state", value, {"If-Match": version})[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save, ["first", "second"]), [200, 412])
        self.assertEqual(self.request("GET", "/_slate/state")[2], '"1"')

    def test_invalid_events_leave_inbox_empty(self):
        for body in ([], {"type": " "}, {"data": 3}):
            self.assertEqual(self.request("POST", "/_slate/events", body)[0], 400)
        for headers in ({"Content-Type": "text/plain"}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.request("POST", "/_slate/events", {"type": "test"}, headers)[0], 400)
        self.assertEqual(self.inbox(), [])

    def test_listener_retries_and_checkpoints_only_the_queued_batch(self):
        thread = "slate-test"
        self.request("POST", "/_slate/events", {"type": "selection", "data": "browser content"})
        with patch("listener.subprocess.run", side_effect=subprocess.CalledProcessError(1, ["codex"])):
            with self.assertRaisesRegex(RuntimeError, "exited with status 1"):
                listener.listen(self.db, thread, once=True)

        def while_queueing(command, **kwargs):
            self.assertEqual(command[:5], ["codex", "queue", "--thread", thread, "--resume"])
            message = command[command.index("--message") + 1]
            self.assertIn("--after 0 --through 1", message)
            self.assertNotIn("browser content", message)
            self.request("POST", "/_slate/events", {"type": "second"})

        with patch("listener.subprocess.run", side_effect=while_queueing):
            listener.listen(self.db, thread, once=True)
        with patch("listener.subprocess.run") as queue:
            listener.listen(self.db, thread, once=True)
            listener.listen(self.db, thread, once=True)
            queue.assert_called_once()
            self.assertIn("--after 1 --through 2", queue.call_args.args[0][-1])
        result = subprocess.check_output([sys.executable, slate.__file__, "--db", str(self.db),
                                          "events", "--after", "0", "--through", "1"], text=True)
        self.assertEqual(json.loads(result)["type"], "selection")

    def test_overlapping_listeners_are_excluded(self):
        with listener.listener_lock(self.db):
            with self.assertRaisesRegex(ValueError, "already running"):
                listener.listen(self.db, "slate-test", once=True)
        listener.listen(self.db, "slate-test", once=True)

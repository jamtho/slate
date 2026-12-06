"""Publish and serve a single Slate app with persistent JSON state and events."""

import argparse
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.parse import unquote

from listener import listen


DEFAULT_DB = Path.home() / ".local/state/slate/slate.db"
LIVE_JS = Path(__file__).with_name("live.js").read_bytes()
MAX_JSON = 1024 * 1024
WAITING_PAGE = b"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Slate</title>
<body><main><h1>Slate</h1><p>Waiting for the first publication.</p></main></body></html>"""


@contextmanager
def connect(path):
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        yield db


def initialize(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS slate (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL,
                state TEXT NOT NULL,
                state_version INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO slate VALUES (1, 0, 'null', 0);
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, body BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY,
                utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                type TEXT NOT NULL,
                data TEXT NOT NULL
            );
        """)


def publish(database, directory):
    directory = directory.resolve(strict=True)
    if database.resolve().is_relative_to(directory):
        raise ValueError("Keep the database outside the directory being published.")
    if not directory.is_dir():
        raise ValueError("Choose a directory of app files.")
    with connect(database) as db:
        db.execute("DELETE FROM files")
        for file in directory.rglob("*"):
            relative = file.relative_to(directory)
            if any(part.startswith(".") for part in relative.parts):
                continue
            if relative.parts[0] == "_slate" or file.is_symlink():
                raise ValueError(f"Cannot publish {relative} (reserved path or symbolic link).")
            if file.is_dir():
                continue
            if not file.is_file():
                raise ValueError(f"Expected a regular file at {relative}.")
            db.execute("INSERT INTO files VALUES (?, ?)", ("/" + relative.as_posix(), file.read_bytes()))
        if not db.execute("SELECT 1 FROM files WHERE path = '/index.html'").fetchone():
            raise ValueError("The app directory needs an index.html.")
        revision, = db.execute("UPDATE slate SET revision = revision + 1 RETURNING revision").fetchone()
    return revision


def live_page(body, revision):
    script = f'<script defer src="/_slate/live.js" data-revision="{revision}"></script>'.encode()
    end = body.lower().rfind(b"</body>")
    if end == -1:
        return body + script
    return body[:end] + script + body[end:]


class Handler(BaseHTTPRequestHandler):
    def log_request(self, *args):
        pass  # Only events sent by the app go into the inbox.

    @property
    def path_only(self):
        return unquote(self.path.partition("?")[0])

    def reply(self, status, body, content_type, etag=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if etag is not None:
            self.send_header("ETag", f'"{etag}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json_reply(self, status, value, etag=None):
        self.reply(status, json.dumps(value).encode(), "application/json", etag)

    def do_GET(self):
        path = self.path_only
        if path == "/_slate/live.js":
            self.reply(200, LIVE_JS, "text/javascript")
            return
        with connect(self.server.database) as db:
            if path == "/_slate/revision":
                revision, = db.execute("SELECT revision FROM slate").fetchone()
                self.json_reply(200, revision)
                return
            if path == "/_slate/state":
                state, version = db.execute("SELECT state, state_version FROM slate").fetchone()
                self.reply(200, state.encode(), "application/json", version)
                return
            if path.endswith("/"):
                path += "index.html"
            revision, body = db.execute("""
                SELECT revision, body FROM slate LEFT JOIN files ON files.path = ?
            """, (path,)).fetchone()
        if revision == 0 and path == "/index.html":
            body = WAITING_PAGE
        if body is None:
            self.json_reply(404, {"error": "File not found."})
            return
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if mime == "text/html":
            body = live_page(body, revision)
            mime = "text/html; charset=utf-8"
        self.reply(200, body, mime)

    do_HEAD = do_GET

    def read_json(self):
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise ValueError("Cross-site writes are disabled.")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Use Content-Type: application/json.")
        length = int(self.headers.get("Content-Length", "-1"))
        if not 0 <= length <= MAX_JSON:
            raise ValueError("Provide a JSON body of up to 1 MiB.")
        value = json.loads(self.rfile.read(length).decode("utf-8"))
        json.dumps(value, allow_nan=False)
        return value

    def do_PUT(self):
        if self.path_only != "/_slate/state":
            self.json_reply(404, {"error": "Unknown endpoint."})
            return
        try:
            state = self.read_json()
        except (ValueError, RecursionError) as error:
            self.json_reply(400, {"error": str(error)})
            return
        expected = self.headers.get("If-Match")
        with connect(self.server.database) as db:
            updated = db.execute("""
                UPDATE slate SET state = ?, state_version = state_version + 1
                WHERE ? IS NULL OR ? = '*' OR ? = '"' || state_version || '"'
                RETURNING state_version
            """, (json.dumps(state), expected, expected, expected)).fetchone()
        if updated is None:
            self.json_reply(412, {"error": "State changed. Read the current state and try again."})
        else:
            self.json_reply(200, state, updated[0])

    def do_POST(self):
        if self.path_only != "/_slate/events":
            self.json_reply(404, {"error": "Unknown endpoint."})
            return
        try:
            event = self.read_json()
            if not isinstance(event, dict) or not isinstance(event.get("type"), str) or not event["type"].strip():
                raise ValueError("An event needs a nonempty string type.")
            with connect(self.server.database) as db:
                event_id = db.execute("INSERT INTO events(type, data) VALUES (?, ?)",
                                      (event["type"], json.dumps(event.get("data")))).lastrowid
        except (ValueError, RecursionError) as error:
            self.json_reply(400, {"error": str(error)})
            return
        self.json_reply(201, {"id": event_id})


def read_events(database, after, follow, through=None):
    while True:
        with connect(database) as db:
            rows = db.execute("""
                SELECT id, utc, type, data FROM events
                WHERE id > ? AND (? IS NULL OR id <= ?) ORDER BY id LIMIT 100
            """, (after, through, through)).fetchall()
        for after, utc, kind, data in rows:
            print(json.dumps({"id": after, "utc": utc, "type": kind, "data": json.loads(data)}), flush=True)
        if rows:
            continue
        if not follow:
            return
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"database file (default {DEFAULT_DB})")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="serve the active app on loopback")
    serve.add_argument("--port", type=int, default=4173)
    publication = commands.add_parser("publish", help="replace the active app from a directory")
    publication.add_argument("directory", type=Path)
    events = commands.add_parser("events", help="read the event inbox as JSON lines")
    events.add_argument("--after", type=int, default=0, metavar="ID")
    bounds = events.add_mutually_exclusive_group()
    bounds.add_argument("--follow", action="store_true", help="keep reading as new events arrive")
    bounds.add_argument("--through", type=int, metavar="ID", help="read through this event ID, inclusive")
    listener = commands.add_parser("listen", help="queue new inbox notifications for the owning Codex thread")
    listener.add_argument("--thread", default=os.environ.get("CODEX_THREAD_ID"), help="defaults to CODEX_THREAD_ID")
    listener.add_argument("--remote", help="owning Codex app-server address (default: local Codex daemon)")
    listener.add_argument("--remote-auth-token-env", help="name of a host-provisioned token variable")
    listener.add_argument("--once", action="store_true", help="forward the pending batch and exit")
    args = parser.parse_args()
    initialize(args.db)
    if args.command == "publish":
        print(f"Published revision {publish(args.db, args.directory)}")
    elif args.command == "events":
        read_events(args.db, args.after, args.follow, args.through)
    elif args.command == "listen":
        listen(args.db, args.thread, args.remote, args.remote_auth_token_env, args.once)
    else:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.database = args.db
            print(f"Serving Slate on http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        sys.exit(str(error))

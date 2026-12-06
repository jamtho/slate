# Slate

Slate gives an agent a web page it can revise while someone is using it. Publish a directory of HTML, CSS, JavaScript and other assets. The open page picks up the new version at the same URL. App files, shared JSON state, and an event inbox live in a single SQLite database.

## Run a slate

Use Python 3.10+ with SQLite 3.35+. There are no package dependencies.

```sh
python3 slate.py publish examples/colour-study
python3 slate.py serve
```

Open [the local slate](http://127.0.0.1:4173/), or the HTTPS URL your host forwards to it. The example saves the chosen colour as state. **Send colour to agent** adds a separate event to the inbox.

In a second terminal, read events as they arrive.

```sh
python3 slate.py events --follow
```

To revise the app, edit your source directory and run `python3 slate.py publish path/to/app` again. The server and URL stay in place. Foreground pages check for a revision every 1.5 seconds and when they become visible. Restarting the process with `python3 slate.py serve` reopens the last publication, state, and inbox.

For an example revision, publish `examples/colour-mix` while the colour study is open. It pairs Lapis and Clay, the first two colours sent from the original study. Adjusting the blend updates the shared state. **Send mix to agent** records the proportions and resulting sRGB colour in one event.

To pin a submitted mix for comparison, set `lapisClayReference.clayPercent` in shared state to its percentage of Clay (0–100). When the page loads, it shows the pinned swatch beside the adjustable mix.

For a text-based example, publish `examples/passage-review`. Tap a passage to write a note. Drafts survive reloads in the same tab, including when a revision changes or removes the quoted passage. Sending creates a `document.note` event with the original wording, the note, and the document, passage, and note IDs. To use your own document, edit the article in `index.html`. Give each document a distinct `data-document` value and keep passage IDs stable as you revise the text.

## Build an app

Include an `index.html` at the root of your directory. Use normal relative or root-relative asset URLs. Slate adds a small same-origin reload script to HTML responses. Each publish replaces the entire file set in one transaction. If a publish fails, the previous app stays available. A revision reloads the document, so save any state the next revision should restore.

| Request | Behaviour |
| --- | --- |
| `GET /_slate/state` | Read the app's JSON value, initially `null`. The response includes an `ETag`. |
| `PUT /_slate/state` | Replace the value with a JSON body. Pass the last `ETag` as `If-Match` to detect conflicting edits. A conflict returns HTTP 412. |
| `POST /_slate/events` | Send a JSON object with a string `type` and optional JSON `data`. HTTP 201 and an `id` acknowledge a committed event. |

Writes take `Content-Type: application/json` and up to 1 MiB per body. The app chooses its state shape, what to send, and when. For example, an app can send the selected observations when the user asks the agent to compare them.

```js
await fetch('/_slate/events', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ type: 'compare', data: { observations: [12, 19] } }),
});
```

The agent can read the inbox once with `python3 slate.py events`, or resume with `python3 slate.py events --after 42 --follow`. Each output line contains the ID, UTC timestamp, type, and data. Reads are repeatable.

## Deliver events to a Codex session

On a POSIX host with a Codex CLI that supports `codex queue`, run the listener where it can open the Slate database and reach the app server that owns the thread.

```sh
python3 slate.py listen --thread "$CODEX_THREAD_ID"
```

The listener groups pending event IDs into a notification, queues it for that thread, and asks Codex to resume it. The notification includes a command to read just that batch from the inbox. The agent chooses whether and how to revise the app.

If the session belongs to a remote app server, use its host-provisioned connection. This example reads the endpoint from `SLATE_CODEX_REMOTE` and the bearer token from `SLATE_CODEX_TOKEN`.

```sh
python3 slate.py listen --thread "$CODEX_THREAD_ID" --remote "$SLATE_CODEX_REMOTE" --remote-auth-token-env SLATE_CODEX_TOKEN
```

The agent receiving the message needs access to the worker paths in the read command. Use `--once` to try a pending batch and exit. On success the listener saves the last queued ID per thread in SQLite. An unsuccessful queue leaves the batch pending. The continuous listener retries with backoff. Codex can accept a message even when it cannot immediately resume a turn. A crash between queue acceptance and saving the ID can repeat a notification; its event IDs stay the same.

## Storage and hosting

The default database is `~/.local/state/slate/slate.db`. To select a different slate, pass `--db /path/to/slate.db` **before** the command on each invocation. Keep the database outside the app directory. Publish a directory containing only browser assets. Slate skips dotfiles and rejects symbolic links and the reserved `_slate/` path.

The server listens on loopback. Use `serve --port PORT` to change the port. On the Hetzner worker, keep the default port 4173 behind the host-managed tailnet route. Each database serves one shared app. Anyone with access to its URL can use its state and event endpoints. Publishing and reading the inbox use the local CLI.

Run the integration tests with `python3 -m unittest -v`.

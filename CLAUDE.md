# fig

A self-hosted web music player with the Amarok 1.4 way of listening. The design
is in `docs/spec.md`, `docs/spec-phase-2.md`, `docs/spec-phase-3.md`, and
`docs/spec-radio.md`, formulas and constants are in `docs/reference-survey.md`, and
the tasks are in `docs/plans/fig-v1.md`, `docs/plans/fig-phase-2.md`,
`docs/plans/fig-phase-3.md`, and `docs/plans/fig-radio.md`.
The plans' "Shared contracts" bind both sides of the API.

`make setup` once, then `make -j check` is the whole gate.

`mcp/` is a separate service with its own packages: `make setup-mcp` once, then
`make -j check-mcp`. Never edit the files that `mcp/shared.lock` covers.

## Global constraints

- License GPL-3.0-or-later. A ported file keeps the original copyright lines and
  names its source file and commit.
- Python 3.12 is the oldest supported version. No ORM. No component library. No
  new runtime dependency without saying why in the PR.
- The server never writes under `/music`. Everything it writes goes under `/data`.
- Public repository: no real host names, IP addresses, domains, or personal names
  in any file, commit, branch, or PR. Use `example.com`, 192.0.2.0/24, and Alex,
  Sam, or Jordan.
- PR text and docs use the Oxford comma, and no en dashes or em dashes.
- Tests need no network and no real library. Provider tests use recorded
  responses.
- Provider and tag text is rendered as text. `dangerouslySetInnerHTML` is a lint
  error.
- The home address is plain HTTP, so do not use browser features that need a
  secure context, such as `crypto.randomUUID`. Use `crypto.getRandomValues`.
- Nothing may depend on hover or right-click. Touch targets are at least 40 px
  high.
- Color tokens and font are those in spec 4.4. Fig purple marks only what is
  playing and the play button.

## Every task

1. Write the listed tests, run them, and see them fail for the expected reason.
2. Implement until they pass.
3. Run `make check` (the whole gate). It must pass.
4. Add one line to `CHANGELOG.md`, and one to the README feature table if a user
   can see the change.
5. Commit, open one PR against `main`, and wait for green CI.

`CHANGELOG.md`, `README.md`, and the registries are append-only.

## Where things plug in

| To add | Append one line to |
|---|---|
| API router (its routes start with `/api/`) | `src/fig/api/registry.py` |
| Job handler | `src/fig/jobs/registry.py` |
| Job to run after each library scan | `src/fig/library/after_scan.py` |
| Lyrics, wiki, or cover provider | `src/fig/providers/registry.py` |
| Sidebar tab | `web/src/sidebar/registry.ts` |
| Context tab | `web/src/context/registry.ts` |

Schema changes are new files, `src/fig/migrations/NNNN_name.sql`, with the number
the plan gives. A migration has no `BEGIN` or `COMMIT` of its own.

- Routes reach settings and the database through `request.app.state.settings` and
  `request.app.state.db`.
- Background work: `request.app.state.jobs.add(kind, key, priority)` from a route,
  and `ctx.jobs.add(...)` from a handler, never inside a `db.write()` block. The
  rules for a handler are in `src/fig/jobs/worker.py`.
- Raise `fig.errors.ApiError(status, code, message)` for an error response. A
  request that fails validation gets 400.
- Tests use the fixtures in `tests/conftest.py`: `client`, `app`, `settings`,
  `db`, `library` (shared and read only), and `library_copy`.

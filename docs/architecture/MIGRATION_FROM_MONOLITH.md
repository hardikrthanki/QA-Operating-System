# Migration from the Block 1 monolith

## Starting point

- UI: `frontend/`
- API: `backend/app/main.py` on port 8000
- Data: `runtime_data/pios.db` and `runtime_data/projects/`
- Uncommitted analysis, share, and download work in the working tree

## Stage 1 moves

1. Keep `runtime_data/` in place. Do not recreate or wipe the `ooltool` project.
2. Copy the current UI, including analysis tabs, into `apps/web/`.
3. Copy the current API into `services/core/` and run it on port 8001.
4. Put the gateway on port 8000 so the UI contract stays `http://127.0.0.1:8000`.
5. Update the Playwright runner to load browser assets from `apps/web/node_modules`.
6. Leave `frontend/` and `backend/` unused after the new start scripts succeed, or keep them only as a short compatibility note in the README.

## Compatibility

- Existing project UUIDs, source hashes, and evidence files stay valid.
- Production environments remain blocked.
- Credential values remain outside SQLite.
- `scripts/start.ps1` starts web, gateway, and core only.

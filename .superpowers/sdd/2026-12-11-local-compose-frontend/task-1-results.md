# Task 1 results: frontend builder and publication

Worktree: `feature/ontology-core` at the plan's base commit `f2f88f0`.

## RED

- A copied source tree contained markers for `dist/host-only`, `node_modules/host-only`, `.env`, `.env.local`, `test-results/host-only`, and `.git/host-only`. The temporary `COPY . /probe/` image failed its absence assertions with exit 1, confirming those files entered the context before `.dockerignore` existed.
- `docker build -f infra/frontend/Dockerfile -t sportclubai-frontend-build-test .` failed with exit 1 because the Dockerfile path did not exist.

## Implementation and environment finding

- Added the scoped Dockerfile, publication script, and `.dockerignore`.
- `node:24-alpine` failed `npm ci`: npm 11.21.3 rejected the current lockfile as out of sync. `node:22-alpine` ran `npm ci` but Vite then lacked the lockfile-absent musl Rolldown binding. The package lock has GNU x64 bindings, so the final builder uses `node:22-slim`; package.json allows Node `^22.18.0`.
- The first nested-marker probe showed Docker did not filter nested ignored paths with only basename rules. Added `**/` forms, reran the probe, and confirmed every nested marker was excluded while `backend/Dockerfile` and the ontology file remained present.

## GREEN and failure preservation

- `docker build -f Dockerfile.probe -t sportclubai-task1-context-final .` in the marker-filled source copy: exit 0. The probe checked root and nested marker classes (`.git`, env files, local files, `node_modules`, `dist`, `dist-ssr`, test results, Playwright report, coverage, pytest cache, and Python cache), plus retention of backend and ontology inputs.
- `docker build -f infra/frontend/Dockerfile -t sportclubai-frontend-build-test .` in that copy: exit 0. An image inspection command confirmed marker files were absent.
- The builder published to named volume `sportclubai_task1_20261211_1796930708_210`. HTML, its referenced JS/CSS, and `favicon.ico` were present. The published checksums before failures are recorded in `published-before-failures.txt`.
- Compilation-failure invocation using `--entrypoint sh` and `printf "\\nconst = ;\\n" >> /app/src/main.js`: exit 1. HTML, referenced JS/CSS, favicon, and volume entries retained the same checksums/state.
- Valid image with the same volume mounted read-only: exit 1 at creation of the volume staging directory. HTML, referenced JS/CSS, favicon, and volume entries retained the same checksums/state.
- `sh -n infra/frontend/publish.sh` and `git diff --check` passed.
- The repository already had an ignored host `dist/` at the time of this task. The builder ran only in containers and did not write to it.

Disposable Task 1 volumes created during the iterative checks (left in place):

- `sportclubai_task1_20261211_1796930489_18003`
- `sportclubai_task1_20261211_1796930561_8602`
- `sportclubai_task1_20261211_1796930588_32060`
- `sportclubai_task1_20261211_1796930708_210`

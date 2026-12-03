# QuestionAir

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
  <img src="assets/banner-light.svg" alt="QuestionAir">
</picture>

QuestionAir is a Python questionnaire engine for developers who want to run the same form in a terminal and a web app. Start with a JSON file and no database. Add the SQLite-backed API when you need published revisions, saved responses or server-side grading.

## Quick start

From the repository root, with Python 3.10 or later:

```sh
python -m pip install .
questionair form examples/intake.json
```

Choose `Talk` at the first prompt. The form skips the workshop questions and asks for feedback. If you enter `More field examples`, the response on stdout is:

```json
{"track": "Talk", "feedback": "More field examples"}
```

Prompts go to stderr, so redirecting stdout saves just the answers. No API token, Node installation or model is needed for this example.

## Embed a form in Python

```python
import json
from pathlib import Path
from questionair.forms import Form

form = Form(json.loads(Path('examples/intake.json').read_text()))
answers = form.validate({'track': 'Talk', 'feedback': 'More field examples'})
```

Compile once and start a `form.session()` for each respondent. Read `session.current` to render the next question and call `session.submit(value)` to advance. An invalid answer leaves the session on the same question.

For pages, conditional repeats, constraints, calculated fields and translations, see the [version 2 household intake](tests/fixtures/v2-intake.json). To try it in French and save after each answer:

```sh
questionair form-lint tests/fixtures/v2-intake.json --json
questionair form tests/fixtures/v2-intake.json --locale fr --save draft.json
questionair form tests/fixtures/v2-intake.json --resume draft.json --save draft.json
```

A checkpoint records the form revision and explicit skips, not just answers. Restoring it against a different revision fails rather than applying answers to questions that have changed.

## Run the web workspace

Install the optional API and start it in one terminal. The token prompt below is for Bash; use a random token of at least 32 characters.

```bash
python -m pip install '.[api]'
questionair import examples/bank.jsonl
read -rs -p 'Admin token: ' QUESTIONAIR_ADMIN_TOKEN
export QUESTIONAIR_ADMIN_TOKEN
python -m uvicorn backend.main:app
```

In another terminal, with Node 20.9 or later:

```sh
npm ci
npm run build -w @questionair/react
npm run dev -w frontend
```

Open `http://localhost:3000` for a practice quiz or `/builder` to author a form. Saving a draft does not publish it. Preview a branch, publish the revision, then send respondents to `/forms/<id>`. Use `/bank` to select questions, `/generation` to review generated candidates and `/results` to inspect or export responses. API documentation is served at `http://localhost:8000/docs`.

For your own React app, use the [renderer package](packages/react) instead of the Next.js demo. Its HTTP controller sends answers to the canonical engine; it does not ship a second scoring implementation.

## Manage a question bank

| Task | Command |
|---|---|
| Append authored questions | `questionair import examples/bank.jsonl` |
| Search by text and exact tag | `questionair bank-search algebra --tag math` |
| Export questions, revisions and publications | `questionair archive-export > bank.archive` |
| Restore an archive without duplicating matching records | `questionair --db restored.db archive-import bank.archive` |

JSONL imports append on every run. Archives preserve question identities, but exclude attempts and capabilities; they are not full database backups. With a configured local Ollama model, the [generator](QuestionGenerator) can stage candidates using `--review` instead of appending them directly.

## Configuration and privacy

- `QUESTIONAIR_DB` selects the SQLite file. Use an absolute path when the CLI, API and generator start in different directories.
- `QUESTIONAIR_ORIGINS` sets allowed browser origins. `NEXT_PUBLIC_API_BASE_URL` points the demo at the API. Never put an admin token in a `NEXT_PUBLIC_*` setting.
- Offline assessments contain inspectable answer keys. Use server-backed attempts to keep scoring keys out of a respondent’s browser. A downloaded resume file grants access to that attempt; treat it as a credential.
- Legacy practice endpoints are disabled by default. Enabling `QUESTIONAIR_ENABLE_LEGACY_API=1` exposes routes that return answer keys.

## Development

```sh
python -m pip install '.[api,test]'
python -m unittest discover -s tests
python -m unittest backend.test_api backend.test_attempts QuestionGenerator.test_generator
npm ci
npm run contracts:check && npm run typecheck && npm run lint && npm run build
npx playwright install chromium
npm run test:e2e
```

See [Contributing](CONTRIBUTING.md) for changes and [Security](SECURITY.md) for private vulnerability reports.

## License

[Apache License 2.0](LICENSE).

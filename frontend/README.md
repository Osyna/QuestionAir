# QuestionAir demo

Run commands from the repository root with Node 20.9 or later:

```sh
npm ci
npm run build -w @questionair/react
npm run dev -w frontend
```

The demo needs the [QuestionAir API](../README.md#take-a-quiz-in-the-browser). Set `NEXT_PUBLIC_API_BASE_URL` before starting Next if the server is not on port 8000 of the same host. Never put the admin token in a `NEXT_PUBLIC_*` variable.

The `/` route starts a practice quiz from the bank. `/forms/<id>` starts an attempt on a published form. `/builder`, `/bank`, `/generation` and `/results` share one author workspace; locking or refreshing it discards the in-memory credential.

For a different host app, import `Questionnaire` and `createHttpController` from `@questionair/react` and import `@questionair/react/styles.css`. The host supplies the public definition, initial attempt state and capability returned by the API. `createControlledController` instead delegates mutations to a host-provided dispatcher. Neither controller grades answers in JavaScript.

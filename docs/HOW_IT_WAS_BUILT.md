# How it was built

The code was written with AI coding agents. This page describes the process that kept the result checkable: a
working app built feature by feature with tests, a person reviewing every change before it was committed,
independent reviews that probe the running app, and evaluations that decide whether a change is kept.

## 1. A narrow contract for the model

The first design decision was what the model may produce. It never writes HTML or CSS: it calls one of 14 tools that
change a JSON site state, and each tool validates its input before a new version is saved
([ARCHITECTURE.md](ARCHITECTURE.md), sections 5 and 6). Everything else was built around that contract: versioned
snapshots with Undo and Redo, a renderer that only sets `textContent`, and guardrails that check the resulting site.

## 2. What the model is not trusted with

| Decision | Made by |
|---|---|
| Whether a colour is readable | the contrast audit in code, on every rendered pair of the resulting site |
| Which values a style may take | whitelists and ranges per tool; no free-form CSS |
| Whether the client approved the site | a calibrated yes/no check read from the model's log-probabilities, with the assistant's own question as context ([DECISIONS.md](DECISIONS.md)) |
| What an approval ticket records | the client's words, the gate's probabilities and the diff since the last approved version, written by the agent loop, never by the model |
| What leaves the app | only a version with an approval ticket, as one HTML page drawn by the same renderer as the preview |
| What the user sees when something breaks | a plain sentence; the exception stays in the server log |

## 3. A person reviews every change

Each round of work ended uncommitted. A person ran the app, tried the scenarios by hand (voice, screenshots, dark
mode, tickets) and read the diff; only then was it split into small commits, each of which passes the whole suite on
its own. Nothing was pushed without that person's explicit approval.

## 4. Independent reviews that probe the app

A separate review read the code and **probed the running app**: colour changes in an order that made earlier cards
unreadable (1.05:1), thirty short turns that grew one request to about 50 k characters, a 4.8 MB file loaded as a
Skill, a thousand requests without a cookie, two editors saving at the same moment (40 edits lost), a bare "yes"
judged without the question it answered. Every finding became a work item with the file and function, a fix and a
test. The rule for each item:

1. write the test that shows the problem, and see it fail;
2. fix it;
3. run the whole suite and the linter; update the README where behaviour or a number changed.

## 5. Evaluations decide

- **Real-model evals** (`evals/run_evals.py`) send realistic requests in English and Bulgarian, with screenshots and
  spoken commands, to each local model on a fresh site, and grade the final site state, the tools used and the reply,
  not the wording. The report gives a 95 % interval (Wilson) for the pass rate and, with `--repeat`, the share of
  cases that pass in every run (pass^k). Every failure is read and classified before anything changes.
- **Record and replay:** one model's answers are recorded once (`--record`) and replayed in CI without a GPU
  (`--replay`). With the answers held fixed, the agent loop, the tools, the guardrails and the gate must give the
  recorded outcomes; a request that changed fails the job until it is recorded again on purpose.
- **A held-out set** of requests and sign-off messages was written after development by a separate review and is
  kept outside the repository; the agent that changes the code runs it but never opens its cases. It is reported
  apart from the development numbers, and nothing is tuned on it.
- **Calibration** for the sign-off gate is measured on labelled messages per model; changing the gate's question
  changes its prompt hash and requires a new calibration.

## 6. What this does not prove

The evals are small (tens of requests per model), so one run's pass rate has a wide interval. The fake LLM in the
tests is only as faithful as the scripts written for it. Voice is measured on synthesised speech, not on real
microphones or noise; screenshots are drawn, not taken from real sites.

# skill-distill

A frontier model did a task well. Can an open-weight model do the same task, given the right instructions?

`skill-distill` is a skill for Claude Code or Codex (the **teacher**). You call it at the end of a good
session and name a **student**: an agent harness plus a model, for example omp with DeepSeek-V4.1-Flash.
The teacher then loops:

1. reads the session and writes a skill for the student;
2. starts the student in tmux, on a fresh copy of the starting state, with the original prompt and the skill;
3. compares what the student produced with what the reference produced;
4. finds the first place the student went wrong and fixes the skill there;
5. runs again, three trials per version, until the student matches the reference.

You make the final call: the teacher shows you the reference and the student's best results side by side,
and the skill counts as done only when you accept it.

The result is two things: the reusable **operator skill** in this repo, and a **produced skill** for one task,
one model and one harness.

## Install

```
git clone https://github.com/sybil-solutions/skill-distill
ln -s "$PWD/skill-distill/skills/skill-distill" ~/.claude/skills/skill-distill    # Claude Code
ln -s "$PWD/skill-distill/skills/skill-distill" ~/.agents/skills/skill-distill    # Codex
```

Requirements: `tmux`, `git`, Python 3.10+, and the student harness installed and pointed at its model.
For web results, `pip install playwright pillow && playwright install chromium`.

## Use

At the end of a session that went well:

> distill this session into a skill for omp with deepseek-v4.1-flash on my local server

The teacher follows [`skills/skill-distill/SKILL.md`](skills/skill-distill/SKILL.md). You can watch the
students work with `tmux attach -t distill-<task>`.

### Hermes sessions (frontier teachers: Astra, Claude, GPT, local GLM)

Hermes keeps every session — including frontier-model chats such as `gpt-6.3-astra`,
`claude-opus-5-5`, `gpt-6.2-sol` — in `~/.hermes/state.db`. `hermes_distill.py` lists and extracts them,
records the real teacher model/provider in `run.json`, and writes the reference in time order.

```
python3 hermes_distill.py list --model astra                 # every astra session, ended or active
python3 hermes_distill.py list --model gpt-6.3 --status ended
python3 hermes_distill.py extract --model gpt-6.3-astra       # newest ended astra session
python3 hermes_distill.py extract --title "Spark Dash" --include-active   # allow ended_at IS NULL
python3 hermes_distill.py extract --session <id-prefix>
```

Sessions with `ended_at IS NULL` are shown as `active` and require `--include-active` to extract
(they may still be in progress, or were abandoned mid-run). Override the DB or runs directory with
`HERMES_STATE_DB` / `HERMES_DISTILL_RUNS`.

## What's in it

| path | what |
|---|---|
| `skills/skill-distill/SKILL.md` | the loop the teacher follows |
| `skills/skill-distill/scripts/distill.py` | run bookkeeping: `init`, `trial`, `status`, `wait`, `evidence`, `verdict`, `ledger`, `report`, `accept` |
| `skills/skill-distill/scripts/extract_session.py` | Claude Code / Codex / omp session log → readable reference (drops system and AGENTS.md text) |
| `skills/skill-distill/scripts/capture_web.py` | serve a web app, drive it in headless Chromium, save screenshots and errors |
| `skills/skill-distill/adapters/` | one script per student harness: omp, pi, Codex, Claude Code, opencode |
| `hermes_distill.py` | Hermes `state.db` → readable reference for frontier-model teacher sessions (Astra/Claude/GPT/local GLM) |
| `run_trial.py` | run one trial with `hermes chat --oneshot` as the student harness |
| `skills/skill-distill/templates/student-skill/` | the starting shape of a produced skill |
| `examples/` | finished runs: the prompt, the produced skill, the ledger, screenshots |

## Rules the teacher follows

- The student gets the reference's prompt verbatim, a clean starting state, and the skill. Nothing else:
  the student harness's own global context files and skills are turned off where the harness allows it.
- The skill may not contain the reference's finished output or a script that writes it. It teaches the
  steps, decisions, traps and checks; short snippets only where the student can't get a part right otherwise.
- Three trials per skill version. One lucky run proves nothing.
- Checks are tested on the reference first. A check that fails on the reference is a broken check.
- Raw session logs stay in `runs/`, which is git-ignored: they contain your machine's paths and context.

## Adapters

| harness | status |
|---|---|
| omp (oh-my-pi) | tested |
| Codex CLI | tested as the teacher; as a student needs a provider in `STUDENT_ARGS` |
| Claude Code | written; open models need `ANTHROPIC_BASE_URL` to an Anthropic-compatible server |
| pi | written, untested |
| opencode | written, untested; its JSON log has no parser in `extract_session.py` yet |

## License

MIT

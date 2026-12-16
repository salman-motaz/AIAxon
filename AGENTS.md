# AGENTS.md — AIAxon

Instructions for any AI agent working in this repo (Antigravity, Claude Code, etc.).

## Before anything
1. Read `docs/intent.md` completely. It is the source of truth: what we build, why, what is in and out.
2. Read `docs/plan.md`. It says who does what and in which order.
3. If a request conflicts with the intent, is not covered by it, or you are unsure — **stop and ask**. Never widen the scope quietly.

## How to work on a step
- Work only on the step the team member names (e.g. "do S-1.1"). Don't start other steps.
- Before writing code, give a short plan (a few lines): files you will create or change, and why.
- When the step's **Done when** is true, tick it (`[x]`) in `docs/plan.md` in the same commit.
- After the step, explain each file briefly: what it does, why it is built this way, what to watch when changing it. The team must be able to explain every line to the college committee.
- Say clearly what you **verified** (ran, tested) and what you did **not**.

## Language
- Talk to the team in **Arabic** (Levantine), short, result first. Technical terms stay in English.
- Code, comments, commit messages and repo docs: **English**.
- UI text: through i18n only (Hebrew default, Arabic, English; RTL supported). Never hard-code UI strings.

## Rules that never bend (from the intent)
- The LLM **never calculates** and never invents a number. Every number comes from code.
- Nothing changes in a store without the owner's approval; every change is logged and can be undone.
- One store can never see another store's data (Row-Level Security). Every new table with store data gets isolation + a test.
- No purchase cost → no guessing; ask for it.
- Money is never a float (`Decimal` / `NUMERIC`). Times in UTC. VAT rate is a dated setting, never a constant.
- Access keys are encrypted and **never logged**. No customer personal data.

## Tests
Required (write them first) for: anything that computes money, anything that changes the store, and every anti-goal in intent §10 (e.g. "120 umbrellas at the end of winter"). Other code: tests as needed.

## Git
- **Never run `git commit` or `git push` yourself.** Before every commit, give the team member in the chat the exact commands to paste into the terminal (branch, `git add`, `git commit -m "..."`, `git push`). The commit message has **no AI attribution**: no `Co-Authored-By: Claude` (or any AI), no "Generated with…" line. Every commit on GitHub must show the team member as its author (intent §14).
- Branch per step: `feature/<step-id>-<short-name>` (e.g. `feature/S-1.1-shopify-oauth`).
- Merge to `dev` only when CI is green. `main` only at phase gates, and only when the team asks.
- Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Never commit secrets, `.env` files, or large data files.

## Ask the team first
- Deleting files or data, force-push, rewriting git history, pushing or merging to `main`.
- Changing anything in `docs/intent.md` (changes go to its Change log only) or a decision in `docs/adr/`.
- Anything that costs money or needs a credit card (budget is zero).
- Acting in the outside world: publishing, app reviews, platform permissions, messaging anyone.
- Touching a real store, a real ad account, real data or real secrets.
- A feature that isn't in the plan.
- Writing a result in the report that was not actually measured.

## Style
- Plain, well-known tools and simple code over clever abstractions. The team has basic experience.
- When a concept appears for the first time (RLS, OAuth, webhooks, migrations…), explain it in two or three plain sentences.

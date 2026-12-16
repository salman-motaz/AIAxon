# ADR-0003: The LLM never calculates

- **Status:** Accepted
- **Date:** 2026-12-16 · **Owner:** Moataz · **Plan step:** F-0.9 (built in F-0.8)

## Context
- A language model can write a number that sounds right but is wrong. One wrong number in a recommendation (profit, how much to order) costs the owner real money and destroys trust (intent §10 anti-goal: "The LLM shows the owner an invented number").
- Intent §5: **the LLM never calculates and never invents a number. Every number comes from code. An automated test checks that no number appears in an explanation unless it is in the code's output.**
- The LLM is still useful for words: the explanation in plain language, and general knowledge such as "umbrella = winter product" (no numbers, the owner confirms).
- The model is not chosen yet: a free cloud tier, decided when we reach it (intent §15, ADR-0001).

## Decision
Code computes; the LLM only words what code computed; a check in code stands between the LLM and the owner.

1. **One interface.** Business code talks only to `LLMProvider` (`backend/app/llm/base.py`, one method `complete(prompt) -> str`), never to a vendor library. The real model becomes one adapter later; nothing else changes.
2. **A fake provider.** `FakeLLM` (`backend/app/llm/fake.py`) returns a fixed text and records the prompts. Tests and development need no network, no keys and no money.
3. **The number check.** `invented_numbers(text, allowed)` (`backend/app/llm/number_check.py`) finds every number written with digits — Western, Arabic-Indic (٦٦) or Persian (۶۶) digits, with `,` `٬` thousands, `.` `٫` decimals, `.5`, `1e5` — and returns those whose value is not in `allowed`. Values are compared, so `66.00` equals `66`. It is pure code (no database, network or clock), so it runs in every CI run.
4. **One gate.** `explain(provider, prompt, allowed)` (`backend/app/llm/explain.py`) is the **only** way an LLM text reaches the owner. If the text has a number that is not in `allowed`, it raises `InventedNumberError` and the text is never shown.
5. **`allowed` = the decision's numbers.** The numbers come from the decision's `numbers` list (ADR-0004), written exactly as they will be shown: `18` for "18%", not `0.18`.

## Alternatives considered
| Option | Why not |
|---|---|
| Let the LLM calculate, and trust it | It invents plausible numbers; nothing would catch a wrong one |
| Ask the LLM to "check its own numbers" | The checker has the same weakness as the writer |
| Only a template with no LLM | Safe, but the explanations stay stiff, and the plan asks for plain-language explanations (§5) |
| LLM writes placeholders (`{profit}`) that code fills in | Good idea, can be added later; the number check is still needed, because nothing stops the model from writing a digit outside a placeholder |
| Allow numbers "close enough" to the real ones | A rounded or near number is still a number the code did not compute |

## Consequences
- **Rule:** every LLM text shown to the owner goes through `explain()`. Calling a provider directly for owner-facing text is a bug.
- **Rule:** the code must pass every number it wants shown, in the form it will be written (percentages as `18`, dates as their day/month/year parts).
- The check is strict on purpose: a product name with digits ("iPhone 15") fails unless 15 is allowed. When that happens, the caller adds the number on purpose; the check is never loosened.
- **Known limits** (written in the code): numbers written as words ("four", "ארבעה", "أربعة"), superscripts (²) and circled digits (①) are not caught; `99,15` (European decimal) is read as 99 and 15, each still checked. The prompt must ask for digits only.
- A refused text means no explanation for that decision, not a wrong one. The decision still shows its numbers (ADR-0004); the owner is never blocked.
- Swapping the LLM vendor touches one adapter file; the check and its tests stay the same.
- Proven by `backend/tests/test_llm_number_check.py`: the intent example ("4 days … Order 66") passes, and the same text with an invented 70 is refused, in CI.

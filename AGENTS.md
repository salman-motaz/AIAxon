# AGENTS.md — AIAxon

**Before any step, read `docs/intent.md` in full. If a step conflicts with it or is not covered by
it, stop and ask.** It holds why we build this, what success and failure mean, what is in and out,
and how to work with us. Order when sources disagree: the team's latest message > `docs/intent.md`
> `docs/adr/` > the Technical Foundation doc.

If something we ask is already answered in `docs/intent.md`, say so and point to the section instead
of deciding it again. Never rewrite the intent: add every change to its Change log (§16).

Essentials (details in `docs/intent.md`):
- Talk to us in Arabic (Levantine), short, result first. Code, comments, commits and repo docs in English.
- Users: online stores in Israel. The product speaks the store's language: Hebrew first, Arabic and
  English supported, RTL from the first screen. ₪ and VAT as a dated setting.
- The LLM never calculates, never invents a number and never executes. Nothing happens without the
  owner's approval; actions are logged and can be undone.
- Money is never a float. Times stored in UTC. One store never sees another's data.
- Zero budget: nothing paid or needing a credit card without asking.
- Say clearly what was verified and what was not.

ML work is in `ml/`; see `ml/README.md` for the current step.

"""A fake LLM for tests: it returns a fixed reply. No network, no keys."""


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []  # every prompt it was asked, so tests can check them

    async def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply

"""The reading aids' prompts, over the shared llm-caller transport.

The transport itself (client, model, endpoint) lives in the llm-caller
package and is configured entirely by environment variables, so the same
code runs against the local server and against the Anthropic API.
"""

import anthropic

import llm_caller as llm

# Re-exported so routes can catch it without knowing about the package.
LLMError = llm.LLMError


class LLMCaller:
    DEFAULT_TEMPERATURE = 0.7

    def __init__(self):
        self._client = None

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = llm.client()
        return self._client

    def _call_api(
        self,
        system: str,
        user_content: str,
        max_tokens: int = 1000,
        temperature: float = DEFAULT_TEMPERATURE,
    ) -> str:
        try:
            message = self.client.messages.create(
                model=llm.model(),
                max_tokens=max_tokens,
                temperature=temperature,
                system=system,
                messages=[{"role": "user", "content": user_content}],
            )
        except anthropic.AnthropicError as e:
            raise LLMError(str(e)) from e
        return message.content[0].text

    def ask_question(self, context: str, question: str) -> str:
        system = (
            "You are a helpful personal assistant who answers general inquiries your manager has when reading. "
            "Provide clear answers which are as concise as possible."
        )
        user_content = f"Context: {context}\n\nQuestion: {question}"

        return self._call_api(system=system, user_content=user_content)

    def explain(self, text: str, context: str) -> str:
        """One action for "what does this mean?": defines a word, translates
        foreign text, or glosses a passage, depending on what was selected."""
        system = (
            "You help someone reading a book understand a selection. Look at the "
            "selected text and its surrounding context, then do exactly one of:\n"
            "- If it is not in English: give the English translation, then a "
            "short note on anything a translation loses.\n"
            "- If it is a single word or short phrase in English: define it as it "
            "is used here, in one or two sentences.\n"
            "- If it is a longer English passage: explain what it means and any "
            "reference or allusion a reader might miss, in at most three sentences.\n"
            "No preamble, no restating the selection."
        )
        user_content = f"Selection: {text}\nContext: {context}"
        return self._call_api(system=system, user_content=user_content, max_tokens=400)
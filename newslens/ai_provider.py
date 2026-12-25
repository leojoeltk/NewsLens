from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import AppConfig


class AIProviderError(RuntimeError):
    """Raised when an external AI model call fails."""


class AIProviderAdapter:
    """Adapter for optional configured AI models (OpenAI, Gemini, or OpenAI-compatible)."""

    def __init__(self, config: AppConfig) -> None:
        self.provider = config.ai_provider.lower()
        self.api_key = config.ai_api_key
        self.model = config.ai_model or self._default_model(self.provider)
        self.base_url = config.ai_base_url or self._default_base_url(self.provider)
        self.timeout = config.ai_timeout_seconds
        self.enabled = config.ai_enabled

    @staticmethod
    def _default_model(provider: str) -> str:
        if provider == "gemini":
            return "gemini-2.5-flash"
        if provider == "openai":
            return "gpt-4o-mini"
        return ""

    @staticmethod
    def _default_base_url(provider: str) -> str:
        if provider == "openai":
            return "https://api.openai.com/v1"
        if provider == "gemini":
            return "https://generativelanguage.googleapis.com/v1beta"
        return ""

    def describe(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "provider": "none",
                "model": None,
                "label": "Local heuristics only (no AI provider configured)",
            }
        return {
            "enabled": True,
            "provider": self.provider,
            "model": self.model,
            "label": f"{self.provider} ({self.model})",
        }

    def _chat_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.enabled:
            raise AIProviderError("No AI provider configured.")

        if self.provider == "gemini":
            return self._call_gemini(system_prompt, user_prompt)
        if self.provider in {"openai", "openai_compatible"}:
            return self._call_openai(system_prompt, user_prompt)
        raise AIProviderError(f"Unsupported AI provider: {self.provider}")

    def _call_openai(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            return json.loads(content)
        except Exception as err:
            raise AIProviderError("Configured AI model call failed.") from err

    def _call_gemini(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
        except Exception as err:
            raise AIProviderError("Configured Gemini model call failed.") from err

    def summarize_and_analyze(self, title: str, text: str, language_name: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        system = (
            "You are NewsLens, a careful news-analysis assistant. Respond with strict JSON only. "
            "Ground every point in the provided article text. Never invent facts, quotes, entities, or sources. "
            "Sentiment/tone is not political stance or factual accuracy."
        )
        prompt = (
            f"Analyze this article ({language_name}). Return JSON with keys:\n"
            '- "summary": concise 2-4 sentence summary grounded in the text\n'
            '- "key_points": list of up to 5 concise factual takeaways from the text\n'
            '- "tone": one of "Neutral", "Supportive", "Critical"\n'
            '- "tone_rationale": short explanation grounded in wording\n'
            '- "entities": {"people": [...], "organizations": [...], "locations": [...]}\n'
            '- "claims": list of up to 8 attributed or factual claim sentences copied verbatim from the text\n\n'
            f"Title: {title}\n\nArticle:\n{text[:18000]}"
        )
        try:
            result = self._chat_json(system, prompt)
            if not isinstance(result, dict) or not result.get("summary"):
                return None
            return result
        except AIProviderError:
            return None

    def explain_sentence(self, sentence: str, context: str, tags: list[str]) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        system = (
            "You explain why a specific news sentence was highlighted for readers. "
            "Respond with strict JSON only. Stay strictly grounded in the sentence and immediate context. "
            "Do not claim factual truth or political bias."
        )
        prompt = (
            f"Highlight categories: {', '.join(tags) or 'general'}.\n"
            f"Target sentence: {sentence}\n"
            f"Surrounding context: {context[:1500]}\n"
            'Return JSON: {"explanation": "2-3 concise sentences explaining the wording signal and context", '
            '"caveat": "1 short sentence reminding that wording signals are not bias or fact checks"}'
        )
        try:
            data = self._chat_json(system, prompt)
            if isinstance(data, dict) and data.get("explanation"):
                return {
                    "explanation": str(data["explanation"]),
                    "caveat": str(data.get("caveat") or "Language signals do not establish factual accuracy or bias."),
                    "method": f"AI-assisted explanation ({self.model})",
                }
        except AIProviderError:
            return None
        return None

    def compare_synthesis(self, articles: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not self.enabled or len(articles) < 2:
            return None
        system = (
            "You compare multiple news articles neutrally. Respond with strict JSON only. "
            "Never declare contradictions as verified facts; treat discrepancies as candidates for human review. "
            "Do not assign political ideology without explicit evidence."
        )
        compact = [
            {
                "id": a["id"],
                "title": a["title"],
                "source": a.get("source_name", "Pasted text"),
                "summary": a["summary"],
                "claims": a.get("claims", [])[:5],
            }
            for a in articles
        ]
        prompt = (
            "Compare these articles and return JSON:\n"
            '- "written_explanation": 2-4 neutral sentences summarizing coverage similarities and differences\n'
            '- "common_facts": list of up to 5 shared points across articles\n'
            '- "perspective_differences": list of up to 5 observable emphasis or framing differences\n'
            '- "semantic_similarity": object mapping "idA-idB" (sorted numeric ids) to integer 0-100 estimate\n'
            '- "contradiction_candidates": list of objects {"left_id": int, "right_id": int, "topic": str, "reason": str}\n\n'
            f"Articles:\n{json.dumps(compact, ensure_ascii=False)}"
        )
        try:
            data = self._chat_json(system, prompt)
            if isinstance(data, dict) and data.get("written_explanation"):
                return data
        except AIProviderError:
            return None
        return None

    def answer_question(self, question: str, articles: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        system = (
            "You answer reader questions strictly from the provided article passages. "
            "Respond with strict JSON only. If the provided text does not contain the answer, "
            "explicitly say the analyzed text does not contain enough information. "
            "Cite exact article titles and short verbatim quotes."
        )
        bundle = [
            {
                "id": a["id"],
                "title": a["title"],
                "source": a.get("source_name", "Pasted text"),
                "text": a["article_text"][:9000],
            }
            for a in articles[:5]
        ]
        prompt = (
            f"Question: {question}\n\n"
            'Return JSON: {"answered": bool, "answer": str, '
            '"citations": [{"article_id": int, "title": str, "passage": str}]}\n\n'
            f"Sources:\n{json.dumps(bundle, ensure_ascii=False)}"
        )
        try:
            data = self._chat_json(system, prompt)
            if isinstance(data, dict) and data.get("answer"):
                return {
                    "answered": bool(data.get("answered", True)),
                    "answer": str(data["answer"]),
                    "citations": data.get("citations") if isinstance(data.get("citations"), list) else [],
                    "method": f"AI-grounded Q&A ({self.model})",
                }
        except AIProviderError:
            return None
        return None

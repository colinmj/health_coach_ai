import json as _json
import logging

from anthropic._exceptions import OverloadedError as AnthropicOverloadedError
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage

from agent.models import FAST_MODEL

logger = logging.getLogger(__name__)


async def _generate_followups(human_text: str, ai_text: str) -> list[str]:
    """Make a single non-streaming LLM call to generate 2-3 follow-up questions."""
    try:
        llm = ChatAnthropic(
            model_name=FAST_MODEL, effort="low", timeout=15, max_tokens=1024
        ).with_retry(
            retry_if_exception_type=(AnthropicOverloadedError,),
            stop_after_attempt=3,
            wait_exponential_jitter=True,
        )
        response = await llm.ainvoke([
            SystemMessage(content=(
                "Given this health coaching exchange, choose the right follow-up chips to show:\n\n"
                "1. If the coach's reply ends with a yes/no question — e.g. 'Would you like me to...', "
                "'Shall I...', 'Do you want to...', 'Should I...', 'Are you...', 'Can I...' — "
                'output EXACTLY: ["Yes please!", "No thanks!"]\n\n'
                "2. Otherwise, suggest 2-3 short, specific follow-up questions the user might want to ask. "
                "Questions MUST be from the user's perspective using 'I' or 'my' — never 'you' or 'your'. "
                "Output ONLY a JSON array of strings, nothing else."
            )),
            HumanMessage(content=f"User asked: {human_text}\n\nCoach replied: {ai_text[:400]}"),
        ])
        if isinstance(response.content, str):
            raw = response.content
        elif isinstance(response.content, list):
            raw = " ".join(
                b.get("text", "") for b in response.content
                if isinstance(b, dict) and b.get("type") == "text"
            )
        else:
            raw = ""
        start = raw.find('[')
        end = raw.rfind(']')
        if start == -1 or end == -1 or end <= start:
            return []
        questions = _json.loads(raw[start:end + 1])
        if isinstance(questions, list):
            return [q for q in questions if isinstance(q, str)][:3]
        return []
    except Exception:
        return []

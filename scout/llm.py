"""All model setup lives here, so the provider can be swapped in one place."""
import hashlib
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI

from scout import mode

load_dotenv()

PRIMARY_MODEL = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "gemini-3.5-flash")


# replay mode only: the same question to the same model is answered from disk
CACHE_DIR = Path(__file__).resolve().parent.parent / "raw_cache" / "llm"     # git-ignored


def _cached_in_replay(chain, kind, to_text, from_text):
    """kind = what is being asked for (schema or tools). Live mode always calls the model."""
    def call(prompt):
        if mode.is_live():
            return chain.invoke(prompt)
        key = json.dumps([PRIMARY_MODEL, FALLBACK_MODEL, kind, prompt], sort_keys=True)
        path = CACHE_DIR / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        if path.exists():
            return from_text(path.read_text(encoding="utf-8"))
        reply = chain.invoke(prompt)          # a failure raises here, so it is never saved
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(to_text(reply), encoding="utf-8")
        return reply

    return RunnableLambda(call)


def get_llm(model=PRIMARY_MODEL, temperature=0):
    # reads GOOGLE_API_KEY from the environment
    return ChatGoogleGenerativeAI(model=model, temperature=temperature)


def get_llm_with_tools(tools):
    """Primary model with tools bound; if it errors, the fallback model is tried."""
    primary = get_llm(PRIMARY_MODEL).bind_tools(tools)
    fallback = get_llm(FALLBACK_MODEL).bind_tools(tools)
    return _cached_in_replay(
        primary.with_fallbacks([fallback]), [t.tool_call_schema.model_json_schema() for t in tools],
        lambda reply: json.dumps(reply.tool_calls),
        lambda text: AIMessage(content="", tool_calls=json.loads(text)))


def _require_reply(reply):
    """A model that returns nothing counts as a failure, so the fallback is tried."""
    if reply is None:
        raise ValueError("the model returned no structured output")
    return reply


def get_structured_llm(schema):
    """Model that returns an instance of a Pydantic `schema`, with the same fallback."""
    primary = get_llm(PRIMARY_MODEL).with_structured_output(schema) | RunnableLambda(_require_reply)
    fallback = get_llm(FALLBACK_MODEL).with_structured_output(schema) | RunnableLambda(_require_reply)
    return _cached_in_replay(
        primary.with_fallbacks([fallback]), schema.model_json_schema(),
        lambda reply: reply.model_dump_json(), schema.model_validate_json)

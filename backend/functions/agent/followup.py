import json
import logging
import re

from langchain_core.messages import AIMessage
from langgraph.graph.state import StateGraph, START
from integrations.llm_manager import LLMManager, is_content_filter_error
from search.llm_projection import without_citations
from .prompts.followup import (
    DEFAULT_FOLLOWUP_KV,
    FOLLOWUP_SYSTEM_TEMPLATE,
    FOLLOWUP_PROMPT_TEMPLATE,
)
from .context_manager import RouterAgentState

MAX_FOLLOWUP_KV = 3
DEFAULT_FOLLOWUP_MAX_COMPLETION_TOKENS = 400
MODEL_TEMPERATURE = 0.7
MODEL_NAME = "gpt-6-luna"
BRACKETED_PLACEHOLDER_PATTERN = re.compile(r"\[([^\[\]]+)\]")

# Writing systems the model must not drift into unless the user typed them.
# Latin is left out: English and Malay share it, so the model judges those.
NON_LATIN_SCRIPTS = {
    "Tamil": re.compile(r"[\u0B80-\u0BFF]"),
    "Chinese": re.compile(r"[\u3400-\u9FFF\uF900-\uFAFF]"),
}

# Han is written without spaces, so each character counts as one word.
_SCRIPT_WORDS = {
    "Tamil": re.compile(r"[\u0B80-\u0BFF]+"),
    "Chinese": NON_LATIN_SCRIPTS["Chinese"],
}
_LATIN_WORD = re.compile(r"[A-Za-z]+")

# A suggestion only fills the message box, so these promise something it can't do.
# "^" is the start of the full request: a label such as "Visit requirements" is a fair question.
# _ASKS_* let through requests that only ask about it, such as "Check whether I can book an appointment".
# shortcut: a word list, which misses new wordings; add one when it is seen.
_ASKS_FIRST = r"(?:(?!%s).)*"
_ASKS_EN = _ASKS_FIRST % r"\b(?:check|find out|how|if|whether)\b"
_ASKS_MS = _ASKS_FIRST % r"\b(?:semak|cara|sama ada|boleh)\b"
_ASKS_ZH = _ASKS_FIRST % r"是否|[可能]否|可以|如何|怎[么麼样樣]|了解|比[较較]|查[看找询詢]|[确確][认認]"
PROMISES_WEBSITE_OR_FORM = re.compile(
    "|".join(
        [
            r"https?://|www\.",
            # English
            r"^(?:open|visit|submit|download|(?:book|make|schedule) an?)\b|\bclick\b",
            r"\b(?:(?:web ?)?sites?|(?:web ?|home ?)?pages?|portals?|e-?services?|forms?(?! of\b)|links?|urls?|web address(?:es)?)\b",
            "^" + _ASKS_EN + r"\b(?:book|make|schedule|arrange) an? (?:\w+ )?appointment",
            r"\bapply (?:here|now)\b|\b(?:appl(?:y|ication)|register|sign up|go)\b.*\bonline\b|\bonline appl",
            # Malay
            r"^(?:buka|lawati|tempah|hantar|muat turun|buat temu janji)\b|\bklik\b",
            "^" + _ASKS_MS + r"\b(?:mem)?buat temu ?janji",
            r"\b(?:laman|halaman|tapak web|alamat web|borang|pautan)\b|mohon.*\b(?:di sini|sekarang|dalam talian|online)\b",
            # Chinese, simplified and traditional
            r"^(?:访问|訪問|提交|下载|下載)|打开|打開|点击|點擊",
            r"[网網][站页頁址]|官[网網]|站点|站點|页面|頁面|门户|門戶|链接|鏈接|连结|連結|申[请請]表|填表",
            "^" + _ASKS_ZH + "(?:预约|預約)",
            r"(?:^|\n)" + _ASKS_ZH + r"(?:[网網线線]上|上[网網]|在[线線]|立即|在此).{0,2}申[请請]",
            # Tamil
            r"(?:இணைய|வலை)(?:த்|ப்)? ?(?:தள|பக்க|முகவரி)|வெப்சைட்|தளத்தை|பக்கத்தை|படிவ|விண்ணப்ப\S* இணைப்ப|முன்பதிவு",
            r"(?:இணைய|ஆன்லைன|இங்கே).*விண்ணப்ப",
        ]
    ),
    re.IGNORECASE,
)


def written_language(text: str) -> str | None:
    """Tamil or Chinese when that script carries the message, None otherwise.

    An English sentence quoting a Chinese or Tamil scheme name stays English:
    the Latin words around the name outnumber it.
    """
    latin_words = len(_LATIN_WORD.findall(text))
    for name, pattern in _SCRIPT_WORDS.items():
        if len(pattern.findall(text)) > latin_words:
            return name
    return None


def latest_user_message(state: RouterAgentState) -> str:
    """The user's most recent message, which sets the suggestions' language."""
    for msg in reversed(state["messages"]):
        if msg.type == "human":
            return str(msg.content)
    return ""


def parse_schemes_json(schemes_json: object) -> str:
    """Defensively parse various shapes of `current_results_json` and
    return a readable string for the followup prompt.

    Accepts:
    - dict with a top-level `data` list of scheme objects
    - JSON string encoding the above
    - a pre-formatted string (returned as-is)
    """
    if not schemes_json:
        return ""

    # If already a dict-like object, try to extract `data`.
    try:
        if isinstance(schemes_json, dict):
            parsed = schemes_json
        else:
            parsed = json.loads(schemes_json)  # type: ignore[arg-type]
    except Exception:
        # Not JSON — treat as pre-formatted string
        try:
            return str(schemes_json)
        except Exception:
            logging.exception("Failed to interpret schemes_json; returning empty string")
            return ""

    try:
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if isinstance(data, list):
            return "\n".join(
                [
                    f"Scheme Name: {item.get('scheme', 'Unnamed Scheme')} - Scheme Description: {item.get('description', 'No description')}"
                    for item in without_citations([item for item in data if isinstance(item, dict)])
                ]
            )
    except Exception:
        logging.exception("Failed to parse schemes JSON for follow-up prompt. Using raw string format.")

    # Fallback: return a simple string representation
    try:
        return json.dumps(parsed) if isinstance(parsed, (dict, list)) else str(parsed)
    except Exception:
        return str(parsed)


def remove_square_bracket_placeholders(text: str) -> str:
    return BRACKETED_PLACEHOLDER_PATTERN.sub(r"\1", text)


def sanitize_followup_content(content: object) -> object:
    try:
        followups = json.loads(content) if isinstance(content, str) else content
    except Exception:
        return remove_square_bracket_placeholders(str(content))

    if not isinstance(followups, dict):
        return content

    sanitized = {
        remove_square_bracket_placeholders(str(key)): remove_square_bracket_placeholders(str(value))
        for key, value in followups.items()
        if not PROMISES_WEBSITE_OR_FORM.search(f"{value}\n{key}")
    }
    return json.dumps(sanitized)


def replace_message_content(message, content: object):
    if hasattr(message, "model_copy"):
        return message.model_copy(update={"content": content})
    if hasattr(message, "copy"):
        return message.copy(update={"content": content})
    message.content = content
    return message


class FollowupSubgraph:
    def __init__(self):
        self.subgraph_builder = StateGraph(RouterAgentState)
        llm_loader = LLMManager(MODEL_NAME)
        llm_loader.modify_llm(
            **{
                "temperature": MODEL_TEMPERATURE,
                "max_tokens": DEFAULT_FOLLOWUP_MAX_COMPLETION_TOKENS,
            }
        )
        self.llm = llm_loader.get_llm()

        self.subgraph_builder.add_node("followup_bot", self.followup_bot)
        self.subgraph_builder.add_edge(START, "followup_bot")
        self.subgraph = self.subgraph_builder.compile()

    def invoke(self, state: RouterAgentState):
        return self.subgraph.invoke(state)

    def followup_bot(self, state: RouterAgentState):
        # The model writes in the language of the user's latest message, passed
        # on its own so scheme names elsewhere (often Chinese, Malay or Tamil,
        # or English inside a Chinese chat) do not decide it.
        system_message = FOLLOWUP_SYSTEM_TEMPLATE.format(max_pairs=MAX_FOLLOWUP_KV)
        # Exclude tool messages: scheme data often contains Chinese/Malay names
        # and descriptions, which would otherwise skew the suggestion language.
        transcript = "\n".join(
            [f"{msg.type}: {msg.content}" for msg in state["messages"] if msg.type in ["human", "ai"]]
        )
        parsed_schemes = parse_schemes_json(state.get("current_results_json", ""))
        prompt = FOLLOWUP_PROMPT_TEMPLATE.format(
            schemes_json=parsed_schemes,
            transcript=transcript,
            latest_user_message=latest_user_message(state),
        )
        try:
            response = self.llm.invoke(
                [
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt},
                ]
            )
        except Exception as err:
            # The transcript that tripped Azure's content filter for the reply
            # trips it again here. Skip suggestions rather than fail the turn,
            # which would roll back the refusal or crisis reply in the UI.
            if not is_content_filter_error(err):
                raise
            logging.info("Content filter blocked follow-up generation; returning no suggestions")
            return {"messages": [AIMessage(content="{}")]}
        content = sanitize_followup_content(response.content)
        user_text = " ".join(str(msg.content) for msg in state["messages"] if msg.type == "human")
        if any(p.search(str(response.content)) and not p.search(user_text) for p in NON_LATIN_SCRIPTS.values()):
            logging.info("Follow-up suggestions used a script the user never typed; using defaults")
            content = json.dumps(DEFAULT_FOLLOWUP_KV)
        response = replace_message_content(response, content)
        return {
            "messages": [response]
        }

    def get_subgraph(self):
        return self.subgraph

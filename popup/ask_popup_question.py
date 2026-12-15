"""Does a reply end by asking the user something?"""

import re

QUESTION_END = re.compile(
    r"(?:[?？]|까요|할래요|인가요|있나요|나요|주세요|주실래요|주시겠어요|부탁드립니다)"
    r"[.!~\s*_\x60)\]»”]*$"
)
PROMPT_START = re.compile(
    r"^(?:please\s+(?:choose|pick|confirm|specify|tell me|let me know|reply|select|provide)"
    r"|(?:can|could|would|will) you\s+(?:choose|pick|confirm|specify|tell me|let me know|reply|select|provide)"
    r"|(?:should|shall) I\s+(?:use|keep|start|continue|apply|leave|remove|change|proceed)"
    r"|let me know\s+(?:if|whether|which|what|how))\b", re.IGNORECASE
)
# A request that ends with a period but still needs the user.
ASKS_USER = re.compile(
    r"^(?:please\s+(?:approve|review|decide|advise|answer|check|verify|sign off)"
    r"|(?:i\s+am\s+|i'm\s+)?(?:waiting|awaiting)\s+(?:for\s+)?your\s+(?:approval|confirmation|decision|answer|input|go-ahead)"
    r"|(?:i\s+)?need\s+your\s+(?:approval|confirmation|decision|answer|input|go-ahead))\b"
    r"|(?:승인|확인|결정|선택|검토|답변)\s*(?:을|를)?\s*(?:해\s*)?(?:주시면|바랍니다|부탁해요|기다리겠습니다)",
    re.IGNORECASE)
# A later line saying the question no longer needs an answer.
RESOLVED = re.compile(
    r"\b(?:i(?:'ve| have)?\s+(?:already\s+|just\s+)?(?:went ahead|go ahead|fixed|resolved|handled|applied|chose|picked|decided|kept|answered|done|pushed|merged|committed|ran|finished|completed|took care)"
    r"|(?:already|now)\s+(?:fixed|resolved|handled|done|applied)"
    r"|(?:this|that|it)\s+(?:is|was|has been)\s+(?:already\s+)?(?:fixed|resolved|handled|done)"
    r"|no\s+(?:action|answer|reply|input)\s+(?:is\s+)?needed)\b"
    r"|(?:이미|그래서|대신|먼저|일단|그대로|답이\s*없어)[^?？]*(?:했습니다|했어요|됐습니다|되었습니다|두었습니다|뒀습니다)"
    r"|(?:해결|완료)(?:했습니다|했어요|됐습니다|되었습니다)"
    r"|(?:답|확인|결정)\S*\s*(?:안\s*하셔도|않으셔도|없이도?)\s*됩니다",
    re.IGNORECASE)
GREETING = re.compile(r"^(?:(?:hi|hello|hey)[!.!, ]+)?(?:what can i help you with(?: today)?|how can i help(?: you)?(?: today)?)\?$", re.IGNORECASE)
# The closing line that offers to continue in a new chat. It is a sign-off, not a question.
HANDOFF = re.compile(r"\s*\bHandoff updated\.\s*c\?[\s*_\x60]*$", re.IGNORECASE)
FENCE = re.compile(r"^(?:\x60{3,}|~{3,})")
MARKUP = re.compile(r"^(?:#{1,6}\s+|[*+-]\s+|\d+[.)]\s+)")


def tail_lines(text):
    candidates = []
    fence = ""
    for line in text.splitlines():
        line = line.strip()
        marker = FENCE.match(line)
        if marker:
            char = marker[0][0]
            if not fence:
                fence = char
            elif char == fence:
                fence = ""
            continue
        if not line or fence or line.startswith((">", "|", '"', "“", "\x60")):
            continue
        line = MARKUP.sub("", line).lstrip("*_ ")
        line = HANDOFF.sub("", line)
        line = re.sub(r"\bhttps?://\S+", "", line).strip()
        if line and not GREETING.fullmatch(line):
            candidates.append(line)
    return candidates[-3:]


def has_word(text, words):
    """One of the words, ignoring case, is in the text."""
    text = text.casefold()
    return any(word.casefold() in text for word in words)


def asks(line):
    return bool(QUESTION_END.search(line) or PROMPT_START.match(line) or ASKS_USER.search(line))


def is_question(text):
    tail = tail_lines(text)
    found = [i for i, line in enumerate(tail) if asks(line)]
    # A question followed by "I already did it" is a report, not a question.
    return bool(found) and not any(RESOLVED.search(line) for line in tail[found[-1] + 1:])


def asked_line(text):
    """The line that asks, to name the question in a list."""
    tail = tail_lines(text)
    return next((line for line in reversed(tail) if asks(line)), tail[-1] if tail else "")

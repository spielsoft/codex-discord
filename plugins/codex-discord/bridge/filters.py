"""Best-effort filtering before any message or review leaves the bridge."""

import re

_MARKER = (
    r"(?:authorization:|discord(?:app)?\.com/api/webhooks/|"
    r"(?:\b|_)(?:token|password|secret|api[-_]?key)['\"]?\s*[=:]|"
    r"\bsk-[\w-]{16,}|"
    # Scan each run only once. Commit to its first --, even for repeated dashes.
    r"(?<![\w-])(?:"
    r"(?>[\w-]*?--)(?:-|[\w-]+[-_])?(?:token|password|secret|api[-_]?key)\s+|"
    r"[\w-]{22,}\.[\w-]{5,}\.[\w-]{24,}))"
)
# Commands may pass even a literal placeholder as a credential. Only allow
# recognizable code and prose in messages, at the individual marker position.
_APPROVAL_SECRET = re.compile(_MARKER, re.IGNORECASE)
_EXAMPLE = (
    r"(?<=[(,])(?:token|password|secret|api_key):[ \t]*(?:str|bytes)[ \t]*\)"
    r"|(?-i:(?<=\bmax)_token)[ \t]*=[ \t]*[0-9]{1,7}(?=[.,;]?(?:\s|$))"
    r"|authorization:[ \t]+header[ \t]+(?:is|was|will|should)\b"
    r"|(?:token|password|secret|api[-_]?key):[ \t]+field[ \t]+(?:label|name)\b"
    r"|(?:(?<=\buse )|(?<=\bpass ))--api[-_]?key"
    r"[ \t]+(?-i:VALUE)(?=[.,;]?(?:\s|$))"
)
SECRET = re.compile(rf"(?!{_EXAMPLE}){_MARKER}", re.IGNORECASE)

_SENSITIVE = re.compile(
    r"(?i)(?:\bBearer\s+\S+|-----BEGIN [\w ]*PRIVATE KEY-----|"
    r"[a-z][a-z\d+.-]*://[^/\s]+@|"
    r"[?&](?:access_token|code|key|sig|signature|auth|token|state)=|"
    r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-)\S+)"
)
_PRIVATE_FIELD = re.compile(
    r"(?i)(?:token|password|secret|authorization|api[_-]?key|cookie|private[_-]?key|challenge)$"
)


def sensitive(data):
    """Scan original values before escaping or splitting, including nested headers."""
    if isinstance(data, dict):
        return any(
            (key != "isSecret" and _PRIVATE_FIELD.search(key))
            or sensitive(key)
            or sensitive(value)
            for key, value in data.items()
        )
    if isinstance(data, (list, tuple)):
        # Legacy argv splits a flag and its value across separate strings.
        if all(isinstance(value, str) for value in data):
            return sensitive(" ".join(data))
        return any(sensitive(value) for value in data)
    return isinstance(data, str) and bool(
        _APPROVAL_SECRET.search(data) or _SENSITIVE.search(data)
    )

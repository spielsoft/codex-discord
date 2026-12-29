"""Bridge-owned controls. Interaction values never become raw app-server decisions."""

from collections.abc import Callable
from dataclasses import dataclass

COMMAND = "item/commandExecution/requestApproval"
FILES = "item/fileChange/requestApproval"
PERMISSIONS = "item/permissions/requestApproval"
QUESTIONS = "item/tool/requestUserInput"
MCP = "mcpServer/elicitation/request"
LEGACY = ("execCommandApproval", "applyPatchApproval")
REQUESTS = (COMMAND, FILES, PERMISSIONS, QUESTIONS, MCP, *LEGACY)


def thread_id(packet):
    params = packet.get("params", {})
    return params.get("conversationId" if packet["method"] in LEGACY else "threadId")


@dataclass(frozen=True)
class Choice:
    label: str
    result: dict
    confirm: bool = False


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    options: tuple[str, ...] = ()
    free: bool = True
    required: bool = True


@dataclass(frozen=True)
class Form:
    fields: tuple[Field, ...]
    encode: Callable[[dict[str, str]], dict]


@dataclass(frozen=True)
class Review:
    choices: tuple[Choice, ...] = ()
    form: Form | None = None

    def __bool__(self):
        return bool(self.choices or self.form)

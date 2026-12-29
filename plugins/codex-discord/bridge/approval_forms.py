"""Translate questions and MCP elicitation forms into bounded, typed replies."""

import json
import math
import re
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .decisions import MCP, QUESTIONS, Choice, Field, Form
from .filters import sensitive

_PRIVATE = re.compile(
    r"password|passphrase|passcode|passkey|secret|token|credential|(?:api|private)[ _-]?key"
    r"|authorization|cookie|(?:auth|recovery|security)[ _-]?code"
    r"|one[ -]?time|verification[ _-]?code|\b(?:pin|otp|mfa|2fa)\b",
    re.IGNORECASE,
)
_HOST = r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}"


def safe_url(url):
    # Even paths and fragments can carry single-use codes. Only forward a bare
    # HTTPS origin. This is a disclosure check, not an endorsement of the site.
    return isinstance(url, str) and bool(
        re.fullmatch(rf"https://{_HOST}/?", url) and not sensitive(url)
    )


def _check(valid):
    if not valid:
        raise ValueError("Invalid or unsupported form")


def _name(value):
    _check(isinstance(value, str) and value.strip() and not _PRIVATE.search(value))
    return value


def _options(values):
    _check(isinstance(values, list) and values)
    options = tuple(_name(v) for v in values)
    _check(len(set(options)) == len(options))
    return options


def _form(fields, convert):
    by_key = {field.key: field for field in fields}
    _check(len(by_key) == len(fields))

    def encode(values):
        _check(isinstance(values, dict) and values.keys() <= by_key.keys())
        supplied = {}
        for key, field in by_key.items():
            value = values.get(key, "")
            _check(isinstance(value, str))
            if not value and not field.required:
                continue
            _check(value.strip() and (field.free or value in field.options))
            supplied[key] = value
        _check(not sensitive(supplied))
        try:
            result = convert(supplied)
            _check(not sensitive(result))
            return result
        except (ValueError, OverflowError, RecursionError, InvalidOperation):
            raise ValueError("Invalid form answer") from None

    return Form(tuple(fields), encode)


def _questions(questions):
    _check(isinstance(questions, list) and questions)
    fields = []
    for question in questions:
        _check(question.get("isSecret", False) is False)
        allow_other = question.get("isOther", False)
        _check(isinstance(allow_other, bool))
        key = _name(question["id"])
        label = _name(question["header"])
        _name(question["question"])
        options = question.get("options")
        labels = ()
        if options is not None:
            _check(isinstance(options, list))
            for option in options:
                _check(isinstance(option["description"], str))
            labels = _options([option["label"] for option in options])
        fields.append(Field(key, label, labels, allow_other or not labels))
    return _form(
        fields,
        lambda answers: {
            "answers": {key: {"answers": [value]} for key, value in answers.items()}
        },
    )


def _enum(spec, titled):
    if "enum" in spec:
        options = _options(spec["enum"])
        names = spec.get("enumNames")
        if names is not None:
            _check(len(_options(names)) == len(options))
        return options
    choices = spec[titled]
    _check(isinstance(choices, list))
    for choice in choices:
        _check(isinstance(choice, dict) and choice.keys() == {"title", "const"})
        _name(choice["title"])
    return _options([choice["const"] for choice in choices])


def _format(value, fmt):
    if fmt == "email":
        _check(re.fullmatch(rf"[\w+-]+(?:\.[\w+-]+)*@{_HOST}", value, re.ASCII))
    elif fmt == "uri":
        _check(re.fullmatch(rf"https://{_HOST}(?:/[\w./~-]*)?", value, re.ASCII))
    elif fmt == "date":
        _check(date.fromisoformat(value).isoformat() == value)
    elif fmt == "date-time":
        _check(
            re.fullmatch(
                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
                value,
            )
        )
        datetime.fromisoformat(value)


def _field(key, spec, required):
    """Compile only the flat subset described by McpElicitationSchema."""
    kind = spec["type"]
    allowed = {"title", "description", "type", "default"}
    label = key if spec.get("title") is None else _name(spec["title"])
    if spec.get("description") is not None:
        _name(spec["description"])
    options = ()
    bounds = None
    if kind == "string" and ("enum" in spec or "oneOf" in spec):
        allowed |= {"enum", "enumNames"} if "enum" in spec else {"oneOf"}
        options = _enum(spec, "oneOf")
    elif kind == "string":
        allowed.add("format")
        _check(spec.get("format") in (None, "date", "date-time", "email", "uri"))
        bounds = ("minLength", "maxLength")
    elif kind == "boolean":
        options = ("true", "false")
    elif kind in ("integer", "number"):
        bounds = ("minimum", "maximum")
    elif kind == "array":
        allowed.add("items")
        items = spec["items"]
        _check(
            items.keys() == {"anyOf"}
            or (items.keys() == {"type", "enum"} and items["type"] == "string")
        )
        _enum(items, "anyOf")
        label = f"{label} (JSON array)"
        bounds = ("minItems", "maxItems")
    else:
        raise ValueError("Unsupported field")
    if bounds:
        allowed.update(bounds)
        lo, hi = (spec.get(name) for name in bounds)
        for limit in (lo, hi):
            if limit is not None:
                if kind in ("integer", "number"):
                    _check(type(limit) in (int, float) and math.isfinite(limit))
                else:
                    _check(type(limit) is int and limit >= 0)
        _check(lo is None or hi is None or lo <= hi)
    _check(spec.keys() <= allowed)
    default = spec.get("default")
    if default is not None:
        if kind == "string":
            _check(isinstance(default, str) and (not options or default in options))
        _typed(spec, default if kind == "string" else json.dumps(default))
    return Field(key, label, options, not options, required)


def _bounded(value, lo, hi):
    _check((lo is None or lo <= value) and (hi is None or value <= hi))


def _typed(spec, text):
    kind = spec["type"]
    if kind == "string":
        _bounded(len(text), spec.get("minLength"), spec.get("maxLength"))
        _format(text, spec.get("format"))
        return text
    value = json.loads(text)
    if kind == "boolean":
        _check(isinstance(value, bool))
    elif kind == "array":
        options = _enum(spec["items"], "anyOf")
        _check(isinstance(value, list) and all(v in options for v in value))
        _check(len(set(value)) == len(value))
        _bounded(len(value), spec.get("minItems"), spec.get("maxItems"))
    else:
        _check(type(value) in (int, float) and math.isfinite(value))
        _check(kind == "number" or type(value) is int)
        # Don't confirm a rounded value or a nonzero input that underflowed.
        _check(Decimal(text) == Decimal(str(value)))
        _bounded(value, spec.get("minimum"), spec.get("maximum"))
    return value


def _mcp(schema):
    _check(schema.keys() <= {"$schema", "type", "properties", "required"})
    _check(schema.get("$schema") is None or isinstance(schema["$schema"], str))
    # The encoder may run much later. Freeze the constraints that were shown.
    props = deepcopy(schema["properties"])
    _check(schema["type"] == "object" and isinstance(props, dict))
    required = schema.get("required")
    if required is None:
        required = []
    _check(isinstance(required, list) and len(set(required)) == len(required))
    _check(set(required) <= props.keys())
    fields = [_field(_name(k), v, k in required) for k, v in props.items()]

    def convert(values):
        return {
            "action": "accept",
            "content": {key: _typed(props[key], val) for key, val in values.items()},
        }

    if not fields:
        return [Choice("Accept", convert({}), True)], None
    return [], _form(fields, convert)


def forms(method: str, params: dict) -> tuple[list[Choice], Form | None]:
    """Keep secret prompts, unknown methods and unsupported schemas local."""
    try:
        if method == QUESTIONS:
            _check(not sensitive(params))
            return [], _questions(params["questions"])
        if method == MCP:
            choices = [
                Choice("Decline", {"action": "decline"}),
                Choice("Cancel", {"action": "cancel"}),
            ]
            mode = params["mode"]
            if mode == "openai/userVerification":
                # A Discord user ID can never substitute for a device proof.
                return choices, None
            if mode == "url":
                if (
                    safe_url(params.get("url"))
                    and not sensitive(params)
                    and isinstance(params.get("elicitationId"), str)
                    and params["elicitationId"]
                    and _name(params["message"])
                ):
                    choices.insert(
                        0, Choice("Opened externally", {"action": "accept"}, True)
                    )
                return choices, None
            if mode in ("form", "openai/form", "openaiForm"):
                _check(not sensitive(params))
                _name(params["message"])
                positive, form = _mcp(params["requestedSchema"])
                return positive + choices, form
    except (
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        RecursionError,
    ):
        pass
    return [], None

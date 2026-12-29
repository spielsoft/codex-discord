import unittest

from bridge.approval_forms import forms, safe_url
from bridge.session import prompt

ASK = "item/tool/requestUserInput"
MCP = "mcpServer/elicitation/request"
QUESTION = {
    "id": "a",
    "question": "Which approach?",
    "header": "Approach",
    "options": [{"label": "Trace", "description": "Trace one run"}],
}


def elicit(props, required=None, mode="form"):
    return forms(
        MCP,
        {
            "mode": mode,
            "message": "Please choose",
            "requestedSchema": {
                "type": "object",
                "properties": props,
                "required": required,
            },
        },
    )


class Questions(unittest.TestCase):
    def test_answers_by_id_with_optional_other_and_free_text(self):
        choices, form = forms(
            ASK,
            {
                "questions": [
                    QUESTION,
                    dict(QUESTION, id="b", isOther=True),
                    dict(QUESTION, id="c", options=None),
                ]
            },
        )
        self.assertEqual(choices, [])
        self.assertEqual(form.fields[0].options, ("Trace",))
        self.assertEqual([f.free for f in form.fields], [False, True, True])
        values = {"a": "Trace", "b": "Alternative", "c": "β\ntext"}
        self.assertEqual(
            form.encode(values),
            {"answers": {k: {"answers": [v]} for k, v in values.items()}},
        )
        for update in (
            {"a": "unlisted"},
            {"x": "extra"},
            {"c": ""},
            {"b": False},
            {"b": "Bearer dummy"},
            {"c": "password=dummy"},
        ):
            with self.assertRaises(ValueError):
                form.encode(values | update)
        with self.assertRaises(ValueError):
            form.encode({"a": "Trace"})

    def test_malformed_duplicate_and_sensitive_questions_stay_local(self):
        for questions in (
            [],
            [QUESTION, QUESTION],
            [dict(QUESTION, isSecret=True)],
            [dict(QUESTION, isSecret=0)],
            [dict(QUESTION, question="Enter API key")],
            [dict(QUESTION, options=QUESTION["options"] * 2)],
            [dict(QUESTION, options=[{}])],
        ):
            self.assertEqual(forms(ASK, {"questions": questions}), ([], None))


class Elicitation(unittest.TestCase):
    def test_prompt_withholds_sensitive_data_even_in_extended_mode(self):
        for params in (
            {"mode": "url", "url": "https://example.org/private-path"},
            {"mode": "openai/userVerification", "challenge": "private-proof"},
        ):
            message, review = prompt(
                MCP, dict(params, _meta={"note": "private-note"}), True, extended=True
            )
            self.assertNotIn("private-", message)
            self.assertEqual(
                [c.result["action"] for c in review.choices], ["decline", "cancel"]
            )
        params = {"questions": [dict(QUESTION, isSecret=True, header="private-label")]}
        message, review = prompt(ASK, params, True, extended=True)
        self.assertNotIn("private-label", message)
        self.assertFalse(review)

    def test_form_review_requires_explicit_opt_in(self):
        params = {"questions": [dict(QUESTION, isSecret=False)]}
        self.assertFalse(prompt(ASK, params, True)[1])
        self.assertFalse(prompt(ASK, params, False, extended=True)[1])
        self.assertIsNotNone(prompt(ASK, params, True, extended=True)[1].form)

    def test_typed_responses_and_optional_omission(self):
        props = {
            "n": {"type": "integer", "minimum": -1, "maximum": 2},
            "p": {"type": "number", "minimum": 0, "maximum": 1},
            "ok": {"type": "boolean"},
            "name": {"type": "string", "minLength": 1, "maxLength": 2},
            "opt": {"type": "string", "default": "opt-in"},
        }
        for mode in ("form", "openai/form", "openaiForm"):
            choices, form = elicit(props, ["n", "p", "ok", "name"], mode)
            self.assertEqual(
                [c.result for c in choices],
                [{"action": "decline"}, {"action": "cancel"}],
            )
            self.assertFalse(form.fields[-1].required)
            values = {"n": "-1", "p": "0.5", "ok": "false", "name": "π"}
            result = form.encode(values)
            self.assertEqual(
                result,
                {
                    "action": "accept",
                    "content": {
                        "n": -1,
                        "p": 0.5,
                        "ok": False,
                        "name": "π",
                    },
                },
            )
            self.assertIs(result["content"]["ok"], False)
            for update in (
                {"n": "true"},
                {"n": "0.5"},
                {"n": "3"},
                {"n": "-2"},
                {"p": "NaN"},
                {"p": "1e9999"},
                {"p": "-1e-9999"},
                {"p": "1.000000000000000001"},
                {"p": "false"},
                {"p": "-1.0"},
                {"ok": "yes"},
                {"name": "abc"},
                {"name": ""},
                {"opt": "password=dummy"},
                {"other": "extra"},
            ):
                with self.subTest(update=update), self.assertRaises(ValueError):
                    form.encode(values | update)

    def test_delayed_reply_keeps_reviewed_schema(self):
        spec = {"type": "integer", "maximum": 3}
        _, form = elicit({"count": spec})
        spec["maximum"] = 30
        with self.assertRaises(ValueError):
            form.encode({"count": "10"})

    def test_enums_use_declared_values_and_check_arrays(self):
        titled = [{"title": "Red", "const": "r"}, {"title": "Blue", "const": "b"}]
        plain = {"type": "string", "enum": ["r", "b"]}
        for items in (plain, {"anyOf": titled}):
            _, form = elicit(
                {
                    "color": {"type": "string", "oneOf": titled},
                    "old": dict(plain, enumNames=["Red", "Blue"]),
                    "all": {
                        "type": "array",
                        "items": items,
                        "minItems": 1,
                        "maxItems": 1,
                    },
                }
            )
            self.assertEqual(form.fields[0].options, ("r", "b"))
            self.assertEqual(
                form.encode({"color": "r", "old": "b", "all": '["r"]'}),
                {
                    "action": "accept",
                    "content": {"color": "r", "old": "b", "all": ["r"]},
                },
            )
            for invalid in ('"r"', '["Red"]', '["r","b"]', "[]", "[null]", "junk"):
                with self.assertRaises(ValueError):
                    form.encode({"all": invalid})
            with self.assertRaises(ValueError):
                form.encode({"color": "Red"})

    def test_known_formats_enforced(self):
        for fmt, good, bad in (
            ("date", "2024-02-29", "2025-02-29"),
            ("date-time", "2025-02-01T12:00:00Z", "2025-02-01T12:00:00"),
            ("email", "x+y@example.org", "x@"),
            ("uri", "https://example.org/docs", "https://u:p@example.org"),
        ):
            _, form = elicit({"x": {"type": "string", "format": fmt}})
            self.assertEqual(form.encode({"x": good})["content"], {"x": good})
            with self.assertRaises(ValueError):
                form.encode({"x": bad})

    def test_unrecognized_private_or_malformed_schema_is_local(self):
        for spec in (
            {"type": "object"},
            {"type": "string", "pattern": ".*"},
            {"type": "string", "format": "password"},
            {"type": "array"},
            {"type": "integer", "minimum": False},
            {"type": "integer", "minimum": 3, "maximum": 2},
            {"type": "boolean", "default": "false"},
            {"type": "string", "enum": []},
            {"type": "string", "title": "Passphrase"},
            {"type": "string", "description": "Please enter your API key"},
            {"type": "string", "enum": ["a"], "enumNames": ["A", "B"]},
        ):
            with self.subTest(spec=spec):
                self.assertEqual(elicit({"x": spec}), ([], None))
        self.assertEqual(elicit({"privateKey": {"type": "string"}}), ([], None))
        self.assertEqual(elicit({}, ["missing"]), ([], None))
        self.assertEqual(elicit({}, mode="unknown"), ([], None))

    def test_empty_form_acceptance_requires_confirmation(self):
        choices, form = elicit({})
        self.assertIsNone(form)
        self.assertTrue(choices[0].confirm)
        self.assertEqual(choices[0].result, {"action": "accept", "content": {}})

    def test_url_and_device_proof_never_invented(self):
        request = {"mode": "url", "elicitationId": "e", "message": "Open a site"}
        for url in (
            "https://example.org/path",
            "https://example.org/#code",
            "https://example.org/?state=abc",
            "https://u:p@example.org",
            "http://example.org",
            "https://localhost",
            "https://127.0.0.1",
        ):
            self.assertFalse(safe_url(url))
            choices, form = forms(MCP, dict(request, url=url))
            self.assertIsNone(form)
            self.assertEqual(
                [c.result["action"] for c in choices], ["decline", "cancel"]
            )
        choices, form = forms(MCP, dict(request, url="https://example.org/"))
        self.assertTrue(choices[0].confirm)
        self.assertEqual(choices[0].result, {"action": "accept"})
        choices, form = forms(
            MCP, {"mode": "openai/userVerification", "challenge": "dummy"}
        )
        self.assertIsNone(form)
        self.assertEqual(
            [c.result for c in choices], [{"action": "decline"}, {"action": "cancel"}]
        )

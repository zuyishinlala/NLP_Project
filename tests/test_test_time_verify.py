import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import openai

from scripts.gepa_optimize import BFCLSystemPromptAdapter
from scripts.test_time_verify import (
    TurnVerifier,
    evaluate_rollouts,
    execution_alerts,
    format_messages,
    parse_verdict,
    summarize_rows,
    summarize_tools,
)


def _fake_api_response(content=None, tool_calls=None, prompt_tokens=10, completion_tokens=5):
    msg = SimpleNamespace(role="assistant", content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(message=msg)
    usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
    return SimpleNamespace(choices=[choice], usage=usage)


def _fake_tool_call(name, arguments="{}"):
    return SimpleNamespace(id="call_1", function=SimpleNamespace(name=name, arguments=arguments))


class TestTimeVerifyTests(unittest.TestCase):
    def test_parse_verdict_variants_and_safe_defaults(self):
        self.assertEqual(parse_verdict('{"ok": true}'), {"ok": True, "feedback": ""})
        self.assertEqual(
            parse_verdict('```json\n{"ok": false, "feedback": "Call set_navigation next."}\n```'),
            {"ok": False, "feedback": "Call set_navigation next."},
        )
        # Empty feedback must not trigger an empty retry nudge.
        self.assertEqual(parse_verdict('{"ok": false, "feedback": "   "}'), {"ok": True, "feedback": ""})
        self.assertEqual(
            parse_verdict("RETRY: Missing login call."),
            {"ok": False, "feedback": "Missing login call."},
        )
        self.assertEqual(parse_verdict("not json at all"), {"ok": True, "feedback": ""})
        self.assertEqual(parse_verdict(""), {"ok": True, "feedback": ""})

    def test_summarize_tools_and_format_mixed_messages(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "set_navigation",
                    "description": "Set GPS destination.\nSupports addresses.",
                    "parameters": {
                        "properties": {"destination": {}, "avoid_tolls": {}},
                        "required": ["destination"],
                    },
                },
            }
        ]
        self.assertIn("- set_navigation(destination, avoid_tolls?): Set GPS destination. Supports addresses.", summarize_tools(tools))
        msgs = [
            {"role": "user", "content": "Find tire shop and navigate there."},
            SimpleNamespace(role="assistant", content=None, tool_calls=[_fake_tool_call("find_nearest_tire_shop", "{}")]),
            {"role": "tool", "content": '{"address": "123 Main St"}'},
        ]
        rendered = format_messages(msgs)
        self.assertIn("user: Find tire shop and navigate there.", rendered)
        self.assertIn("assistant tool_calls: find_nearest_tire_shop({})", rendered)
        self.assertIn('tool: {"address": "123 Main St"}', rendered)
        self.assertEqual(execution_alerts(msgs), "(none)")
        self.assertIn("ZERO tool calls", execution_alerts([{"role": "user", "content": "Convert 10L to gal"}]))
        self.assertIn(
            "contained an error",
            execution_alerts([
                {"role": "user", "content": "Start engine"},
                SimpleNamespace(role="assistant", content=None, tool_calls=[_fake_tool_call("startEngine")]),
                {"role": "tool", "content": '{"error": "Doors must be locked"}'},
            ]),
        )
        alerts_only = TurnVerifier("m", trigger="alerts_only")
        self.assertFalse(alerts_only.should_verify(msgs))
        self.assertTrue(alerts_only.should_verify([{"role": "user", "content": "Convert 10L"}]))

    def test_query_fc_retries_once_per_turn_and_resets_next_turn(self):
        verdicts = [
            {"ok": False, "feedback": "Call set_navigation.", "input_tokens": 50, "output_tokens": 12, "latency": 0.4},
            {"ok": True, "feedback": "", "input_tokens": 40, "output_tokens": 5, "latency": 0.2},
        ]
        seen_calls = []

        class StubVerifier(TurnVerifier):
            def verify_turn(self, client, turn_messages, draft_reply, tools, prior_messages=()):
                seen_calls.append((len(prior_messages), len(turn_messages), draft_reply))
                return verdicts.pop(0)

        adapter = BFCLSystemPromptAdapter("m", 1)
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
            handler = adapter.handler_class(
                model_name="m",
                temperature=0.001,
                registry_name="arc-m-FC",
                is_fc_model=True,
                system_prompt="Be concise.",
                verifier=StubVerifier("m", max_retries=1),
            )
        inference_data = handler._pre_query_processing_FC({}, {"involved_classes": ["VehicleControl"]})
        inference_data["tools"] = []
        inference_data = handler.add_first_turn_message_FC(
            inference_data, [{"role": "user", "content": "Find tire shop and navigate there."}]
        )

        # Turn 0 step 0: model returns plain text -> verifier rejects -> retry emits tool_call.
        responses = [
            (_fake_api_response(content="Found it at 123 Main St."), 0.5),
            (_fake_api_response(tool_calls=[_fake_tool_call("set_navigation", '{"dest": "123 Main St"}')]), 0.6),
            # Turn 0 step 1 after tool execution: plain text -> already hit max_retries=1, no 2nd check!
            (_fake_api_response(content="Navigation is set."), 0.3),
            # Turn 1 step 0: plain text -> retry counter reset, verifier runs again and says ok=True.
            (_fake_api_response(content="Done."), 0.2),
        ]
        with patch(
            "bfcl_eval.model_handler.api_inference.openai_completion.OpenAICompletionsHandler._query_FC",
            side_effect=responses,
        ):
            r0, lat0 = handler._query_FC(inference_data)
            self.assertTrue(r0.choices[0].message.tool_calls)
            self.assertAlmostEqual(lat0, 1.1)
            # Confirm valid role alternation after nudge injection (system, user, assistant draft, user nudge).
            roles = [m["role"] for m in inference_data["message"]]
            self.assertEqual(roles, ["system", "user", "assistant", "user"])

            # Simulate BFCL appending assistant retry + tool result, then stopping with plain text.
            inference_data["message"].append(r0.choices[0].message)
            inference_data["message"].append({"role": "tool", "content": "ok"})
            r0_final, _ = handler._query_FC(inference_data)
            self.assertEqual(r0_final.choices[0].message.content, "Navigation is set.")
            self.assertEqual(len(seen_calls), 1)  # max_retries=1 prevented a second check on Turn 0

            # Turn 1 resets retry counter and sees prior turns without the system prompt.
            inference_data["message"].append(r0_final.choices[0].message)
            inference_data = handler._add_next_turn_user_message_FC(
                inference_data, [{"role": "user", "content": "Thanks!"}]
            )
            r1, _ = handler._query_FC(inference_data)
            self.assertEqual(r1.choices[0].message.content, "Done.")
            self.assertEqual(len(seen_calls), 2)
            self.assertGreater(seen_calls[1][0], 0)  # prior_messages included Turn 0 (without system prompt)
            self.assertEqual(seen_calls[1][1], 1)    # turn_messages has Turn 1 user message

        self.assertEqual(handler._verifier_stats["checks"], 2)
        self.assertEqual(handler._verifier_stats["retries"], 1)
        self.assertEqual(handler._verifier_stats["input_tokens"], 90)

    def test_single_turn_and_tool_call_steps_skip_verifier(self):
        called = []

        class SpyVerifier(TurnVerifier):
            def verify_turn(self, *args, **kwargs):
                called.append(True)
                return {"ok": True, "feedback": ""}

        adapter = BFCLSystemPromptAdapter("m", 1)
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
            handler = adapter.handler_class(
                model_name="m", temperature=0.001, registry_name="arc-m-FC", is_fc_model=True,
                system_prompt="", verifier=SpyVerifier("m"),
            )
        # Single-turn irrelevance (no involved_classes): verifier must not fire.
        data = handler._pre_query_processing_FC({}, {"id": "irrelevance_0"})
        data["tools"] = []
        data = handler.add_first_turn_message_FC(data, [{"role": "user", "content": "Hi"}])
        with patch(
            "bfcl_eval.model_handler.api_inference.openai_completion.OpenAICompletionsHandler._query_FC",
            return_value=(_fake_api_response(content="Plain reply"), 0.1),
        ):
            handler._query_FC(data)
        self.assertEqual(called, [])

        # Multi-turn step that emits a tool call: verifier must not fire mid-turn.
        data = handler._pre_query_processing_FC({}, {"involved_classes": ["GorillaFileSystem"]})
        data["tools"] = []
        data = handler.add_first_turn_message_FC(data, [{"role": "user", "content": "List files"}])
        with patch(
            "bfcl_eval.model_handler.api_inference.openai_completion.OpenAICompletionsHandler._query_FC",
            return_value=(_fake_api_response(tool_calls=[_fake_tool_call("ls")]), 0.1),
        ):
            handler._query_FC(data)
        self.assertEqual(called, [])

    def test_verifier_api_error_propagates(self):
        class FailingClient:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        raise openai.APIConnectionError(
                            request=httpx.Request("POST", "https://example.com")
                        )

        verifier = TurnVerifier("m")
        with self.assertRaises(openai.APIConnectionError):
            verifier.verify_turn(FailingClient(), [{"role": "user", "content": "go"}], "done", [])

    def test_evaluate_rollouts_resume_and_paired_summary(self):
        examples = [
            {"category": "multi_turn_base", "entry": {"id": f"multi_turn_base_{i}"}, "ground_truth": []}
            for i in range(4)
        ]
        calls = []

        def fake_run_one(example, system_prompt, **kwargs):
            eid = example["entry"]["id"]
            calls.append((eid, "verifier" in kwargs))
            # Verifier rescues examples 0 and 1 compared to base.
            score = 1.0 if ("verifier" in kwargs or eid in ("multi_turn_base_2", "multi_turn_base_3")) else 0.0
            out = {"id": eid, "category": "multi_turn_base", "score": score, "record": {}}
            if "verifier" in kwargs:
                out["verifier"] = {"checks": 3, "retries": 1, "input_tokens": 100, "output_tokens": 20, "latency": 0.5}
            return out

        adapter = BFCLSystemPromptAdapter("m", 1)
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=fake_run_one):
            base_path = Path(tmp) / "base.jsonl"
            ver_path = Path(tmp) / "ver.jsonl"
            base_rows = evaluate_rollouts(adapter, examples, "", None, None, 1, base_path, 1)
            ver_rows = evaluate_rollouts(adapter, examples, "", None, TurnVerifier("m"), 1, ver_path, 1)
            self.assertEqual(len(calls), 8)

            # Truncated last line is ignored and only that rollout is rerun.
            lines = ver_path.read_text().splitlines()
            ver_path.write_text("\n".join(lines[:-1]) + "\n" + lines[-1][:8])
            ver_rows = evaluate_rollouts(adapter, examples, "", None, TurnVerifier("m"), 1, ver_path, 1)
            self.assertEqual(len(calls), 9)

            summary = summarize_rows(ver_rows, ("multi_turn_base",), 1, {"base": base_rows})
            mt = summary["multi_turn_base"]
            self.assertEqual(mt["mean"], 1.0)
            self.assertAlmostEqual(mt["retry_rate"], 1 / 3)
            self.assertEqual(mt["vs_base"], {"wins": 2, "losses": 0, "p_value": 0.5})
            self.assertEqual(mt["rescued_vs_base"], ["multi_turn_base_0", "multi_turn_base_1"])
            self.assertEqual(mt["regressed_vs_base"], [])


if __name__ == "__main__":
    unittest.main()

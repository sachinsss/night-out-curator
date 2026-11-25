import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))
from llm import get_llm


class LLMFactoryTests(unittest.TestCase):
    def test_bedrock_model_region_and_timeouts(self):
        constructor = MagicMock()
        integration = types.ModuleType("langchain_aws")
        integration.ChatBedrockConverse = constructor
        config_module = types.ModuleType("botocore.config")
        config_module.Config = MagicMock()
        with patch.dict(sys.modules, {"langchain_aws": integration, "botocore.config": config_module}), \
                patch.dict("os.environ", {"LLM_PROVIDER": "bedrock_converse", "LLM_MODEL": "",
                                          "AWS_REGION": "us-west-2"}, clear=True):
            self.assertIs(get_llm(), constructor.return_value)
        arguments = constructor.call_args.kwargs
        self.assertEqual(arguments["model_id"], "us.anthropic.claude-haiku-4-5-20251001-v1:0")
        self.assertEqual(arguments["region_name"], "us-west-2")
        self.assertEqual(arguments["max_tokens"], 2048)
        config_module.Config.assert_called_once_with(connect_timeout=10, read_timeout=30,
                                                      retries={"total_max_attempts": 2, "mode": "standard"})

    def test_existing_provider_unchanged(self):
        with patch.dict("os.environ", {"LLM_PROVIDER": "openai", "LLM_MODEL": "gpt-4o-mini"}, clear=True), \
                patch("llm.init_chat_model") as constructor:
            get_llm()
        constructor.assert_called_once_with("gpt-4o-mini", model_provider="openai", temperature=0.0)

class ThinkingLevelTests(unittest.TestCase):
    def build(self, **env):
        with patch.dict("os.environ", {"LLM_PROVIDER": "google_genai", **env}, clear=True), \
                patch("llm.init_chat_model") as constructor:
            get_llm()
        return constructor

    def test_gemini_3_defaults_to_low_thinking(self):
        constructor = self.build(LLM_MODEL="gemini-3.5-flash")
        constructor.assert_called_once_with("gemini-3.5-flash", model_provider="google_genai", temperature=0.0,
                                            thinking_level="low", max_retries=2)

    def test_older_gemini_models_get_no_thinking_setting(self):
        constructor = self.build(LLM_MODEL="gemini-2.0-flash")
        constructor.assert_called_once_with("gemini-2.0-flash", model_provider="google_genai", temperature=0.0, max_retries=2)

    def test_explicit_level_and_opt_out(self):
        self.assertEqual(self.build(LLM_MODEL="gemini-3.5-flash", LLM_THINKING_LEVEL="MINIMAL").call_args.kwargs["thinking_level"], "minimal")
        self.assertEqual(self.build(LLM_MODEL="gemini-2.5-flash", LLM_THINKING_LEVEL="medium").call_args.kwargs["thinking_level"], "medium")
        self.assertNotIn("thinking_level", self.build(LLM_MODEL="gemini-3.5-flash", LLM_THINKING_LEVEL="default").call_args.kwargs)

    def test_other_providers_never_get_it(self):
        with patch.dict("os.environ", {"LLM_PROVIDER": "openai", "LLM_MODEL": "gpt-4o-mini", "LLM_THINKING_LEVEL": "low"}, clear=True), \
                patch("llm.init_chat_model") as constructor:
            get_llm()
        constructor.assert_called_once_with("gpt-4o-mini", model_provider="openai", temperature=0.0)

    def test_real_gemini_client_accepts_the_setting(self):
        from langchain.chat_models import init_chat_model
        model = init_chat_model("gemini-3.5-flash", model_provider="google_genai", thinking_level="low", google_api_key="test-key")
        self.assertEqual(model.reasoning_effort, "low")

    def test_client_retries_are_bounded_and_configurable(self):
        self.assertEqual(self.build(LLM_MODEL="gemini-3.5-flash").call_args.kwargs["max_retries"], 2)
        self.assertEqual(self.build(LLM_MODEL="gemini-3.5-flash", LLM_MAX_RETRIES="0").call_args.kwargs["max_retries"], 0)

    def test_real_client_receives_the_retry_bound(self):
        from langchain.chat_models import init_chat_model
        model = init_chat_model("gemini-3.5-flash", model_provider="google_genai", max_retries=2, google_api_key="test-key")
        self.assertEqual(model.max_retries, 2)

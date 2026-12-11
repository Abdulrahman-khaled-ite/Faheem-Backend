import unittest
from unittest.mock import patch

from server import guide


class GroundedGuideTests(unittest.TestCase):
    def test_selects_only_relevant_source_quotes(self):
        result = guide({
            "version": "1.0",
            "topic": "الشَّبكات",
            "sources": [
                {"id": "approved", "digest": "a" * 64, "excerpt": "تربط الشبكات الحواسيب ببعضها. لهذا الدرس تمارين."},
                {"id": "irrelevant", "digest": "b" * 64, "excerpt": "لا علاقة لهذا المحتوى بالمراجعة."},
            ],
        })
        self.assertEqual([{
            "source_id": "approved", "digest": "a" * 64, "quote": "تربط الشبكات الحواسيب ببعضها.",
        }], result["items"])

    def test_abstains_without_source_evidence(self):
        self.assertEqual([], guide({"version": "1.0", "topic": "الخوارزميات", "sources": []})["items"])

    def test_approved_model_can_plan_only_against_selected_citations(self):
        request = {"version": "2.0", "topic": "الشبكات", "approval": "fixture",
                   "model_version": "synthetic-v1", "sources": [
                       {"id": "test", "digest": "a" * 64, "excerpt": "تربط الشبكات الحواسيب ببعضها."}]}
        step = {"action": "apply", "evidence": 0}
        with patch.dict("os.environ", {"FAHEEM_GUIDE_MODEL_APPROVAL": "fixture", "FAHEEM_GUIDE_MODEL_VERSION": "synthetic-v1"}):
            with patch("server.provider_plan", return_value={"model_version": "synthetic-v1", "steps": [step]}) as provider:
                self.assertEqual([step], guide(request)["steps"])
                with self.assertRaises(ValueError):
                    guide({**request, "approval": "different"})
                provider.assert_called_once()
            with patch("server.provider_plan", return_value={"model_version": "synthetic-v1",
                      "steps": [{"action": "apply", "evidence": 100}]}):
                with self.assertRaises(ValueError):
                    guide(request)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import screen_outgoing_body as scanner  # noqa: E402


def categories(result: list[dict]) -> set[str]:
    return {item["category"] for item in result}


def matches(result: list[dict], category: str) -> list[str]:
    return [item["match"] for item in result if item["category"] == category]


class ScreenOutgoingBodyTests(unittest.TestCase):
    def test_clean_body_has_no_findings(self) -> None:
        body = "<p>Thanks for confirming the November dates. I will arrange the invitations once the list is final.</p>"
        self.assertEqual([], scanner.findings(body))

    def test_detects_handwritten_signature_block(self) -> None:
        body = (
            "<p>Please confirm by Friday.</p>"
            "<p>Thanks &amp; regards,<br>Marlon Luo<br>"
            "Learning Consultant<br>"
            "Mobile: +86 137 6185 0534 · E-Mail: luomn@cn.ibm.com · Slack: @Marlon Luo</p>"
        )
        result = scanner.findings(body)
        self.assertIn("signature-block", categories(result))
        self.assertEqual("high", [f for f in result if f["category"] == "signature-block"][0]["severity"])

    def test_single_contact_line_is_not_a_signature_block(self) -> None:
        body = "<p>Reach me on Slack: @Marlon Luo if anything is unclear.</p>"
        self.assertNotIn("signature-block", categories(scanner.findings(body)))

    def test_plain_english_class_word_is_not_a_class_id(self) -> None:
        result = scanner.findings("The EMEA UNBO class will run on Nov 26-27.")
        self.assertNotIn("class-id", categories(result))

    def test_detects_epd_number_with_label(self) -> None:
        result = scanner.findings("The class is tracked under EPD 1037482 in the plan.")
        self.assertEqual(["EPD 1037482"], matches(result, "epd-number"))
        self.assertEqual("high", result[0]["severity"])

    def test_epd_labelled_number_is_not_duplicated(self) -> None:
        result = scanner.findings("EPD 1037482 covers the GenAI class.")
        self.assertEqual(1, len(matches(result, "epd-number")))

    def test_detects_bare_seven_digit_number_as_low_severity(self) -> None:
        result = scanner.findings("Budget row 1037484 was approved yesterday.")
        self.assertEqual(["1037484"], matches(result, "epd-number"))
        self.assertEqual("low", result[0]["severity"])

    def test_detects_brainclaw_task_id(self) -> None:
        result = scanner.findings("Please see task T160 for the latest state.")
        self.assertEqual(["T160"], matches(result, "task-id"))

    # ---- vendor names (rulebook: 🔴 when a business requester is on thread) ----
    def test_detects_vendor_company_name(self) -> None:
        result = scanner.findings("培训机构（世达）反馈了讲师可以开会的时间。")
        self.assertIn("世达", matches(result, "vendor-name"))
        self.assertEqual("high", result[0]["severity"])

    def test_detects_vendor_contact_person_name(self) -> None:
        result = scanner.findings("<p>我同步给 Coco 去约讲师，约好后把会议发给你。</p>")
        self.assertEqual(["Coco"], matches(result, "vendor-name"))

    def test_detects_vendor_name_in_parens_pair(self) -> None:
        """The exact shape that leaked: '培训机构（世达 / Coco）反馈…'."""
        result = scanner.findings("<p>培训机构（世达 / Coco）反馈了讲师本周可以开会的时间：</p>")
        hits = matches(result, "vendor-name")
        self.assertIn("世达", hits)
        self.assertIn("Coco", hits)

    def test_generic_vendor_word_is_clean(self) -> None:
        """The approved rewrite uses the generic role '培训机构' — not a name."""
        result = scanner.findings(
            "<p>培训机构反馈了讲师本周可以开会的时间，我同步给培训机构去约讲师。</p>"
        )
        self.assertEqual([], matches(result, "vendor-name"))

    def test_vendor_terms_include_coco_and_shida(self) -> None:
        terms = {t.lower() for t in scanner.VENDOR_TERMS}
        self.assertIn("coco", terms)
        self.assertIn("世达", terms)

    def test_vendor_terms_are_derived_from_contacts_not_hardcoded(self) -> None:
        """contacts.md is the single source; the list must rebuild from that file."""
        terms = {t.lower() for t in scanner.VENDOR_TERMS}
        for required in ("coco", "世达", "世达教育", "shida", "red hat", "learnquest"):
            self.assertIn(required, terms, f"{required} missing from contacts-derived terms")

    def test_vendor_terms_rebuild_identically(self) -> None:
        """Re-running the extraction yields the same list (stable, file-driven)."""
        self.assertEqual(
            list(scanner.VENDOR_TERMS), list(scanner._vendor_terms_from_repo())
        )

    def test_vendor_rule_does_not_flag_ordinary_prose(self) -> None:
        for body in (
            "<p>请各位 Function Leader 更新本月内容，本周四下班前完成。</p>",
            "<p>The APAC team will review the Q4 plan before the ITIL session.</p>",
            "<p>EPD plan rows are ready for the November review meeting.</p>",
        ):
            self.assertEqual([], matches(scanner.findings(body), "vendor-name"), body)

    def test_detects_escaped_dollar_signs(self) -> None:
        result = scanner.findings("<p>Budget \\$2,900 approved for P1.</p>")
        self.assertEqual([r"\$"], matches(result, "escaped-dollar"))
        self.assertEqual("high", result[0]["severity"])

    def test_plain_dollar_signs_are_clean(self) -> None:
        result = scanner.findings("<p>Budget $2,900 approved for P1.</p>")
        self.assertNotIn("escaped-dollar", categories(result))

    def test_detects_po_number(self) -> None:
        result = scanner.findings("The vendor invoice references PO 4X12345.")
        self.assertEqual(["PO 4X12345"], matches(result, "po-number"))

    def test_postpone_words_do_not_trigger_po_number(self) -> None:
        # "po" + case-insensitive letters used to decompose "postponement"/"postponing"
        # into a fake PO reference; real PO numbers always contain digits.
        body = "We discussed postponement, but postponing would delay the ramp-up considerably."
        self.assertNotIn("po-number", categories(scanner.findings(body)))

    def test_detects_class_id(self) -> None:
        result = scanner.findings("Enrollment opens for Class ID CW101 once confirmed.")
        self.assertIn("Class CW101", matches(result, "class-id"))

    def test_detects_internal_link_hosts(self) -> None:
        body = "Details at https://w3.ibm.com/learning and https://ibm.ent.box.com/file/x."
        result = scanner.findings(body)
        self.assertIn("w3.ibm.com", matches(result, "internal-link"))
        self.assertIn("ibm.ent.box.com", matches(result, "internal-link"))

    def test_external_link_is_not_flagged(self) -> None:
        result = scanner.findings("Course outline: https://www.redhat.com/en/services/training/do188")
        self.assertNotIn("internal-link", categories(result))

    def test_detects_deliberation_wording_as_low(self) -> None:
        result = scanner.findings("As suggested by Huan Xu, we will run the class locally.")
        self.assertIn("deliberation-wording", categories(result))
        self.assertEqual("low", [f for f in result if f["category"] == "deliberation-wording"][0]["severity"])

    def test_subject_with_epd_is_high(self) -> None:
        result = scanner.findings("Body text.", subject="Q4 plan — EPD 1037482")
        self.assertIn("subject-identifier", categories(result))
        self.assertEqual("high", [f for f in result if f["category"] == "subject-identifier"][0]["severity"])

    def test_html_tags_and_comments_are_stripped(self) -> None:
        body = '<p>Approved.</p><!-- EPD 1037482 --><style>a{color:red}</style>'
        stripped = scanner.strip_html(body)
        self.assertNotIn("1037482", stripped)
        self.assertIn("Approved.", stripped)

    def test_html_entities_are_unescaped(self) -> None:
        stripped = scanner.strip_html("<p>Q3&nbsp;&amp;&nbsp;Q4</p>")
        self.assertIn("Q3\xa0&\xa0Q4", stripped)

    def test_cli_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            body_file = Path(temp_dir) / "T160-test.html"
            body_file.write_text("<p>EPD 1037482 approved.</p>", encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, str(SCRIPTS / "screen_outgoing_body.py"), str(body_file), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
        self.assertEqual(0, completed.returncode)
        payload = json.loads(completed.stdout)
        self.assertIn("findings", payload)
        self.assertEqual("epd-number", payload["findings"][0]["category"])

    def test_detects_unqualified_audience_scope_ambiguity(self) -> None:
        body = "我刚才先用个人邮箱把 eCard 直接发给全员了，全员通告的流程还在调整。"
        result = scanner.findings(body)
        self.assertIn("audience-scope-ambiguity", categories(result))
        ambig_findings = [f for f in result if f["category"] == "audience-scope-ambiguity"]
        self.assertTrue(any(f["severity"] == "high" for f in ambig_findings))

    def test_qualified_audience_scope_is_not_flagged(self) -> None:
        body = "邀请已经发送至 Distribution 部门全员，项目组全员请知悉。"
        result = scanner.findings(body)
        self.assertNotIn("audience-scope-ambiguity", categories(result))

    def test_detects_severity_distortion_ambiguity(self) -> None:
        body = "最近组织架构变动，L&K 流程一直在变动，公用邮箱机制还没理顺。"
        result = scanner.findings(body)
        self.assertIn("severity-distortion-ambiguity", categories(result))
        self.assertTrue(any(f["severity"] == "high" for f in result if f["category"] == "severity-distortion-ambiguity"))

    def test_neutral_process_description_is_not_flagged(self) -> None:
        body = "为确保大家今天收到开课链接，本次由我直接发出，后续场次统一走公用邮箱发布。"
        result = scanner.findings(body)
        self.assertNotIn("severity-distortion-ambiguity", categories(result))

    def test_detects_hedged_commitment_with_date(self) -> None:
        body = "我们会尽量在本周五前发出邀请。"
        result = scanner.findings(body)
        self.assertIn("commitment-hedge-ambiguity", categories(result))
        hedge_findings = [f for f in result if f["category"] == "commitment-hedge-ambiguity"]
        self.assertTrue(all(f["severity"] == "low" for f in hedge_findings))

    def test_detects_english_hedged_commitment_with_date(self) -> None:
        body = "We will try to send the invitations by Friday."
        result = scanner.findings(body)
        self.assertIn("commitment-hedge-ambiguity", categories(result))

    def test_detects_vague_commitment_without_date(self) -> None:
        body = "感谢反馈，我们会处理的。"
        result = scanner.findings(body)
        self.assertIn("commitment-hedge-ambiguity", categories(result))

    def test_confirmed_schedule_is_not_flagged(self) -> None:
        body = "课程已确认于10月24日14:00开始，邀请函已同步发出。"
        result = scanner.findings(body)
        self.assertNotIn("commitment-hedge-ambiguity", categories(result))

    def test_cli_missing_file_exits_nonzero(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(SCRIPTS / "screen_outgoing_body.py"), "Z:/no-such-file.html"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(1, completed.returncode)
        self.assertIn("could not read", completed.stdout)

    def test_bare_seven_digit_in_subject_is_detected(self) -> None:
        result = scanner.findings("Body text.", subject="Plan 1037143 Review")
        self.assertIn("subject-identifier", categories(result))
        self.assertEqual("high", [f for f in result if f["category"] == "subject-identifier"][0]["severity"])
        self.assertIn("1037143", matches(result, "subject-identifier"))

    def test_deliberation_ignores_common_units_and_rates(self) -> None:
        body = "Cost is 50 dollars per person, one session per day, and capacity guidance per Geo."
        result = scanner.findings(body)
        self.assertNotIn("deliberation-wording", categories(result))

    def test_deliberation_detects_person_name(self) -> None:
        result = scanner.findings("As suggested by Huan Xu, we will follow up per Marlon's instruction.")
        self.assertIn("deliberation-wording", categories(result))

    def test_deliberation_detects_chinese_patterns(self) -> None:
        body = "根据徐欢的建议，该需求经内部讨论后走SVP特批流程执行。"
        result = scanner.findings(body)
        self.assertIn("deliberation-wording", categories(result))

    def test_internal_link_includes_context_snippet_and_yourlearning(self) -> None:
        body = "Please enroll via https://wolf.yourlearning.ibm.com/activity/PLAN123 by Friday."
        result = scanner.findings(body)
        self.assertIn("internal-link", categories(result))
        link_finding = [f for f in result if f["category"] == "internal-link"][0]
        self.assertIn("https://wolf.yourlearning.ibm.com", link_finding["context"])
        self.assertIn("Please enroll via", link_finding["context"])


if __name__ == "__main__":
    unittest.main()

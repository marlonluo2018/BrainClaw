"""Deterministic scanner for outgoing email bodies (L&K-internal content).

Usage: py -3 assistant_brain/scripts/screen_outgoing_body.py <body-file> [--subject "..."] [--to addr,addr] [--json]

A detector, not a gate: it always exits 0 (missing file exits 1) and reports
findings for the EMAIL_REVIEW_RULEBOOK.md review to confirm or override.
Detected categories — EPD numbers, Class IDs, PO numbers, BrainClaw task IDs
(T###), internal-only link hosts, identifiers leaking into subjects, and
advisory ambiguity markers (unqualified audience scope, severity distortion,
hedged or vague commitments).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

from shared_config import configure_utf8_stdio

configure_utf8_stdio()

TAG_RE = re.compile(r"<[^>]+>")
EPD_RE = re.compile(r"\bEPD[ \t]*(?:No\.?|number|:|-|=)?[ \t]*(\d{6,8})\b", re.IGNORECASE)
EPD_LABELLED_RE = re.compile(r"\b(\d{7})\b")
TASK_ID_RE = re.compile(r"\bT\d{3}\b")
PO_RE = re.compile(r"\bP\.?O\.?[ \t]*(?:No\.?|number|:|-|=)?[ \t]*([A-Z0-9]{5,})\b", re.IGNORECASE)
CLASS_ID_RE = re.compile(r"\bClass[ \t]*(?:ID|No\.?|number)?[ \t]*[:#=]?[ \t]*([A-Z0-9]{4,})\b", re.IGNORECASE)
INTERNAL_HOSTS = ("w3.ibm.com", "lksprod.dst.ibm.com", "ibm.box.com", "ibm.sharepoint.com", "yourlearning.ibm.com")
HOST_RE = re.compile(r"https?://([a-z0-9.-]+)|([a-z0-9.-]+\.(?:com|net|org))", re.IGNORECASE)

# Wording that usually signals internal deliberation rather than a conclusion.
# Advisory only — the drafter decides; the scanner just flags it for review.
COMMON_UNITS = (
    r"(?:person|day|month|year|hour|week|session|learner|student|class|head|unit|geo|annum|"
    r"capita|item|user|seat|license|participant|attendee|batch|schedule|plan|policy|guidelines?|agreement|contract)"
)
DELIB_EN = (
    r"\b(?:as suggested by|as advised by)\s+[A-Za-z]+"
    r"|\baccording to\s+(?!" + COMMON_UNITS + r"\b)[A-Za-z]+"
    r"|\bper\s+(?!" + COMMON_UNITS + r"\b)[A-Z][a-z]+"
    r"|\binternal(?:ly)?\s+(?:discussion|alignment|process)\b"
    r"|\bwe\s+(?:considered|debated|weighed|hesitated)\b"
)
DELIB_ZH = (
    r"(?:根据|按照|按|依)\s*[一-龥A-Za-z]{2,10}\s*(?:的)?(?:建议|要求|意见|指示|安排)"
    r"|内部(?:讨论|沟通|对齐|评估|流程)"
    r"|(?:我们|团队|内部)\s*(?:评估|权衡|考虑|讨论)了"
    r"|(?:走|通过|经由)?\s*(?:SVP|GM|VP|总监)?\s*(?:特批|例外审批|off-?cycle)"
)
DELIBERATION_RE = re.compile(f"{DELIB_EN}|{DELIB_ZH}", re.IGNORECASE)

# Ambiguity patterns: unqualified scope and systemic/alarming process distortion
AUDIENCE_SCOPE_RE = re.compile(
    r"(?<![一-龥a-zA-Z0-9])(?:发给全员|发往全员|发到全员|发全员|面向全员|全员通告|全员广播|全员邮件|\bcompany-wide\b)"
    r"|(?<![一-龥a-zA-Z0-9])全员(?=(?:了|啦|发送|广播|通知|通告))",
    re.IGNORECASE,
)
SEVERITY_DISTORTION_RE = re.compile(
    r"(?:流程|机制|架构)\s*(?:一直在变动|频繁变动|还没走顺|还没理顺|混乱|受阻|瘫痪)"
    r"|(?:组织架构|团队调整)\s*(?:变动|调整)\s*(?:导致|使得)?\s*.*?(?:没法|无法|还没)"
    r"|\b(?:process in chaos|operations? disruption|systemic breakdown)\b",
    re.IGNORECASE,
)

# Ambiguity pattern: hedged or vague commitments (rulebook test 4). Flagged only
# when the sentence also carries a time marker, or matches a standalone vague
# commitment — advisory low, the semantic review judges if it reads as a promise.
SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\n]+")
# Contact-marker lines that only appear in a hand-written signature block —
# Outlook appends its own signature on send, so any of these in the draft
# means the body will carry two signatures.
SIGNATURE_MARKER_RE = re.compile(
    r"\b(?:Mobile|E-Mail|Email|Phone|Tel|Slack)\s*[:：]"
    r"|(?:手机|邮箱|电话)\s*[:：]",
    re.IGNORECASE,
)
COMMITMENT_HEDGE_RE = re.compile(
    r"尽量|争取|预计|应该问题不大|大概|后续会"
    r"|\b(?:will try to|aim to|expected to|hopefully|should be able to)\b",
    re.IGNORECASE,
)
TIME_CONTEXT_RE = re.compile(
    r"\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*[日号]|本周|下周|本月|下月|月底|季度末|下季度"
    r"|\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow|next week|next month|EOD|EOB)\b"
    r"|\b\d{1,2}/\d{1,2}\b",
    re.IGNORECASE,
)
VAGUE_COMMITMENT_RE = re.compile(
    r"我们会处理|会有人跟进|后续会跟进|会跟进|尽快安排|尽快处理|尽快确认|尽快推进|尽量安排",
)

# A literal backslash-dollar (e.g. "\$2,900") written into an HTML body renders
# as-is in the sent email. It almost always comes from escaping the dollar sign
# in a shell/Python string before writing the body file — never intended content.
ESCAPED_DOLLAR_RE = re.compile(r"\\\$")


def _vendor_terms_from_repo() -> list[str]:
    """Collect vendor company names and vendor-contact personal names.

    **Single source of truth: `assistant_brain/contacts.md`, section
    `## External (not in GAL)`.** There is no hardcoded vendor list — adding a
    vendor to contacts.md is what makes it detectable, so the list cannot drift
    out of sync with the repo and new vendors are protected without code changes.

    For each entry line, every one of these forms becomes a term:
      * bold names         `- **Coco** …`                  → Coco
      * email local part   `<koufulin@shida-edu.cn>`       → koufulin
      * email domain label `<…@shida-edu.cn>`              → shida-edu, shida
      * description nouns  `— 世达教育 (Shida Education)`  → 世达教育, Shida, Education*
      * parenthetical       `(Shida Education)`            → Shida

    Generic words are filtered out so the scanner does not flag ordinary prose.
    Returns de-duplicated terms, longest first so multi-word names win.
    """
    # Words that are never a vendor discriminator on their own.
    STOPWORDS = {
        # English generics / prose
        "the", "and", "for", "with", "from", "education", "training", "learning",
        "team", "group", "company", "limited", "ltd", "inc", "corp", "corporation",
        "delivery", "service", "services", "support", "contact", "assignment",
        "enrollment", "enrolment", "logistics", "purchase", "vendor", "context",
        "mobile", "phone", "office", "email", "https", "http", "certs", "cert",
        "ops", "min", "available", "reference", "question", "questions", "answer",
        "manager", "director", "coordinator", "co-ordinator", "specialist", "lead",
        "focal", "project", "program", "programme", "operations", "solutions",
        "technology", "consulting", "partner", "partners", "request", "requests",
        "exam", "exams", "schedule", "date", "time", "minute",
        # Regional / programme / framework acronyms: ordinary business vocabulary.
        # Flagging these would fire on almost every training email.
        "apac", "anz", "emea", "americas", "gcg", "fnc", "gls", "cdmp", "itil",
        "rhls", "q1", "q2", "q3", "q4", "fy26", "fy27", "ph", "sg", "cn", "jp",
        # Role / org phrases that appear in descriptions but name no vendor.
        "project coordinator", "learning services", "education delivery",
        "delivery manager", "operations focal", "purchase contact",
        "training delivery", "exam requests", "learning subscription",
    }
    # Chinese generics that must never be flagged alone.
    CJK_STOPWORDS = {"教育", "培训", "公司", "有限", "集团", "联系", "经理", "老师", "机构"}
    # Domain labels that carry no vendor identity.
    DOMAIN_STOPWORDS = {
        "com", "cn", "net", "org", "ibm", "my", "in", "co", "edu", "gov", "io",
        "calendly", "www", "gmail", "outlook", "mail",
    }

    contacts = Path(__file__).resolve().parent.parent / "contacts.md"
    if not contacts.exists():
        return []

    text = contacts.read_text(encoding="utf-8", errors="replace")
    external = re.search(r"^##\s+External[^\n]*$([\s\S]*?)(?=^##\s|\Z)", text, re.MULTILINE)
    if not external:
        return []

    terms: set[str] = set()

    def _add(raw: str) -> None:
        term = raw.strip().strip("()（）[]【】,.;:—–-*_")
        if not (2 <= len(term) <= 24):
            return
        if not re.search(r"[A-Za-z\u4e00-\u9fff]", term):
            return
        if term.lower() in STOPWORDS or term in CJK_STOPWORDS:
            return
        # A bare generic English word with no capital and no digit is noise.
        if re.fullmatch(r"[a-z]+", term) and len(term) < 5:
            return
        terms.add(term)

    for line in external.group(1).splitlines():
        stripped = line.strip()
        if not stripped.startswith("-"):
            continue

        body = stripped.lstrip("-").strip()

        # 1) Bold names — usually the contact person. Vendors are also written
        #    bold, e.g. "- **SHIDA / 世达教育** <x@y> — …".
        for bold in re.findall(r"\*\*(.+?)\*\*", body):
            for part in re.split(r"[/／|、]", bold):
                _add(part)

        # 2) Email local part (a vendor alias) + meaningful domain labels.
        for email in re.findall(r"<([^>]+@[^>]+)>", body):
            local, _, domain = email.partition("@")
            _add(local)
            # domain "shida-edu.cn" -> "shida-edu" -> also "shida"
            for label in domain.split("."):
                if label and label.lower() not in DOMAIN_STOPWORDS:
                    _add(label)
                    for piece in re.split(r"[-_]", label):
                        if piece and piece.lower() not in DOMAIN_STOPWORDS and len(piece) >= 4:
                            _add(piece)

        # 3) Company name in the description: "- **Coco** <…> — 世达教育 (Shida Education)".
        #    Only the leading run of the description is the company name; later
        #    words are role/mobile/phone prose and must not become terms.
        desc = re.split(r"—|–", body, maxsplit=1)
        if len(desc) > 1:
            tail = desc[1].strip()
            lead = re.split(r"[,;|(（]", tail, maxsplit=1)[0].strip()
            # Multi-word Latin names stay whole ("Red Hat", not "Red" + "Hat").
            for run in re.findall(r"[A-Za-z][A-Za-z&.\-]*(?:\s+[A-Z][A-Za-z&.\-]*)*", lead):
                _add(run)
            # Chinese company names: also register the leading 2-character stem so
            # abbreviations like "世达" (from "世达教育") are caught too.
            for run in re.findall(r"[\u4e00-\u9fff]{2,}", lead):
                _add(run)
                if len(run) >= 3:
                    _add(run[:2])
            # Latin alias inside the parenthetical, e.g. "(Shida Education)"
            paren = re.search(r"[(（]([^)）]+)[)）]", tail)
            if paren:
                first = paren.group(1).strip().split()[0] if paren.group(1).strip() else ""
                _add(first)

    return sorted(terms, key=len, reverse=True)


VENDOR_TERMS = _vendor_terms_from_repo()


def _vendor_name_re(terms: list[str]) -> re.Pattern | None:
    if not terms:
        return None
    # Latin terms: word-bounded, case-insensitive. CJK terms: plain alternation.
    latin = [re.escape(t) for t in terms if re.search(r"[A-Za-z]", t)]
    cjk = [re.escape(t) for t in terms if not re.search(r"[A-Za-z]", t)]
    parts = []
    if latin:
        parts.append(r"\b(?:" + "|".join(latin) + r")\b")
    if cjk:
        parts.append(r"(?:" + "|".join(cjk) + r")")
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


VENDOR_NAME_RE = _vendor_name_re(VENDOR_TERMS)

# --- Unverified Chinese personal names (hard block, Marlon 2026-11-23) -------
# Rule: outgoing mail uses the pinyin name unless the Chinese characters are
# Bluepage-verified. contacts.md is the allow-list — it only records verified
# characters (unverified names live there as pinyin only). Any CJK run in the
# body that looks like a personal name but is NOT registered in contacts.md is
# an unverified name and must be replaced with pinyin before sending.

# Common Chinese surnames, used only to decide whether a CJK run is a *name*
# rather than ordinary Chinese prose (which is legitimate in a Chinese body).
_CJK_SURNAME = (
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董袁潘"
    "于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江"
    "尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤聂欧阳司马诸葛上官"
    "安常乔朴康温施洪翟颜倪童包屈成游阳左吉尚甘费岑晏牧凌卓缪简胥翁宿宗荆晁闵苑苗邝柯"
)
# A candidate name: a surname followed by 1-2 further characters.
# Characters that are function words or common business vocabulary. A real Chinese
# personal name does not contain them, so a surname run carrying any of these is
# ordinary prose ("流程与审批" -> 程与审, "于采购", "周反馈") and must not be flagged.
_CJK_PROSE_CHARS = set(
    "的了和与及或并而其之在为是对于有没不是请各位我们你他她它们这回次本"
    "确认流程审批安排后续再同步预计周反馈提交采购关所能需要可以应该怎样如"
    "何么问题情况时地点内要求完成按参加动统负责团队业务项计划预算开班课"
    "程培训学习报名截止日相具体下谢收注意提醒尽快及时前目现"
)
# NOTE: characters that are prose markers in one word but name characters in
# another (和 in 云福和; 娜 in 娜仁格日楽 / 安娜; 安 in 安娜 vs 安排) are removed from
# this set below, once the verified-name allow-list is known.

# A candidate name: a surname-led run of 2-3 characters containing no prose char.
_CJK_PERSON_RE = re.compile(r"[" + _CJK_SURNAME + r"][\u4e00-\u9fff]{1,2}")

# Chinese forms of address that mark a name without being part of it: 肖老师,
# 王工, 李总, 张经理. Any run carrying one of these is a 称谓 to look up.
# Multi-character markers only: a bare 工/总/董 also occurs in ordinary words
# (工人, 总结, 董事), so the run must carry the HQ-style 称谓 in full (王工, 李总).
_CJK_TITLE_MARKERS = (
    "老师", "经理", "主管", "主任", "部长", "总监", "同学", "先生", "女士", "教授", "博士",
    "工工", "总工",
)


def _verified_cjk_names_from_repo() -> set[str]:
    """Return the Chinese names registered in contacts.md (the verified allow-list).

    Only CJK inside parentheses attached to a Latin name count as a verified name
    ("JIAO YANG (杨娇)", "Wan Zhong Li (李万忠)"). Prose bolded elsewhere in the
    file (section notes) must not leak into the allow-list. contacts.md no longer
    stores unverified characters, so presence here == verified.
    """
    contacts = Path(__file__).resolve().parent.parent / "contacts.md"
    if not contacts.exists():
        return set()
    text = contacts.read_text(encoding="utf-8", errors="replace")
    names: set[str] = set()
    for bold in re.findall(r"\*\*(.+?)\*\*", text):
        if not re.search(r"[A-Za-z]", bold):
            # A bold segment that is *only* Chinese (e.g. a Slack handle) is a name
            # too, but must be short — prose notes are long.
            if len(bold) <= 6 and re.fullmatch(r"[\u4e00-\u9fff]{2,3}", bold):
                names.add(bold)
            continue
        # Latin + Chinese, e.g. "JIAO YANG (杨娇)" / "Feng Liu (刘峰)": the Chinese
        # personal name is the 2-3 character run; longer runs are role prose.
        for run in re.findall(r"[\u4e00-\u9fff]{2,8}", bold):
            if len(run) <= 3:
                names.add(run)
    return names


VERIFIED_CJK_NAMES = _verified_cjk_names_from_repo()
# Every character that appears in a verified name is name-legitimate by definition.
_CJK_NAME_CHARS = {char for name in VERIFIED_CJK_NAMES for char in name} | {"安", "娜", "和"}
# A character that legitimately appears in a person's name can never be used to
# decide a run is prose (see the note beside _CJK_PROSE_CHARS).
_CJK_PROSE_CHARS -= _CJK_NAME_CHARS


def cjk_person_refs(text: str) -> list[str]:
    """Every Chinese form of address in `text` (the 称谓).

    Detection does NOT pre-filter by "looks like a name" — a 称谓 the surname
    heuristic misses (肖老师, 王工, 老张) would then go unexamined. Candidates are
    surname-led runs, 老/小 nicknames, title-marked runs, and names registered in
    contacts.md. Ordinary prose is excluded by the prose-character test.
    """
    refs: list[str] = []

    def _add(run: str) -> None:
        if run and run not in refs:
            refs.append(run)

    for match in _CJK_PERSON_RE.finditer(text):
        _add(match.group(0))
    for run in re.findall(r"[\u4e00-\u9fff]{2,4}", text):
        _add(run)
    return refs


def _is_cjk_name_run(ref: str) -> bool:
    """True when `ref` is plausibly a form of address, not prose."""
    if any(ref == v or ref in v for v in VERIFIED_CJK_NAMES):
        return True
    if any(marker in ref for marker in _CJK_TITLE_MARKERS):
        return True
    if any(c in _CJK_PROSE_CHARS for c in ref):
        return False
    if ref[0] in _CJK_SURNAME:
        return True
    if ref[0] in "老小" and len(ref) >= 2 and ref[1] in _CJK_SURNAME:
        return True
    return False


_BP_CACHE: dict[str, tuple[str, str]] = {}


def bluepage_native_name(addr: str) -> tuple[str, str]:
    """Return (pinyin full name, native Chinese name) for `addr`, or ("", "").

    Bluepage `name.native` is the authoritative source, but it is an optional
    self-service field: measured 2026-11-23, only 3 of 14 China colleagues had it
    filled. An empty native name means "unknown", never "wrong" — that distinction
    is what the review renders.
    """
    if addr in _BP_CACHE:
        return _BP_CACHE[addr]
    try:
        bp_dir = Path(__file__).resolve().parent.parent / "skills" / "bluepage-skill" / "scripts"
        if str(bp_dir) not in sys.path:
            sys.path.insert(0, str(bp_dir))
        from bluepage_skill import get_profile_raw  # type: ignore

        data, _source = get_profile_raw(addr)
        data = data or {}
        name = data.get("name") or {}
        native = name.get("native") or {}
        full = data.get("nameFull") or data.get("nameDisplay") or ""
        native_name = (native.get("last") or "") + (native.get("first") or "")
        # Cache per process: Bluepage occasionally answers without the `name` block,
        # and a lookup must not flip between "confirmed" and "unknown" mid-review.
        _BP_CACHE[addr] = (full, native_name)
        return full, native_name
    except Exception:
        return "", ""


def check_cjk_contacts(text: str, recipients: list[str] | None = None) -> dict:
    """Check every Chinese form of address in `text` against contacts.md and Bluepage.

    Marlon 2026-11-23. Two gates, in this order:

    1. **Registration gate.** A person must already be in contacts.md before their
       Chinese name is used in mail. Bluepage having a native name is NOT enough —
       having the name is not the same as having recorded it. A 称谓 that matches
       nobody in contacts.md is `unregistered` → 🔴 block, fix is "add the person
       to contacts.md first, then use the name".
    2. **Correctness gate.** For a registered person, Bluepage `name.native` is
       compared against the 称谓. Because that field is optional and sparse
       (3 of 14 China colleagues measured 2026-11-23), three outcomes:
         * confirmed — native name matches (✅ pass);
         * mismatch  — native name differs (🔴 wrong characters for this person);
         * unknown   — native name not filled, so correctness cannot be judged
                       (⚠️ ask the user to confirm; it is not proof of an error).

    Returns {"confirmed", "mismatch", "unregistered", "unknown"} lists.
    """
    recipients = recipients or []
    profiles = {addr: bluepage_native_name(addr) for addr in recipients}
    contacts = _contacts_text()
    confirmed: list[tuple[str, str]] = []
    mismatch: list[tuple[str, str]] = []
    unregistered: list[str] = []
    unknown: list[str] = []
    seen: set[str] = set()

    for ref in cjk_person_refs(text):
        if ref in seen or not _is_cjk_name_run(ref):
            continue
        seen.add(ref)
        core = ref
        for marker in _CJK_TITLE_MARKERS:
            core = core.replace(marker, "")

        # Gate 1 — must be registered in contacts.md.
        if not _registered_in_contacts(ref, contacts):
            unregistered.append(ref)
            continue

        # Gate 2 — resolve WHICH person this 称谓 means, then compare.
        # Identity is resolved from contacts.md first (the registry binds a Chinese
        # name to an address); only then is that person's Bluepage native name
        # compared. Looking the 称谓 up across every recipient instead would let
        # 杨娇 match 张莹's entry and report the wrong person as a mismatch.
        addr_for_ref = _address_for_cjk_name(ref, core, contacts)
        if addr_for_ref and addr_for_ref in profiles:
            full, native = profiles[addr_for_ref]
            if not native:
                unknown.append(ref)
            elif ref in native or (core and core in native):
                confirmed.append((ref, addr_for_ref + " (" + native + ")"))
            else:
                mismatch.append((ref, full + " " + native))
            continue

        # Not one of the mail's recipients: fall back to any recipient whose
        # native name contains it, else report it as unverified for this thread.
        hit_addr = ""
        for addr, (_full, native) in profiles.items():
            if native and (ref in native or (core and core in native)):
                hit_addr = addr
                break
        if hit_addr:
            confirmed.append((ref, hit_addr + " (" + profiles[hit_addr][1] + ")"))
            continue
        native_addrs = [(a, n) for a, (_f, n) in profiles.items() if n]
        if native_addrs:
            mismatch.append((ref, "收件人中无此中文名；在场：" + "、".join(a + " " + n for a, n in native_addrs)))
        else:
            unknown.append(ref)
    return {"confirmed": confirmed, "mismatch": mismatch,
            "unregistered": unregistered, "unknown": unknown}


def _address_for_cjk_name(ref: str, core: str, contacts: str) -> str:
    """Return the email address whose contacts.md entry carries this Chinese name."""
    for line in contacts.splitlines():
        if not line.lstrip().startswith("-"):
            continue
        if not (ref in line or (core and len(core) >= 2 and core in line)):
            continue
        m = re.search(r"<([^>]+@[^>]+)>", line)
        if m:
            return m.group(1).strip().lower()
    return ""


def _contacts_text() -> str:
    contacts = Path(__file__).resolve().parent.parent / "contacts.md"
    if not contacts.exists():
        return ""
    return contacts.read_text(encoding="utf-8", errors="replace")


def _registered_in_contacts(ref: str, contacts: str) -> bool:
    """True when `ref` (or its core, for title forms) is registered in contacts.md."""
    if not contacts:
        return False
    core = ref
    for marker in _CJK_TITLE_MARKERS:
        core = core.replace(marker, "")
    for line in contacts.splitlines():
        if not line.lstrip().startswith("-"):
            continue
        if ref and ref in line:
            return True
        if core and len(core) >= 2 and core in line:
            return True
    return False


def unverified_cjk_names(text: str, recipients: list[str] | None = None) -> list[str]:
    """称谓 that are unregistered, wrong for the recipient, or unverifiable."""
    r = check_cjk_contacts(text, recipients)
    return r["unregistered"] + [n for n, _ in r["mismatch"]] + r["unknown"]


def cjk_review_block(text: str, recipients: list[str] | None = None) -> str:
    """Render the 称谓 check for the review (pasted verbatim, Marlon 2026-11-23)."""
    r = check_cjk_contacts(text, recipients)
    conf = r["confirmed"]
    mis = r["mismatch"]
    unreg = r["unregistered"]
    unk = r["unknown"]
    if not (conf or mis or unreg or unk):
        return "**中文称谓核对:** 无中文称谓 — 不适用（规则：不在 contacts.md 或无法核对的一律用拼音）"
    lines = ["**中文称谓核对 (contacts.md → Bluepage name.native):**"]
    for name, who in conf:
        lines.append("- ✅ `" + name + "` → 已登记，Bluepage 确认：" + who)
    for name in unreg:
        lines.append("- 🔴 `" + name + "` → **不在 contacts.md** — 改用拼音")
    for name, who in mis:
        lines.append("- 🔴 `" + name + "` → Bluepage 不符（在场人员：" + who + "）— 名字写错，改用拼音或改正")
    for name in unk:
        lines.append("- 🔴 `" + name + "` → 已登记，但 Bluepage 未填 native 名，无法核对 — 改用拼音")
    return "\n".join(lines)


def strip_html(raw: str) -> str:
    """Strip tags, comments, and style/script blocks; unescape entities."""
    text = re.sub(r"<!--.*?-->", " ", raw, flags=re.DOTALL)
    text = re.sub(r"<(style|script)\b[^>]*>.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = TAG_RE.sub(" ", text)
    return html.unescape(text)


def _hosts(text: str) -> list[str]:
    hosts = []
    for match in HOST_RE.finditer(text):
        host = match.group(1) or match.group(2)
        if host:
            hosts.append(host.lower())
    return hosts


def findings(body_text: str, subject: str = "", recipients: list[str] | None = None) -> list[dict]:
    """Return findings for one outgoing body (already HTML-stripped) and subject.

    Each finding: {"category", "severity", "match", "context"}.
    "severity" is a scanning-level default ("high"/"low"); the drafter may
    downgrade a finding with recipient-context (e.g. EPD kept for an L&K
    internal reimbursement thread) and must say so in the Draft Review.
    """
    text = strip_html(body_text)
    subject_text = strip_html(subject) if subject else ""
    found: list[dict] = []

    def add(category: str, severity: str, match: str, context: str) -> None:
        snippet = " ".join(context.split())[:120]
        found.append({"category": category, "severity": severity, "match": match, "context": snippet})

    for match in EPD_RE.finditer(text):
        add("epd-number", "high", f"EPD {match.group(1)}", text[max(0, match.start() - 40):match.end() + 40])
    for match in EPD_LABELLED_RE.finditer(text):
        if EPD_RE.search(text[max(0, match.start() - 8):match.end()]) or re.search(
            r"(?i)\bepd\b", text[max(0, match.start() - 60):match.start()]
        ):
            continue  # already captured with its label
        add("epd-number", "low", match.group(1), text[max(0, match.start() - 40):match.end() + 40])
    for match in TASK_ID_RE.finditer(text):
        add("task-id", "high", match.group(0), text[max(0, match.start() - 40):match.end() + 40])
    for match in PO_RE.finditer(text):
        # With re.IGNORECASE the ID group also matches plain letters, so words like
        # "postponement" decompose into "po" + "stponement". Real PO references
        # always carry digits — require at least one to clear those false hits.
        if not any(c.isdigit() for c in match.group(1)):
            continue
        add("po-number", "high", f"PO {match.group(1)}", text[max(0, match.start() - 40):match.end() + 40])
    for match in CLASS_ID_RE.finditer(text):
        # Like PO ids, real Class ids carry digits — "class will"/"class runs"
        # otherwise decompose into a false positive via IGNORECASE.
        if not any(c.isdigit() for c in match.group(1)):
            continue
        add("class-id", "high", f"Class {match.group(1)}", text[max(0, match.start() - 40):match.end() + 40])
    for match in HOST_RE.finditer(text):
        host = (match.group(1) or match.group(2) or "").lower()
        if (
            host in INTERNAL_HOSTS
            or host.endswith(".yourlearning.ibm.com")
            or host.endswith(".box.com")
            or host.endswith(".sharepoint.com")
        ):
            add("internal-link", "high", host, text[max(0, match.start() - 40):match.end() + 40])
    for match in DELIBERATION_RE.finditer(text):
        add("deliberation-wording", "low", match.group(0), text[max(0, match.start() - 40):match.end() + 40])
    if VENDOR_NAME_RE:
        # Rulebook row: "Vendor contact names when a business requester is on the
        # thread" → 🔴 high. The scanner cannot see the thread, so it always flags
        # vendor companies/contacts; the review clears it for L&K-internal-only
        # audiences by saying so explicitly on the 🟡 line.
        for match in VENDOR_NAME_RE.finditer(text):
            add("vendor-name", "high", match.group(0), text[max(0, match.start() - 40):match.end() + 40])
    # Chinese 称谓 check (Marlon 2026-11-23, policy finalised same day).
    # One rule, no exceptions: use pinyin unless the name is confirmed. All three
    # failure modes are hard blocks and the fix is always the same — respell in pinyin:
    #   * unregistered — the person is not in contacts.md. This is how one-off
    #     recipients (e.g. the T166 badge learners) are handled: they are not
    #     contacts.md material, so they get pinyin in mail.
    #   * mismatch — Bluepage native name contradicts the characters used.
    #   * unconfirmed — registered, but Bluepage has no native name to compare
    #     (~21% coverage), so the characters cannot be vouched for.
    cjk = check_cjk_contacts(text, recipients)
    for name in cjk["unregistered"]:
        start = text.find(name)
        add("chinese-name-unregistered", "high", name,
            text[max(0, start - 40):start + len(name) + 40] + " | not in contacts.md — use pinyin")
    for name, who in cjk["mismatch"]:
        start = text.find(name)
        add("unverified-chinese-name", "high", name,
            text[max(0, start - 40):start + len(name) + 40] + " | Bluepage: " + who)
    for name in cjk["unknown"]:
        start = text.find(name)
        add("unverified-chinese-name-unconfirmed", "high", name,
            text[max(0, start - 40):start + len(name) + 40] + " | no Bluepage native name — use pinyin")
    for match in ESCAPED_DOLLAR_RE.finditer(text):
        add("escaped-dollar", "high", r"\$", text[max(0, match.start() - 40):match.end() + 40])
    # Outlook auto-appends the sender's signature; a signature block written
    # into the draft duplicates it (2026-11-09 incident). Two or more contact
    # marker lines means a hand-written signature block is present.
    signature_markers = SIGNATURE_MARKER_RE.findall(text)
    if len(signature_markers) >= 2:
        add(
            "signature-block",
            "high",
            "/".join(signature_markers[:3]),
            text[-200:],
        )
    for match in AUDIENCE_SCOPE_RE.finditer(text):
        add("audience-scope-ambiguity", "high", match.group(0), text[max(0, match.start() - 40):match.end() + 40])
    for match in SEVERITY_DISTORTION_RE.finditer(text):
        add("severity-distortion-ambiguity", "high", match.group(0), text[max(0, match.start() - 40):match.end() + 40])
    for sentence in SENTENCE_SPLIT_RE.split(text):
        hedge = COMMITMENT_HEDGE_RE.search(sentence)
        if hedge and TIME_CONTEXT_RE.search(sentence):
            add("commitment-hedge-ambiguity", "low", hedge.group(0), sentence)
            continue
        vague = VAGUE_COMMITMENT_RE.search(sentence)
        if vague:
            add("commitment-hedge-ambiguity", "low", vague.group(0), sentence)

    # Subject rules from EMAIL_WORKFLOW.md: never EPD numbers or Class IDs.
    if subject_text:
        for match in EPD_RE.finditer(subject_text):
            add("subject-identifier", "high", match.group(0), f"subject: {subject_text}")
        for match in EPD_LABELLED_RE.finditer(subject_text):
            if not any(f["category"] == "subject-identifier" and match.group(0) in f["match"] for f in found):
                add("subject-identifier", "high", match.group(0), f"subject: {subject_text}")
        for match in CLASS_ID_RE.finditer(subject_text):
            add("subject-identifier", "high", match.group(0), f"subject: {subject_text}")
    return found


def render(findings_list: list[dict]) -> str:
    if not findings_list:
        return "Screen: clean — no L&K-internal content patterns detected."
    lines = [f"Screen: {len(findings_list)} finding(s)"]
    for index, item in enumerate(findings_list, start=1):
        lines.append(
            f"  {index}. [{item['severity']}] {item['category']} — {item['match']} — \"{item['context']}\""
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan an outgoing email body for L&K-internal content")
    parser.add_argument("body_file", type=Path)
    parser.add_argument("--subject", default="")
    parser.add_argument("--to", default="", help="comma-separated To/Cc addresses; enables the Bluepage 中文名 check")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    try:
        raw = args.body_file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"ERROR: could not read body file: {exc}")
        return 1
    recipients = [a.strip() for a in args.to.split(",") if a.strip()] if args.to else []
    result = findings(raw, args.subject, recipients)
    if args.as_json:
        print(json.dumps({
            "body_file": str(args.body_file),
            "recipients": recipients,
            "findings": result,
            "cjk_check": check_cjk_contacts(strip_html(raw), recipients),
            "cjk_review_block": cjk_review_block(strip_html(raw), recipients),
        }, ensure_ascii=False, indent=2))
    else:
        print(render(result))
        # The 称谓 check belongs in the REVIEW the user approves, not only in the
        # screen — printed in the rulebook's own line format for pasting verbatim.
        print()
        if not recipients:
            print("**中文称谓核对:** ⚠️ 未提供收件人 (--to)，无法核对中文名 — 必须带 --to 重跑")
        else:
            print(cjk_review_block(strip_html(raw), recipients))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

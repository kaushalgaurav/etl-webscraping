"""Fixed report wording in other languages: headings, labels, units, state names.

Written once by hand (not by the translation service) because short headings
translate badly out of context. Hindi only for now; a language without an entry
here gets its fixed wording through Sarvam like any other text.
"""
from __future__ import annotations

import re

# The crosswalk's state names (and common spellings of them) in Hindi.
STATES_HI: dict[str, str] = {
    "All India": "अखिल भारत",
    "India": "भारत",
    "Andaman & Nicobar Islands": "अंडमान और निकोबार द्वीपसमूह",
    "Andaman and Nicobar Islands": "अंडमान और निकोबार द्वीपसमूह",
    "Andhra Pradesh": "आंध्र प्रदेश",
    "Arunachal Pradesh": "अरुणाचल प्रदेश",
    "Assam": "असम",
    "Bihar": "बिहार",
    "Chandigarh": "चंडीगढ़",
    "Chhattisgarh": "छत्तीसगढ़",
    "Dadra & Nagar Haveli": "दादरा और नगर हवेली",
    "Dadra and Nagar Haveli": "दादरा और नगर हवेली",
    "Daman & Diu": "दमन और दीव",
    "Daman and Diu": "दमन और दीव",
    "Dadra and Nagar Haveli and Daman and Diu": "दादरा और नगर हवेली और दमन और दीव",
    "Delhi": "दिल्ली",
    "NCT of Delhi": "राष्ट्रीय राजधानी क्षेत्र दिल्ली",
    "Goa": "गोवा",
    "Gujarat": "गुजरात",
    "Haryana": "हरियाणा",
    "Himachal Pradesh": "हिमाचल प्रदेश",
    "Jammu & Kashmir": "जम्मू और कश्मीर",
    "Jammu and Kashmir": "जम्मू और कश्मीर",
    "Jharkhand": "झारखंड",
    "Karnataka": "कर्नाटक",
    "Kerala": "केरल",
    "Ladakh": "लद्दाख",
    "Lakshadweep": "लक्षद्वीप",
    "Madhya Pradesh": "मध्य प्रदेश",
    "Maharashtra": "महाराष्ट्र",
    "Manipur": "मणिपुर",
    "Meghalaya": "मेघालय",
    "Mizoram": "मिज़ोरम",
    "Nagaland": "नागालैंड",
    "Odisha": "ओडिशा",
    "Orissa": "ओडिशा",
    "Pondicherry": "पुडुचेरी",
    "Puducherry": "पुडुचेरी",
    "Punjab": "पंजाब",
    "Rajasthan": "राजस्थान",
    "Sikkim": "सिक्किम",
    "Tamil Nadu": "तमिलनाडु",
    "Telangana": "तेलंगाना",
    "Tripura": "त्रिपुरा",
    "Uttar Pradesh": "उत्तर प्रदेश",
    "Uttarakhand": "उत्तराखंड",
    "Uttaranchal": "उत्तराखंड",
    "West Bengal": "पश्चिम बंगाल",
}

FIXED_PLACES: dict[str, dict[str, str]] = {"hi": {k.casefold(): v for k, v in STATES_HI.items()}}


def fixed_place(name: str, code: str) -> str | None:
    return FIXED_PLACES.get(code, {}).get((name or "").strip().casefold())


# Every fixed string the report template prints, by language. Keys are the
# English text (with {placeholders}); a missing key prints the English.
FIXED: dict[str, dict[str, str]] = {"hi": {
    ".": "।",
    # cover, footer
    "Summary Report": "सारांश रिपोर्ट",
    "Generated {date}": "तैयार: {date}",
    "{place} · {period} | Summary Report": "{place} · {period} | सारांश रिपोर्ट",
    "page ": "पृष्ठ ",
    " of ": " / ",
    # at a glance
    "At a Glance": "एक नज़र में",
    "What {place} shows for {period}": "{period} में {place} की स्थिति",
    ", compared with {prev}": ", {prev} की तुलना में",
    ", from {sources} data": ", {sources} के आँकड़ों से",
    "vs {prev}": "{prev} की तुलना में",
    "Fixed reference": "स्थिर संदर्भ",
    "Note: {text}": "टिप्पणी: {text}",
    "What this covers": "इस रिपोर्ट में",
    "Place": "स्थान",
    "Period": "अवधि",
    "Compared with": "तुलना",
    "Sources": "स्रोत",
    "Theme": "विषय",
    "Main indicator": "मुख्य संकेतक",
    "Data merged": "आँकड़े जोड़े गए",
    "The story in brief": "संक्षेप में",
    # overall + focus
    "Overall insights": "समग्र निष्कर्ष",
    "Where to focus": "किन पर ध्यान दें",
    "Behind on": "पीछे",
    "Worse on": "पहले से ख़राब",
    "Why": "कारण",
    "{n} of {total}": "{total} में से {n}",
    "Indicators needing attention": "ध्यान देने योग्य संकेतक",
    # indicators, projections, evidence
    "Indicator by indicator": "संकेतकवार विवरण",
    "Looking ahead": "आगे की दिशा",
    "Estimate": "अनुमान",
    "Actual": "वास्तविक",
    "Likely low": "संभावित न्यूनतम",
    "Likely high": "संभावित अधिकतम",
    "Estimates from past values by a forecasting model (Chronos). Not a certainty: real values depend on what changes.":
        "पिछले मानों से एक पूर्वानुमान मॉडल (Chronos) द्वारा अनुमान। यह निश्चित नहीं है: "
        "वास्तविक मान इस पर निर्भर करते हैं कि क्या बदलता है।",
    "Estimates are shown for the latest year only.": "अनुमान केवल नवीनतम वर्ष के लिए दिखाए जाते हैं।",
    "That would be an improvement.": "यह एक सुधार होगा।",
    "That would be a step back.": "यह एक गिरावट होगी।",
    "Evidence in Brief": "साक्ष्य संक्षेप में",
    "Figure {n}": "चित्र {n}",
    "Value": "मान",
    "Change": "बदलाव",
    "Rank": "रैंक",
    "Flags": "चेतावनी",
    # notes, back cover
    "Notes & Sources": "टिप्पणियाँ और स्रोत",
    "About these figures": "इन आँकड़ों के बारे में",
    "and {n} more": "और {n} अन्य",
    "Definitions": "परिभाषाएँ",
    "Data: {sources}": "आँकड़े: {sources}",
    ", merged on {date}": ", {date} को जोड़े गए",
    "Boundaries: Census 2011 (DataMeet)": "सीमाएँ: जनगणना 2011 (DataMeet)",
    "Boundaries: Census 2011 (DataMeet), CC BY 2.5 India.": "सीमाएँ: जनगणना 2011 (DataMeet), CC BY 2.5 India.",
    "Values over 100% and negative counts are kept in totals and marked; they are left out of rankings and findings.":
        "100% से अधिक मान और ऋणात्मक गिनतियाँ योग में शामिल हैं और चिह्नित हैं; "
        "इन्हें रैंकिंग और निष्कर्षों से बाहर रखा गया है।",
    "This report": "यह रिपोर्ट",
    "Generated": "तैयार",
    "How it was made": "कैसे बनी",
    "Figures computed by nimbli from the sources listed; no model wrote a number.":
        "सभी आँकड़े nimbli ने ऊपर दिए स्रोतों से निकाले हैं; कोई भी संख्या किसी मॉडल ने नहीं लिखी।",
    "Text translated by machine (Sarvam); every number in it was checked against the English.":
        "पाठ का मशीनी अनुवाद (Sarvam) किया गया है; उसकी हर संख्या का मिलान अंग्रेज़ी से किया गया है।",
    "{n} text(s) are shown in English because their translation could not be checked.":
        "{n} पाठ अंग्रेज़ी में ही दिखाए गए हैं, क्योंकि उनके अनुवाद की जाँच नहीं हो सकी।",
    # flag words (render.FLAG_WORDS)
    "above 100%": "100% से अधिक",
    "negative value": "ऋणात्मक मान",
    "few places reporting": "कम स्थानों से रिपोर्ट",
    "reported places only": "केवल रिपोर्ट करने वाले स्थान",
    # source names (meta.sources)
    "Census": "जनगणना",
    "Website": "वेबसाइट",
    "Uploaded file": "अपलोड की गई फ़ाइल",
    "Uploaded files: {files}": "अपलोड की गई फ़ाइलें: {files}",
    "HMIS": "HMIS",
}}


def text(code: str):
    """`t(english, **values)` for the template: the language's fixed wording, else the English."""
    table = FIXED.get(code, {})

    def t(english: str, **values) -> str:
        wording = table.get(english, english)
        return wording.format(**values) if values else wording

    return t


def fixed(english: str, code: str) -> str | None:
    return FIXED.get(code, {}).get(english)


# Month names in dates the backend writes ("04 Dec 2026, 02:32 PM IST").
MONTHS: dict[str, dict[str, str]] = {"hi": {
    "Jan": "जनवरी", "Feb": "फ़रवरी", "Mar": "मार्च", "Apr": "अप्रैल", "May": "मई", "Jun": "जून",
    "Jul": "जुलाई", "Aug": "अगस्त", "Sep": "सितंबर", "Oct": "अक्टूबर", "Nov": "नवंबर", "Dec": "दिसंबर"}}
_MONTH = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b")


def date_text(value: str | None, code: str) -> str | None:
    """'04 Dec 2026, 02:32 PM IST' → '04 दिसंबर 2026, 02:32 PM IST' (no service call)."""
    months = MONTHS.get(code)
    if not value or not months:
        return value
    return _MONTH.sub(lambda m: months[m.group(1)], value)


# Unit words written after a number by fmt.value / fmt.change.
UNIT_WORDS: dict[str, dict[str, str]] = {"hi": {"Cr": "करोड़", "L": "लाख", "pts": "अंक"}}
_UNIT = re.compile(r"(?<=\d) (Cr|L|pts)\b")


def value_text(value: str | None, code: str) -> str | None:
    """'116.24 Cr' → '116.24 करोड़'; only a unit right after a number changes."""
    words = UNIT_WORDS.get(code)
    if not value or not words:
        return value
    return _UNIT.sub(lambda m: " " + words[m.group(1)], value)

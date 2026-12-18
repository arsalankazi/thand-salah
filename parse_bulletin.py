"""Parse an MPKV Rahuri agromet bulletin (English or Marathi; PDF or extracted text).

Usage:  python parse_bulletin.py bulletin.pdf      (needs: pip install pdfplumber)
        python parse_bulletin.py bulletin.txt
Numbers are read by code. Anything unexpected is listed in needs_review.
Dates come from the "< Dates >" row, NOT from the header (the English header of the
15.12.2026 bulletin says 12-16 Dec while the real forecast days are 16-20 Dec).
"""
import re, json, sys
from datetime import datetime, timedelta

DEV = str.maketrans("०१२३४५६७८९", "0123456789")
EN_ROWS = {"Rainfall": "rain_mm", "Max. Temp": "max_temp_c", "Min. Temp": "min_temp_c",
           "Cloud Cover": "cloud_cover", "Max. RH": "max_rh", "Min. RH": "min_rh",
           "Wind Speed": "wind_kmph"}
MR_ROWS = {"पाऊस": "rain_mm", "कमाल तापमान": "max_temp_c", "किमान तापमान": "min_temp_c",
           "ढग स्थिती": "cloud_cover", "सकाळची सापेक्ष": "max_rh", "दुपारची सापेक्ष": "min_rh",
           "वाऱ्याचा वेग": "wind_kmph"}
NUM = r"\d+(?:\.\d+)?"

MIN_CHARS = 200   # a real bulletin has thousands of characters

def _plumber(path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages)

def _pdfium(path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(path)
    return "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))

def _pypdf(path):
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)

def _pymupdf(path):          # AGPL licence: fine locally, avoid shipping it in the repo/Lambda
    import fitz
    return "\n".join(p.get_text() for p in fitz.open(path))

BACKENDS = [("pypdfium2", _pdfium), ("pdfplumber", _plumber), ("pypdf", _pypdf), ("pymupdf", _pymupdf)]

def read_text(path, log=None):
    """PDF -> text. Tries several free libraries and keeps the first good result."""
    if not path.lower().endswith(".pdf"):
        return open(path, encoding="utf-8").read()
    best = ""
    for name, fn in BACKENDS:
        try:
            t = fn(path)
        except Exception as e:
            if log is not None: log.append(f"{name}: error {type(e).__name__}")
            continue
        if log is not None: log.append(f"{name}: {len(t.strip())} chars")
        if len(t.strip()) > len(best.strip()): best = t
        if len(t.strip()) >= MIN_CHARS: break
    return best

def resolve_days(day_numbers, base, lo, hi):
    """Turn day-of-month numbers into ISO dates inside [base+lo, base+hi]."""
    found = []
    for d in day_numbers:
        for off in range(lo, hi + 1):
            dt = base + timedelta(days=off)
            if dt.day == d and (not found or dt > found[-1]):
                found.append(dt); break
        else:
            return None
    return [x.strftime("%Y-%m-%d") for x in found]

def parse_bulletin(text):
    if len(text.strip()) < MIN_CHARS:
        return {"language": None, "district": None, "observed": None, "forecast": None,
                "needs_review": ["PDF se text nahi mila (0 chars): download kharab ho sakta hai, ya PDF scanned hai. check_pdf.py chalao"]}
    text = text.translate(DEV)                      # Marathi digits -> 0-9
    out = {"needs_review": []}
    lang = "en" if "District:" in text else "mr"
    out["language"] = lang
    if lang == "en":
        m = re.search(r"dated\s+(\d{2}\.\d{2}\.\d{4})", text)
        d = re.search(r"District:\s*([A-Za-z]+)", text)
    else:
        m = re.search(r"दि\.\s*(\d{2}\.\d{2}\.\d{4})", text)
        d = re.search(r"जिल्हा\s*:\s*(\S+)", text)
    out["district"] = d.group(1) if d else None
    if not m:
        out["needs_review"].append("bulletin ki tareekh nahi mili")
        return out
    base = datetime.strptime(m.group(1), "%d.%m.%Y")
    out["bulletin_date"] = base.strftime("%Y-%m-%d")

    # Date row: "08 09 ... 14 < Dates > 16 17 18 19 20"
    r = re.search(r"^\s*([\d ]+?)\s*<[^>\n]*>\s*([\d ]+?)\s*$", text, re.M)
    left = [int(x) for x in r.group(1).split()] if r else []
    right = [int(x) for x in r.group(2).split()] if r else []
    fc_dates = resolve_days(right, base, -1, 10) if right else None
    ob_dates = resolve_days(left, base, -14, 0) if left else None

    # Header date ranges (first = last week, second = forecast): only for cross-checking
    rng = re.findall(r"\((\d{2})[./](\d{2})[./](\d{4})\s*(?:to|ते)\s*(\d{2})[./](\d{2})[./](\d{4})\)", text)
    if len(rng) >= 2 and fc_dates:
        a = f"{rng[1][2]}-{rng[1][1]}-{rng[1][0]}"; b = f"{rng[1][5]}-{rng[1][4]}-{rng[1][3]}"
        if (a, b) != (fc_dates[0], fc_dates[-1]):
            out["needs_review"].append(f"header forecast range {a}..{b} date row ({fc_dates[0]}..{fc_dates[-1]}) se alag hai, date row use ki")

    rows = EN_ROWS if lang == "en" else MR_ROWS
    obs, fc = {}, {}
    for line in text.splitlines():
        clean = re.sub(r"\([^)]*\)", " ", line)
        for label, key in rows.items():
            i = clean.find(label)
            if i < 0 or (lang == "en" and not clean.strip().startswith(label)):
                continue
            before = [float(x) for x in re.findall(NUM, clean[:i])]
            after = [float(x) for x in re.findall(NUM, clean[i + len(label):])]
            if lang == "en" and len(after) == 12:
                before, after = after[:7], after[7:]
            if len(after) == 5 and len(before) in (0, 7):
                fc[key] = after
                if before: obs[key] = before
            elif after or before:
                out["needs_review"].append(f"{key}: values ki ginti ajeeb ({len(before)}+{len(after)})")
    if not fc:
        out["needs_review"].append("weather table nahi mila")
    if fc and not fc_dates:
        out["needs_review"].append("forecast ke din (date row) nahi mile")
    out["observed"] = {"dates": ob_dates, "values": obs} if obs else None
    out["forecast"] = {"dates": fc_dates, "values": fc}
    return out

if __name__ == "__main__":
    log = []
    result = parse_bulletin(read_text(sys.argv[1], log))
    print("extract:", "; ".join(log), file=sys.stderr)
    print(json.dumps(result, indent=2, ensure_ascii=False))

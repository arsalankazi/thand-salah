"""Parse an MPKV Rahuri agromet advisory bulletin (digital PDF or extracted text).

Usage:  python parse_bulletin.py bulletin.pdf     (needs: pip install pdfplumber)
        python parse_bulletin.py bulletin.txt
Weather numbers are read by code. Anything unexpected is listed in needs_review.
"""
import re, json, sys
from datetime import datetime, timedelta

ROWS = {
    "Rainfall": "rain_mm", "Max. Temp": "max_temp_c", "Min. Temp": "min_temp_c",
    "Cloud Cover": "cloud_cover", "Max. RH": "max_rh", "Min. RH": "min_rh",
    "Wind Speed": "wind_kmph",
}

def read_text(path):
    if path.lower().endswith(".pdf"):
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages)
    return open(path, encoding="utf-8").read()

def day_list(start, end):
    d0 = datetime.strptime(start, "%d.%m.%Y"); d1 = datetime.strptime(end, "%d.%m.%Y")
    return [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range((d1 - d0).days + 1)]

def parse_bulletin(text):
    out = {"needs_review": []}
    m = re.search(r"dated\s+(\d{2}\.\d{2}\.\d{4})", text)
    out["bulletin_date"] = m.group(1) if m else None
    m = re.search(r"District:\s*([A-Za-z]+)", text)
    out["district"] = m.group(1) if m else None
    # PDF text order can interleave the two header cells, so read ALL date ranges:
    # first = last week, second = forecast.
    ranges = re.findall(r"\((\d{2}\.\d{2}\.\d{4})\s*to\s*(\d{2}\.\d{2}\.\d{4})\)", text)
    if len(ranges) >= 2:
        f_from, f_to = ranges[1]
    else:
        f_from, f_to = None, None
        out["needs_review"].append("forecast ki tareekh nahi mili")
    out["forecast_from"], out["forecast_to"] = f_from, f_to

    weather = {}
    for line in text.splitlines():
        for label, key in ROWS.items():
            if line.strip().startswith(label):
                rest = re.sub(r"\([^)]*\)", "", line.strip()[len(label):])
                weather[key] = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", rest)]
    counts = {len(v) for v in weather.values()}
    out["last_week"], out["forecast"], out["forecast_dates"] = None, None, None

    if not weather:
        out["needs_review"].append("weather table nahi mila")
    elif counts == {5}:
        # Real layout seen on 23.11.2026: last-week columns are BLANK, the 5 numbers are the forecast.
        out["forecast"] = weather
    elif counts == {12}:
        out["last_week"] = {k: v[:7] for k, v in weather.items()}
        out["forecast"] = {k: v[7:] for k, v in weather.items()}
    else:
        out["needs_review"].append(f"values ki ginti {sorted(counts)} ajeeb hai, PDF kholke dekho")

    if out["forecast"] and f_from and f_to:
        days = day_list(f_from, f_to)
        n = len(next(iter(out["forecast"].values())))
        if len(days) == n:
            out["forecast_dates"] = days
        else:
            out["needs_review"].append(f"forecast window {len(days)} din ka hai par {n} numbers mile")
    return out

if __name__ == "__main__":
    print(json.dumps(parse_bulletin(read_text(sys.argv[1])), indent=2))

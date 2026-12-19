import json
import os
import re
import hashlib
import urllib.request
from datetime import datetime, timezone

BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")
PARSE_FUNCTION = os.environ.get("PARSE_FUNCTION", "thand-salah-parse")
REGION = os.environ.get("AWS_REGION", "ap-south-1")
AGROADD_URL = "https://mpkv.ac.in/Home/AgroAdd"

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ThandSalah/1.0)"}


def _fetch_url(url, timeout=25):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def extract_dhule_links(html):
    """Find Dhule row and return (english_url, marathi_url)."""
    rows = re.findall(r"<tr[^>]*>.*?</tr>", html, re.S | re.I)
    for row in rows:
        if not re.search(r"<td[^>]*>\s*Dhule\s*</td>", row, re.I):
            continue
        normalized = row.replace("\\", "/")
        found = re.findall(r"Uploads/Weather/(\d{8}_\d{6}_[0-9a-fA-F]+\.pdf)", normalized)
        if len(found) >= 2:
            en_file, mr_file = found[0], found[1]
            return (
                f"https://mpkv.ac.in/Uploads/Weather/{en_file}",
                f"https://mpkv.ac.in/Uploads/Weather/{mr_file}",
            )
    raise ValueError("Dhule row ke timestamped PDF links nahi mile")


def lambda_handler(event, context):
    import boto3  # lazy import: local dry test bina boto3 client ke chalta hai

    s3 = boto3.client("s3", region_name=REGION)
    lam = boto3.client("lambda", region_name=REGION)

    html = _fetch_url(AGROADD_URL, timeout=25).decode("utf-8", errors="ignore")
    en_url, mr_url = extract_dhule_links(html)

    results = []
    for lang, url, key in [
        ("en", en_url, "raw-pdfs/dhule_latest_en.pdf"),
        ("mr", mr_url, "raw-pdfs/dhule_latest_mr.pdf"),
    ]:
        data = _fetch_url(url, timeout=25)
        if data[:5] != b"%PDF-":
            raise ValueError(f"{lang} PDF header %PDF- nahi mila: {url}")

        s3.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=data,
            ContentType="application/pdf",
        )

        sha = hashlib.sha256(data).hexdigest()[:16]
        item = {
            "lang": lang,
            "source_url": url,
            "s3_key": key,
            "bytes": len(data),
            "sha256_prefix": sha,
        }

        # trigger parse Lambda for this specific file
        try:
            lam.invoke(
                FunctionName=PARSE_FUNCTION,
                InvocationType="Event",
                Payload=json.dumps({"key": key}).encode("utf-8"),
            )
        except Exception as e:
            item["parse_invoke_error"] = str(e)

        results.append(item)

    meta = {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "listing_page": AGROADD_URL,
        "files": results,
    }
    s3.put_object(
        Bucket=BUCKET,
        Key="raw-pdfs/latest_sources.json",
        Body=json.dumps(meta, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return {"status": "ingested", "files": results}


if __name__ == "__main__":
    # Local dry test (no AWS needed)
    html = _fetch_url(AGROADD_URL, timeout=25).decode("utf-8", errors="ignore")
    en_url, mr_url = extract_dhule_links(html)
    print("EN:", en_url)
    print("MR:", mr_url)
    for name, u in [("EN", en_url), ("MR", mr_url)]:
        d = _fetch_url(u, timeout=25)
        print(name, "bytes:", len(d), "header:", d[:5])
        assert d[:5] == b"%PDF-"
    print("LOCAL DRY TEST PASSED")
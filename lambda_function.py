import json
import os
import boto3
from parse_bulletin import parse_bulletin, read_text

s3 = boto3.client("s3")
BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")


def parse_one(key):
    base = os.path.basename(key)
    local_path = os.path.join("/tmp", base)

    obj = s3.get_object(Bucket=BUCKET, Key=key)
    body = obj["Body"].read()

    with open(local_path, "wb") as f:   # binary mode, warna PDF corrupt ho jati hai
        f.write(body)

    if body[:5] != b"%PDF-":
        result = {
            "language": None,
            "district": None,
            "observed": None,
            "forecast": None,
            "needs_review": ["PDF header %PDF- nahi mila, file corrupt ho sakti hai"],
        }
    else:
        text = read_text(local_path)
        result = parse_bulletin(text)

        # Save the extracted official bulletin text for grounded AI (Gemini) drafting.
        # This text is the ONLY grounding context the AI agent is allowed to use.
        if text and len(text.strip()) > 200:
            text_name = os.path.splitext(base)[0] + ".txt"
            text_key = f"parsed-text/{text_name}"
            s3.put_object(
                Bucket=BUCKET,
                Key=text_key,
                Body=text.encode("utf-8"),
                ContentType="text/plain; charset=utf-8",
            )
            result["text_key"] = text_key

    out_name = os.path.splitext(base)[0] + ".json"
    out_key = f"parsed-json/{out_name}"

    s3.put_object(
        Bucket=BUCKET,
        Key=out_key,
        Body=json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return {
        "source": key,
        "output": out_key,
        "text_output": result.get("text_key"),
        "needs_review": result.get("needs_review", []),
    }


def lambda_handler(event, context):
    if event and event.get("key"):
        keys = [event["key"]]
    else:
        resp = s3.list_objects_v2(Bucket=BUCKET, Prefix="raw-pdfs/")
        keys = [o["Key"] for o in resp.get("Contents", []) if o["Key"].lower().endswith(".pdf")]

    results = [parse_one(k) for k in keys]
    return {"processed": len(results), "results": results}
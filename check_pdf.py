"""Diagnose a downloaded bulletin PDF.   Usage: python check_pdf.py file.pdf
Tells you if the file is damaged (most common cause: it was saved as TEXT, not binary)
and writes <name>.repaired.pdf when the damage is the UTF-8 type."""
import sys, os, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_bulletin import BACKENDS

def report(path):
    for name, fn in BACKENDS:
        try:
            print(f"  {name:10s}: {len(fn(path).strip())} chars")
        except Exception as e:
            print(f"  {name:10s}: error {type(e).__name__}: {str(e)[:70]}")

path = sys.argv[1]
data = open(path, "rb").read()
print("size:", len(data), "bytes | sha256:", hashlib.sha256(data).hexdigest()[:16])
print("starts with %PDF-  :", data[:5] == b"%PDF-")
print("%%EOF near the end :", b"%%EOF" in data[-1024:])
print("extraction on the file as it is:"); report(path)
try:
    fixed = data.decode("utf-8").encode("latin-1")
except (UnicodeDecodeError, UnicodeEncodeError):
    fixed = None
if fixed and fixed[:5] == b"%PDF-" and b"%%EOF" in fixed[-1024:]:
    out = os.path.splitext(path)[0] + ".repaired.pdf"
    open(out, "wb").write(fixed)
    print(f"\nFILE WAS SAVED AS TEXT (UTF-8). Repaired copy: {out} ({len(fixed)} bytes)")
    print("extraction on the repaired copy:"); report(out)
    print("FIX THE DOWNLOAD CODE: use r.content and open(path, 'wb'), never r.text.")
else:
    print("\nNo UTF-8 damage pattern found. Re-download with:  curl -L -sS -o out.pdf URL")

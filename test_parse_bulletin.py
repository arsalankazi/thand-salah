"""Run:  python test_parse_bulletin.py   (no PDF needed, uses fixtures)"""
from parse_bulletin import parse_bulletin, read_text

mr = parse_bulletin(read_text("fixtures/dec_mr.txt"))
assert mr["language"] == "mr" and mr["district"] == "धुळे" and mr["bulletin_date"] == "2026-12-15"
assert mr["needs_review"] == []
assert mr["forecast"]["dates"] == ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]
assert mr["forecast"]["values"]["min_temp_c"] == [16, 14, 13, 14, 16]
assert mr["observed"]["values"]["min_temp_c"] == [12.7, 12.1, 11.5, 11.9, 11.7, 11.9, 11.3]

en = parse_bulletin(read_text("fixtures/dec_en.txt"))
assert en["forecast"]["dates"][0] == "2026-12-16"            # date row wins over the typo in the header
assert any("header forecast range" in x for x in en["needs_review"])

empty = parse_bulletin("\n")                                  # what a damaged PDF gives
assert empty["forecast"] is None and "text nahi mila" in empty["needs_review"][0]
print("all parser tests passed")

# Execution log

- Environment: bug
- Attempts: 1
- Exits: [1]
- Result: review required

## Attempt 1 · exit 1 · 8.54 s · attempt-01

### PRINT-01 · Apply a studio discount · failed
- Owner: studio
- Exception: AssertionError

#### choose · Add one Dune Light print to an empty basket.
- op-001 `open` Open page at test_offer.py:7 · passed
  - evidence `attempt-01/case-001/op-001-after.json`
- op-002 `click` Add one print at test_offer.py:8 · passed
  - evidence `attempt-01/case-001/op-002-after.json`

#### redeem · Apply the PAPER10 offer.
- op-003 `fill` Enter offer at test_offer.py:10 · passed
  - evidence `attempt-01/case-001/op-003-after.json`
- op-004 `click` Apply code at test_offer.py:11 · passed
  - evidence `attempt-01/case-001/op-004-after.json`

#### receipt · Verify the confirmation, $40.00 subtotal, $4.00 discount and $36.00 total.
- op-005 `check_text` Confirmation at test_offer.py:13 · passed
  - expected `10% discount applied` · actual `10% discount applied`
  - evidence `attempt-01/case-001/op-005-after.json`
- op-006 `check_text` Subtotal at test_offer.py:14 · passed
  - expected `$40.00` · actual `$40.00`
  - evidence `attempt-01/case-001/op-006-after.json`
- op-007 `check_text` Discount at test_offer.py:15 · passed
  - expected `$4.00` · actual `$4.00`
  - evidence `attempt-01/case-001/op-007-after.json`
- op-008 `check_text` Total at test_offer.py:16 · failed · AssertionError (assertion)
  - expected `$36.00` · actual `$40.00`
  - evidence `attempt-01/case-001/op-008-after.json`

## Case summary

- PRINT-01 · failed · failed · owner studio
  - receipt / op-008 · check_text at test_offer.py:16 · [evidence](attempt-01/case-001/op-008-after.json)

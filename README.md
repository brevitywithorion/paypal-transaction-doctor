# paypal-transaction-doctor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/aamirtechs/paypal-transaction-doctor/blob/main/LICENSE) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/aamirtechs/paypal-transaction-doctor/issues)

A zero-dependency Python CLI that audits a PayPal
activity download CSV offline. PayPal will happily
record a row whose gross and fee do not add up to its
net, the same transaction id twice, a refund larger
than the sale it references, a fee three times the
expected rate, a hold that never resolves, and a
withdrawal that takes the running balance below zero,
and nobody notices until the bookkeeper reconciles the
period months later and the numbers refuse to tie.
PayPal shows the activity as recorded. This tool audits
the file itself for the contradictions: money that does
not add up, duplicates, over refunds, fee outliers,
conversion rates that jump away from the other
conversions that day, and repeat chargebacks from one
counterparty.

It runs on your own machine, in CI, or inside a
reconciliation script, with no account, no API token
and no network. No buyer data leaves the machine, which
matters when the file carries every buyer name, email
address and amount the store took in a period.

Money is Decimal end to end, never float, so a one cent
difference is a real cent and not rounding noise.

## Browser demo

Try it in the browser, with the messy sample preloaded: <https://aamirtechs.github.io/paypal-transaction-doctor/>. The demo runs 100% in your browser, nothing is uploaded, and its report matches the CLI output.

## Install

Requires Python 3.9 or newer. No dependencies beyond
the standard library.

```bash
pip install paypal-transaction-doctor
```

Or run it straight from the source checkout:

```bash
python3 paypal_transaction_doctor.py examples/sample.csv --as-of 2026-12-20
```

## Input

The PayPal activity download CSV as PayPal delivers it,
one transaction per row. Both layouts PayPal has
shipped are read: the older Name, Type and Status
columns and the newer Description column. The delimiter
is auto-detected from the header (comma, tab, semicolon
or pipe), so a spreadsheet copy saved in another locale
works too. The required columns are `Gross` plus at
least one of `Net`, `Transaction ID`, `Date` or `Type`;
a file without them is rejected with exit 2. Optional
columns the checks use when present: `Date`, `Time`,
`Time Zone`, `Name`, `Type` or `Description`, `Status`,
`Currency`, `Gross`, `Fee`, `Net`, `From Email Address`,
`To Email Address`, `Transaction ID`,
`Reference Txn ID`, `Invoice Number`, `Balance` (the
running balance) and `Balance Impact` (Credit, Debit or
Memo in newer downloads, an amount in some copies).
Extra columns are ignored, so the full download works
as-is. An optional column that is absent entirely
switches its checks off instead of flagging every row.

Header matching is case-insensitive, and underscores,
hyphens and parentheses fold to spaces, so
`Transaction ID`, `transaction_id` and `Txn ID` all
match, and likewise `Reference Txn ID` and
`Reference Transaction ID`, `Invoice Number` and
`Invoice ID`.

Fee sign convention: PayPal writes the fee as a
negative amount on a sale (gross 100.00, fee -3.98, net
96.02, so gross plus fee equals net). Some spreadsheet
copies and older exports write the fee as a positive
amount (gross 100.00, fee 3.98, net 96.02, so gross
minus fee equals net). Both are accepted: on a row with
positive gross the expected net is gross minus the
absolute fee, and on a row with negative gross (a
refund or reversal) the fee is normally a credit, so
the expected net is gross plus the signed fee. A row
whose net matches neither reading within `--tolerance`
is flagged.

Amounts accept plain numbers, thousands commas, a
leading or trailing currency symbol or code, a trailing
minus, accounting parentheses, and the European decimal
comma form (1.234,56) that semicolon locale exports
produce. Dates accept ISO 8601 with or without a
timezone, PayPal's US activity form (slash dates read
month first, as PayPal US writes them), the separate
Date and Time columns combined, and a few common export
forms. The Time Zone column is read but not applied,
because the checks work at day level.

Future transaction dates are judged as of now by
default. `--as-of YYYY-MM-DD` pins the audit date, which
is how the bundled examples are run below so their
numbers never drift.

## Usage

```bash
# Audit an activity download (exit 1 if any error is found)
python3 paypal_transaction_doctor.py activity.csv

# CI gate: fail on warnings too
python3 paypal_transaction_doctor.py activity.csv --strict

# Allow five cents of drift before a net is flagged
python3 paypal_transaction_doctor.py activity.csv --tolerance 0.05

# Judge fees against a different schedule, for example 2.99% plus 0.49
python3 paypal_transaction_doctor.py activity.csv --fee-rate 0.0299 --fee-fixed 0.49

# Machine-readable findings for a fixing spreadsheet
python3 paypal_transaction_doctor.py activity.csv --format csv --out findings.csv
python3 paypal_transaction_doctor.py activity.csv --json

# Read from stdin
cat activity.csv | python3 paypal_transaction_doctor.py -
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `activity_file` | required | Activity download path, or `-` for stdin |
| `--format text\|json\|csv` | `text` | Report format; csv is one finding per row |
| `--json` | off | Shortcut for `--format json` |
| `--check` | off | CI gate: exit 1 when any error is found |
| `--strict` | off | Exit 1 on warnings as well as errors |
| `--fail-on error\|warning\|never` | `error` | Fail level; `--strict` and `--check` override it |
| `--tolerance AMOUNT` | `0.01` | Money difference allowed before a net, refund or balance mismatch is flagged |
| `--fee-rate FRACTION` | `0.0349` | Expected fee percentage as a fraction, for the fee outlier check |
| `--fee-fixed AMOUNT` | `0.49` | Expected fixed fee per sale, for the fee outlier check |
| `--fx-tolerance FRACTION` | `0.05` | Relative deviation from the day median conversion rate before a conversion is flagged |
| `--large-transfer AMOUNT` | `1000` | Withdrawal size at or above which an exactly round amount is flagged as an owner draw smell |
| `--stale-days N` | `21` | Age in days after which a pending or held row is called stale in its finding |
| `--as-of YYYY-MM-DD` | now | Judge future dates and pending age as of this date |
| `--verbose` | off | Show every finding, not just examples |
| `--max-examples N` | `5` | Example findings per check code in text mode |
| `--out FILE` | stdout | Write the report to a file |
| `--diff OLD.csv` | off | Compare against an older activity download by transaction id: rows added, removed, and changed in status or net |

Exit codes: 0 clean at the fail level, 1 findings at or
above the fail level, 2 file or usage error (missing
file, or no gross column, so the file is not an
activity download).

## Example

Real output from the bundled messy sample
(`examples/sample.csv`, 29 data rows, one of them
malformed, so 28 rows), first 45 lines:

```text
paypal-transaction-doctor 1.0.0
Rows: 28  Transactions: 26  Counterparties: 16  Currencies: 2
Audit date: 2026-12-20 00:00  Tolerance: 0.01  Expected fee: 3.49% plus 0.49
Health score: 50/100
Errors: 12  Warnings: 10
Gross in: 677.49  Fees: 35.90  Refunds: 60.00  Net: -3426.05
Fee share: 5.3% of gross in  Refund rate: 8.9% of gross in
Dates: 2026-11-10 to 2026-12-25
Currencies: USD x25, EUR x3
Note: headline totals add currencies as recorded; the per-currency table is the authoritative split.

Statuses:
  completed                26
  pending                  1
  denied                   1
Types:
  express checkout payment 12
  currency conversion      6
  website payment          3
  refund                   3
  chargeback               2
  payment received         1
  general withdrawal       1

Per-currency totals:
currency     rows        gross         fees          net
USD            25     -3087.51        35.90     -3126.05
EUR             3      -300.00         0.00      -300.00

Monthly summary:
month    currency     rows        gross         fees      refunds          net    fee %
2026-11  USD             2       135.00         5.69         0.00       129.31      4.2
2026-12  EUR             3         0.00         0.00         0.00      -300.00        -
2026-12  USD            22       530.49        29.30        60.00     -3266.45      5.5

Per-counterparty health table (riskiest first):
counterparty               rows        gross          net errors warnings score risk  
(no counterparty)             7     -3950.00     -3950.00      2        2    26 HIGH  
Petra Quinn                   1         0.00         0.00      2        0    20 HIGH  
Alice Baker                   2       200.00       192.04      1        1    13 MEDIUM
Bob Chen                      2        80.00        76.22      1        0    10 MEDIUM
Eve Foster                    2       -15.00       -15.00      1        0    10 MEDIUM
Judy King                     1        25.00        20.00      1        0    10 MEDIUM
Karl Lopez                    1        35.00        33.29      1        0    10 MEDIUM
Mallory Nash                  1        55.00        52.59      1        0    10 MEDIUM
```

Every finding then prints grouped by code, with the
transaction id or counterparty it belongs to and what
is wrong. The sample exits 1. Its 12 errors and 10
warnings cover nearly every check in the tool: a net
that does not follow from gross and fee, a duplicate
transaction id, an exact duplicate row under a
different id, a refund of 35.00 against a 20.00 sale, a
denied row carrying money, a missing transaction id, a
missing date, an unreadable gross and a missing net, a
future dated withdrawal that takes the running balance
to -3221.58, and a malformed row, plus warnings for a
fee of 8.00 on a 40.00 sale, a refund referencing a
sale outside the file, a refund with no reference at
all, a pending row 38 days old, a currency conversion
implying a USD/EUR rate of 1.3000 against a day median
of 1.1000, a sale with no invoice number while 12 of 13
sales carry one, a duplicated invoice number, two
chargebacks from one counterparty, a completed row
netting zero on a 0.49 fee, and the large round
withdrawal itself.

The other bundled examples:

* `examples/clean.csv`: 6 rows, 0 errors, 0 warnings,
  health 100/100, exit 0. Three sales, one full refund
  with its fee credit, a withdrawal, and one more sale,
  with a running balance that moves by each row net.
* `examples/warnings-only.csv`: 9 rows, 0 errors, 6
  warnings (a fee rate outlier, a refund with no
  original in the file, an on-hold sale, a sale missing
  an invoice number, repeat chargebacks from one
  counterparty, and a large round withdrawal), health
  87/100, exit 0 by default and exit 1 with `--strict`.

## What it checks

Errors:

* `net-mismatch`: gross and fee do not add up to net
  within `--tolerance`, under either fee sign
  convention (see Input). The row's own numbers
  disagree.
* `duplicate-transaction-id`: the same transaction id
  recorded again. Conversion legs sharing one id across
  two currencies are one conversion, not a duplicate.
* `duplicate-row`: an exact copy of an earlier row
  (same date, time, counterparty, type, status,
  currency, amounts, invoice and reference) under a
  different transaction id.
* `refund-exceeds-original`: refunds referencing one
  original sale total more than its gross, beyond
  `--tolerance`.
* `fee-exceeds-gross`: the fee on a sale is more than
  the gross, so the sale nets negative.
* `status-contradiction`: a denied, failed, canceled,
  expired, voided or removed row carrying a nonzero
  net, or a completed row with zero gross and a nonzero
  fee.
* `negative-balance`: the running balance is below zero
  after a row.
* `balance-mismatch`: the running balance in the
  dominant currency did not move by the row net, so a
  row is missing, duplicated or out of order. Newest
  first and oldest first downloads are both read, by
  the direction of the dated rows.
* `balance-impact-mismatch` (error form): a numeric
  Balance Impact amount that does not equal net.
* `missing-transaction-id`: a money row with no
  transaction id (a warning on a zero row).
* `self-reference`: the reference transaction id equals
  the row's own id.
* `future-date`: a transaction date after the audit
  date.
* `missing-date`, `invalid-date`: a row with no date,
  or a date that does not parse.
* `invalid-amount`, `missing-amount`: a gross, fee, net
  or balance that is not readable, or a row with no
  gross or no net.
* `malformed-row`: more or fewer cells than the header,
  the sign of a shifted column. The row is skipped and
  reported.

Warnings:

* `refund-no-original`, `reversal-no-original`,
  `chargeback-no-original`: the referenced original is
  not in this file. It may sit in an earlier download,
  but check the sale was not refunded twice.
* `refund-missing-reference`: a refund with no
  reference transaction id at all.
* `fee-rate-outlier`: the fee on a completed sale is
  well over the expected `--fee-rate` percentage plus
  `--fee-fixed` (by more than the larger of 1.00 and
  half the expected fee). Only the high side is
  flagged; a low or zero fee is usually a personal
  payment or a promotion.
* `unresolved-status`: pending, on hold, held,
  uncleared, processing or under review money, with its
  age at the audit date and a stale note past
  `--stale-days`.
* `reversed-transaction`: a reversed row, worth
  checking against a refund of the same sale.
* `fx-rate-outlier`: a currency conversion whose
  implied rate sits more than `--fx-tolerance` (default
  5 percent) away from the median rate for the same
  currency pair on the same day, across at least three
  conversions. Legs are paired by a shared reference id,
  or a shared transaction id across two currencies.
* `missing-invoice-number`: a completed sale with no
  invoice number, when at least half of the completed
  sales (and at least three sales) carry one.
* `duplicate-invoice-number`: one invoice number on
  sales under different transaction ids.
* `repeat-chargeback-counterparty`: two or more
  chargebacks or disputes from one counterparty,
  grouped with their total. A single chargeback is bad
  luck and is not flagged.
* `large-round-transfer`: a withdrawal or bank transfer
  at or above `--large-transfer` (default 1000) for an
  exactly round hundred, the shape of an unlabelled
  owner draw.
* `zero-net-completed`: a completed row grossing a
  nonzero amount and netting exactly zero on a nonzero
  fee.
* `balance-impact-mismatch` (warning form): Balance
  Impact says Credit on a negative net, Debit on a
  positive net, or Memo on a completed row whose net
  should have moved the balance.
* `missing-fee`, `missing-status`, `missing-type`,
  `missing-currency`, `invalid-currency`,
  `missing-counterparty`, `unknown-status`,
  `zero-amount-row`: data quality gaps that stop a row
  being matched, classified or placed in a period.

The summary also prints row, transaction, counterparty
and currency counts, gross in (positive gross on sales
only), fees net of refund fee credits, refunds, net,
fee share and refund rate as shares of gross in, the
date range, a currency mixing summary (counts plus a
per-currency gross, fees and net table; headline totals
add currencies as recorded and the per-currency table
is the authoritative split), status and type
breakdowns, a monthly summary per month and currency
(rows, gross, fees, refunds, net and fee share), a
per-counterparty health table ranked riskiest first
(risk score 10 per error and 3 per warning; HIGH at 20
or more, MEDIUM at 6 or more), and findings by code. In
JSON, money totals are exact two place strings, never
floats.

## Health score

```text
health = max(0, 100 - (100 * errors + 20 * warnings) // rows)
```

One error per row scores 0. A clean file scores 100.
The score is a triage number for comparing download
periods over time, not a grade.

## Judgment calls

* A refund whose original is not in the file is a
  warning, not an error, because the sale often sits in
  the previous download. Refunds larger than the
  original that is in the file are an error, because no
  neighbouring period explains them.
* Both fee sign conventions are accepted, because
  PayPal writes the fee negative and spreadsheet copies
  often write it positive. The reading is fixed by the
  gross sign, so a sale whose net is gross plus the fee
  still flags.
* The fee outlier check flags only the high side, and
  only completed sales. Cross border and conversion
  surcharges are real, so the allowance is generous
  (the larger of 1.00 and half the expected fee) and
  the expected schedule is two flags, because PayPal
  pricing varies by country and product.
* Currency mixing is summarised, not flagged. A PayPal
  account legitimately holds several currencies, so the
  per-currency and monthly tables split the money
  instead of calling the mix an error.
* The running balance is judged in the dominant
  currency only, on settled rows, because a conversion
  leg in another currency and a pending memo row do not
  move that balance by their net. The download direction
  (newest first or oldest first) is read from the dated
  rows.
* A missing invoice number is judged only when most
  sales carry one. A store that never uses invoice
  numbers gets no noise; a store that usually does gets
  the gaps named.
* Thresholds are strict: a net off by exactly the
  tolerance is not flagged, a conversion exactly at the
  fx tolerance is not flagged, and a withdrawal exactly
  at the large transfer size is flagged only when it is
  also exactly round. All thresholds are flags.
* Optional columns that are absent entirely switch
  their checks off: no invoice column means no invoice
  findings, and likewise for balance, status, currency
  and the rest.
* The audit date defaults to now, and `--as-of` pins
  it, so an old download can be re-audited later with
  the same answer.

## Development

```bash
python3 -m unittest discover -s tests
```

170 tests, zero dependencies. Examples live in
`examples/` and are covered by the test suite, so the
numbers in this README cannot drift silently.

## License

MIT. Copyright (c) 2026 Amir Hussain.

"""Tests for paypal_transaction_doctor."""

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import paypal_transaction_doctor as doctor

AS_OF = datetime(2026, 12, 20, tzinfo=timezone.utc)
EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")

HEADERS = [
    "Date", "Time", "Time Zone", "Name", "Type", "Status",
    "Currency", "Gross", "Fee", "Net", "From Email Address",
    "Transaction ID", "Reference Txn ID", "Invoice Number",
    "Balance", "Balance Impact",
]


def make_row(**overrides):
    row = {header: "" for header in HEADERS}
    row.update({
        "Date": "12/05/2026", "Time": "10:00:00",
        "Time Zone": "PST", "Name": "Alice Baker",
        "Type": "Express Checkout Payment",
        "Status": "Completed", "Currency": "USD",
        "Gross": "100.00", "Fee": "-3.98", "Net": "96.02",
        "From Email Address": "alice@example.com",
        "Transaction ID": "TXN1", "Invoice Number": "INV-1",
    })
    row.update(overrides)
    return row


def sale(txn="TXN1", gross="100.00", name="Alice Baker",
         date="12/05/2026", time="10:00:00", **extra):
    amount = Decimal(gross)
    fee = (amount * Decimal("0.0349")
           + Decimal("0.49")).quantize(Decimal("0.01"))
    row = make_row(**{
        "Date": date, "Time": time, "Name": name,
        "Gross": gross, "Fee": str(-fee),
        "Net": str(amount - fee), "Transaction ID": txn,
        "Invoice Number": "INV-" + txn,
        "From Email Address": (name.split() or ["buyer"])[0].lower()
        + "@example.com"})
    row.update(extra)
    return row


def refund(txn="TXNR1", gross="-100.00", reference="TXN1",
           name="Alice Baker", date="12/08/2026", **extra):
    amount = Decimal(gross)
    fee = (abs(amount) * Decimal("0.0349")
           + Decimal("0.49")).quantize(Decimal("0.01"))
    row = make_row(**{
        "Date": date, "Name": name, "Type": "Refund",
        "Gross": gross, "Fee": str(fee),
        "Net": str(amount + fee), "Transaction ID": txn,
        "Reference Txn ID": reference, "Invoice Number": ""})
    row.update(extra)
    return row


def make_text(rows, headers=None, delimiter=","):
    headers = headers or HEADERS
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter,
                        lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([row.get(header, "") for header in headers])
    return buffer.getvalue()


def audit_text(text, **opt_overrides):
    opts = doctor.default_opts()
    opts.update(opt_overrides)
    rows, findings = doctor.parse_activity_text(text, AS_OF)
    findings.extend(doctor.audit(rows, AS_OF, opts))
    summary = doctor.summarize(rows, findings)
    return rows, findings, summary


def audit_rows(rows, **opt_overrides):
    return audit_text(make_text(rows), **opt_overrides)


def codes(findings):
    return [item.code for item in findings]


class MoneyTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(doctor.parse_money("12.34"),
                         (Decimal("12.34"), True))

    def test_negative(self):
        self.assertEqual(doctor.parse_money("-12.34")[0],
                         Decimal("-12.34"))

    def test_thousands_commas(self):
        self.assertEqual(doctor.parse_money("1,234.56")[0],
                         Decimal("1234.56"))

    def test_currency_symbol_prefix(self):
        self.assertEqual(doctor.parse_money("$12.34")[0],
                         Decimal("12.34"))

    def test_currency_code_prefix(self):
        self.assertEqual(doctor.parse_money("USD 12.34")[0],
                         Decimal("12.34"))

    def test_currency_code_suffix(self):
        self.assertEqual(doctor.parse_money("12.34 USD")[0],
                         Decimal("12.34"))

    def test_accounting_parentheses(self):
        self.assertEqual(doctor.parse_money("(12.34)")[0],
                         Decimal("-12.34"))

    def test_trailing_minus(self):
        self.assertEqual(doctor.parse_money("12.34-")[0],
                         Decimal("-12.34"))

    def test_decimal_comma(self):
        self.assertEqual(doctor.parse_money("12,34")[0],
                         Decimal("12.34"))

    def test_european_thousands(self):
        self.assertEqual(doctor.parse_money("1.234,56")[0],
                         Decimal("1234.56"))

    def test_empty_is_missing_not_invalid(self):
        self.assertEqual(doctor.parse_money(""), (None, True))

    def test_invalid_text(self):
        self.assertEqual(doctor.parse_money("abc"), (None, False))

    def test_nan_is_invalid(self):
        self.assertEqual(doctor.parse_money("NaN"), (None, False))

    def test_infinity_is_invalid(self):
        self.assertEqual(doctor.parse_money("Infinity"),
                         (None, False))

    def test_plus_sign(self):
        self.assertEqual(doctor.parse_money("+12.34")[0],
                         Decimal("12.34"))

    def test_money_text_rounds_half_even(self):
        self.assertEqual(doctor.money_text(Decimal("1.005")),
                         "1.00")


class DateTests(unittest.TestCase):
    def test_iso_date(self):
        parsed = doctor.parse_timestamp("2026-12-05")
        self.assertEqual(parsed.strftime("%Y-%m-%d"), "2026-12-05")

    def test_us_slash_date_month_first(self):
        parsed = doctor.parse_timestamp("12/05/2026")
        self.assertEqual(parsed.strftime("%Y-%m-%d"), "2026-12-05")

    def test_day_first_when_month_impossible(self):
        parsed = doctor.parse_timestamp("25/12/2026")
        self.assertEqual(parsed.strftime("%Y-%m-%d"), "2026-12-25")

    def test_date_and_time_columns_combine(self):
        parsed, ok = doctor.parse_date_time("12/05/2026",
                                            "10:30:00")
        self.assertTrue(ok)
        self.assertEqual(parsed.strftime("%H:%M"), "10:30")

    def test_twelve_hour_time(self):
        parsed, ok = doctor.parse_date_time("12/05/2026",
                                            "02:30:00 PM")
        self.assertTrue(ok)
        self.assertEqual(parsed.hour, 14)

    def test_zone_abbreviation_dropped(self):
        parsed = doctor.parse_timestamp("2026-12-05 10:00:00 PST")
        self.assertEqual(parsed.hour, 10)

    def test_invalid_date(self):
        self.assertIsNone(doctor.parse_timestamp("not-a-date"))

    def test_empty_date(self):
        self.assertEqual(doctor.parse_date_time("", ""),
                         (None, True))

    def test_invalid_date_not_ok(self):
        self.assertEqual(doctor.parse_date_time("junk", ""),
                         (None, False))

    def test_future_date_flagged(self):
        _, findings, _ = audit_rows(
            [sale(date="12/25/2026")])
        self.assertIn("future-date", codes(findings))

    def test_as_of_day_not_future(self):
        _, findings, _ = audit_rows(
            [sale(date="12/20/2026")])
        self.assertNotIn("future-date", codes(findings))


class ParseTests(unittest.TestCase):
    def test_snake_case_headers(self):
        headers = [h.lower().replace(" ", "_") for h in HEADERS]
        rows, _, _ = audit_text(
            make_text([sale()], headers=HEADERS).replace(
                ",".join(HEADERS), ",".join(headers)))
        self.assertEqual(rows[0]["transaction_id"], "TXN1")

    def test_description_layout(self):
        text = ("Date,Description,Currency,Gross,Fee,Net,"
                "Transaction ID\n"
                "12/05/2026,Express Checkout Payment,USD,"
                "100.00,-3.98,96.02,TXN1\n")
        rows, findings, _ = audit_text(text)
        self.assertEqual(rows[0]["type"],
                         "Express Checkout Payment")
        self.assertEqual(findings, [])

    def test_alias_headers(self):
        text = ("Transaction Date,Name,Transaction Type,"
                "Payment Status,Currency Code,Gross Amount,"
                "Fee Amount,Net Amount,Txn ID,"
                "Reference Transaction ID,Invoice ID\n"
                "12/05/2026,Alice,Website Payment,Completed,"
                "USD,100.00,-3.98,96.02,TXN9,TXN0,INV-9\n")
        rows, _, _ = audit_text(text)
        self.assertEqual(rows[0]["transaction_id"], "TXN9")
        self.assertEqual(rows[0]["reference_id"], "TXN0")
        self.assertEqual(rows[0]["invoice"], "INV-9")

    def test_tab_delimiter(self):
        rows, findings, _ = audit_text(
            make_text([sale()], delimiter="\t"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(findings, [])

    def test_semicolon_delimiter(self):
        rows, _, _ = audit_text(
            make_text([sale()], delimiter=";"))
        self.assertEqual(rows[0]["gross"], Decimal("100.00"))

    def test_pipe_delimiter(self):
        rows, _, _ = audit_text(
            make_text([sale()], delimiter="|"))
        self.assertEqual(len(rows), 1)

    def test_bom_header(self):
        rows, _, _ = audit_text("\ufeff" + make_text([sale()]))
        self.assertEqual(len(rows), 1)

    def test_extra_columns_ignored(self):
        headers = HEADERS + ["Item Title", "Option 1 Name"]
        row = sale()
        row["Item Title"] = "Widget"
        rows, findings, _ = audit_text(
            make_text([row], headers=headers))
        self.assertEqual(findings, [])

    def test_missing_gross_column_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_activity_text("Date,Net\n12/05/2026,1\n",
                                       AS_OF)

    def test_gross_alone_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_activity_text("Gross,Other\n1,x\n", AS_OF)

    def test_empty_file_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_activity_text("", AS_OF)

    def test_malformed_row_reported_and_skipped(self):
        text = make_text([sale()]) + "12/06/2026,short\n"
        rows, findings, _ = audit_text(text)
        self.assertEqual(len(rows), 1)
        self.assertIn("malformed-row", codes(findings))

    def test_blank_rows_skipped(self):
        text = make_text([sale()]) + "\n\n"
        rows, findings, _ = audit_text(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(findings, [])

    def test_quoted_name_with_comma(self):
        rows, _, _ = audit_rows([sale(name="Baker, Alice")])
        self.assertEqual(rows[0]["name"], "Baker, Alice")

    def test_balance_impact_kind_parsed(self):
        rows, _, _ = audit_rows(
            [sale(**{"Balance Impact": "Credit"})])
        self.assertEqual(rows[0]["balance_impact_kind"], "credit")

    def test_balance_impact_amount_parsed(self):
        rows, _, _ = audit_rows(
            [sale(**{"Balance Impact": "96.02"})])
        self.assertEqual(rows[0]["balance_impact_amount"],
                         Decimal("96.02"))


class NetTests(unittest.TestCase):
    def test_negative_fee_convention(self):
        _, findings, _ = audit_rows([sale()])
        self.assertNotIn("net-mismatch", codes(findings))

    def test_positive_fee_convention(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="3.98")])
        self.assertNotIn("net-mismatch", codes(findings))

    def test_refund_fee_credit(self):
        _, findings, _ = audit_rows(
            [sale(), refund()])
        self.assertNotIn("net-mismatch", codes(findings))

    def test_refund_fee_charge(self):
        row = refund(Fee="-1.00", Net="-101.00")
        _, findings, _ = audit_rows([sale(), row])
        self.assertNotIn("net-mismatch", codes(findings))

    def test_net_mismatch_flagged(self):
        _, findings, _ = audit_rows([make_row(Net="90.00")])
        self.assertIn("net-mismatch", codes(findings))

    def test_fee_added_to_gross_flagged(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="3.98", Net="103.98")])
        self.assertIn("net-mismatch", codes(findings))

    def test_within_tolerance_quiet(self):
        _, findings, _ = audit_rows([make_row(Net="96.03")])
        self.assertNotIn("net-mismatch", codes(findings))

    def test_exactly_tolerance_quiet(self):
        _, findings, _ = audit_rows(
            [make_row(Net="96.03")],
            tolerance=Decimal("0.01"))
        self.assertNotIn("net-mismatch", codes(findings))

    def test_beyond_tolerance_flagged(self):
        _, findings, _ = audit_rows(
            [make_row(Net="96.04")],
            tolerance=Decimal("0.01"))
        self.assertIn("net-mismatch", codes(findings))

    def test_wider_tolerance_quiet(self):
        _, findings, _ = audit_rows(
            [make_row(Net="95.00")],
            tolerance=Decimal("2.00"))
        self.assertNotIn("net-mismatch", codes(findings))

    def test_missing_fee_warns_without_mismatch(self):
        _, findings, _ = audit_rows([make_row(Fee="")])
        self.assertIn("missing-fee", codes(findings))
        self.assertNotIn("net-mismatch", codes(findings))

    def test_missing_net_is_error(self):
        _, findings, _ = audit_rows([make_row(Net="")])
        self.assertIn("missing-amount", codes(findings))

    def test_invalid_gross_is_error(self):
        _, findings, _ = audit_rows([make_row(Gross="junk")])
        self.assertIn("invalid-amount", codes(findings))

    def test_missing_gross_is_error(self):
        _, findings, _ = audit_rows([make_row(Gross="")])
        self.assertIn("missing-amount", codes(findings))


class DuplicateTests(unittest.TestCase):
    def test_duplicate_transaction_id(self):
        _, findings, _ = audit_rows(
            [sale("TXN1"), sale("TXN1", gross="50.00",
                                time="11:00:00")])
        self.assertIn("duplicate-transaction-id", codes(findings))

    def test_exact_duplicate_different_id(self):
        _, findings, _ = audit_rows(
            [sale("TXN1"),
             sale("TXN2", **{"Invoice Number": "INV-TXN1"})])
        self.assertIn("duplicate-row", codes(findings))

    def test_same_amount_different_time_not_exact(self):
        _, findings, _ = audit_rows(
            [sale("TXN1"), sale("TXN2", time="11:00:00")])
        self.assertNotIn("duplicate-row", codes(findings))

    def test_same_id_exact_row_not_double_flagged(self):
        _, findings, _ = audit_rows([sale("TXN1"), sale("TXN1")])
        self.assertIn("duplicate-transaction-id", codes(findings))
        self.assertNotIn("duplicate-row", codes(findings))

    def test_missing_transaction_id_money_row_error(self):
        _, findings, _ = audit_rows(
            [sale(**{"Transaction ID": ""})])
        found = [f for f in findings
                 if f.code == "missing-transaction-id"]
        self.assertEqual(found[0].severity, "error")

    def test_missing_transaction_id_zero_row_warning(self):
        row = make_row(Gross="0.00", Fee="0.00", Net="0.00",
                       **{"Transaction ID": "",
                          "Balance Impact": "Memo"})
        _, findings, _ = audit_rows([row])
        found = [f for f in findings
                 if f.code == "missing-transaction-id"]
        self.assertEqual(found[0].severity, "warning")

    def test_self_reference(self):
        _, findings, _ = audit_rows(
            [sale(**{"Reference Txn ID": "TXN1"})])
        self.assertIn("self-reference", codes(findings))

    def test_unique_ids_quiet(self):
        _, findings, _ = audit_rows(
            [sale("TXN1"), sale("TXN2", gross="50.00",
                                time="11:00:00")])
        self.assertEqual(findings, [])


class RefundTests(unittest.TestCase):
    def test_full_refund_quiet(self):
        _, findings, _ = audit_rows([sale(), refund()])
        self.assertEqual(findings, [])

    def test_partial_refund_quiet(self):
        _, findings, _ = audit_rows(
            [sale(), refund(gross="-40.00")])
        self.assertNotIn("refund-exceeds-original",
                         codes(findings))

    def test_refund_exceeds_original(self):
        _, findings, _ = audit_rows(
            [sale(), refund(gross="-120.00")])
        self.assertIn("refund-exceeds-original", codes(findings))

    def test_two_partials_sum_over_original(self):
        _, findings, _ = audit_rows([
            sale(), refund("TXNR1", gross="-60.00"),
            refund("TXNR2", gross="-60.00",
                   date="12/09/2026")])
        self.assertIn("refund-exceeds-original", codes(findings))

    def test_refund_no_original_warns(self):
        _, findings, _ = audit_rows(
            [refund(reference="TXNOLD")])
        found = [f for f in findings
                 if f.code == "refund-no-original"]
        self.assertEqual(found[0].severity, "warning")

    def test_refund_missing_reference(self):
        _, findings, _ = audit_rows([refund(reference="")])
        self.assertIn("refund-missing-reference", codes(findings))

    def test_refund_exceeds_within_tolerance_quiet(self):
        _, findings, _ = audit_rows(
            [sale(), refund(gross="-100.01")])
        self.assertNotIn("refund-exceeds-original",
                         codes(findings))

    def test_reversal_no_original(self):
        row = make_row(Type="Reversal", Status="Reversed",
                       Gross="-100.00", Fee="3.98", Net="-96.02",
                       **{"Reference Txn ID": "TXNOLD",
                          "Invoice Number": ""})
        _, findings, _ = audit_rows([row])
        self.assertIn("reversal-no-original", codes(findings))

    def test_chargeback_no_original(self):
        row = make_row(Type="Chargeback", Gross="-100.00",
                       Fee="0.00", Net="-100.00",
                       **{"Reference Txn ID": "TXNOLD",
                          "Invoice Number": ""})
        _, findings, _ = audit_rows([row])
        self.assertIn("chargeback-no-original", codes(findings))

    def test_refund_to_known_original_no_warning(self):
        _, findings, _ = audit_rows([sale(), refund()])
        self.assertNotIn("refund-no-original", codes(findings))


class FeeTests(unittest.TestCase):
    def test_expected_fee_quiet(self):
        _, findings, _ = audit_rows([sale()])
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_high_fee_flagged(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="-10.00", Net="90.00")])
        self.assertIn("fee-rate-outlier", codes(findings))

    def test_moderately_high_fee_quiet(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="-5.00", Net="95.00")])
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_zero_fee_quiet(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="0.00", Net="100.00")])
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_custom_fee_rate_quiet(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="-6.00", Net="94.00")],
            fee_rate=Decimal("0.10"), fee_fixed=Decimal("0"))
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_custom_fee_fixed_flagged(self):
        _, findings, _ = audit_rows(
            [make_row(Fee="-6.00", Net="94.00")],
            fee_rate=Decimal("0"), fee_fixed=Decimal("0.49"))
        self.assertIn("fee-rate-outlier", codes(findings))

    def test_pending_sale_fee_not_judged(self):
        _, findings, _ = audit_rows(
            [make_row(Status="Pending", Fee="-10.00",
                      Net="90.00")])
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_refund_fee_not_judged(self):
        _, findings, _ = audit_rows(
            [sale(), refund(Fee="10.00", Net="-90.00")])
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_fee_exceeds_gross_error(self):
        row = make_row(Gross="10.00", Fee="-12.00", Net="-2.00")
        _, findings, _ = audit_rows([row])
        self.assertIn("fee-exceeds-gross", codes(findings))
        self.assertNotIn("fee-rate-outlier", codes(findings))

    def test_fee_equals_gross_not_exceeds(self):
        row = make_row(Gross="10.00", Fee="-10.00", Net="0.00")
        _, findings, _ = audit_rows([row])
        self.assertNotIn("fee-exceeds-gross", codes(findings))


class StatusTests(unittest.TestCase):
    def test_pending_unresolved(self):
        _, findings, _ = audit_rows([sale(Status="Pending")])
        self.assertIn("unresolved-status", codes(findings))

    def test_on_hold_unresolved(self):
        _, findings, _ = audit_rows([sale(Status="On Hold")])
        self.assertIn("unresolved-status", codes(findings))

    def test_stale_pending_message(self):
        _, findings, _ = audit_rows(
            [sale(Status="Pending", date="11/01/2026")])
        found = [f for f in findings
                 if f.code == "unresolved-status"]
        self.assertIn("stale", found[0].message)

    def test_recent_pending_not_stale(self):
        _, findings, _ = audit_rows(
            [sale(Status="Pending", date="12/18/2026")])
        found = [f for f in findings
                 if f.code == "unresolved-status"]
        self.assertNotIn("stale", found[0].message)

    def test_reversed_warns(self):
        row = make_row(Status="Reversed", Gross="-100.00",
                       Fee="3.98", Net="-96.02",
                       **{"Invoice Number": ""})
        _, findings, _ = audit_rows([row])
        self.assertIn("reversed-transaction", codes(findings))

    def test_denied_with_money_contradiction(self):
        _, findings, _ = audit_rows([sale(Status="Denied")])
        self.assertIn("status-contradiction", codes(findings))

    def test_denied_zero_net_quiet(self):
        row = make_row(Status="Denied", Gross="55.00",
                       Fee="-55.00", Net="0.00")
        _, findings, _ = audit_rows([row])
        self.assertNotIn("status-contradiction", codes(findings))

    def test_completed_zero_gross_nonzero_fee(self):
        row = make_row(Gross="0.00", Fee="-0.49", Net="-0.49")
        _, findings, _ = audit_rows([row])
        self.assertIn("status-contradiction", codes(findings))

    def test_completed_zero_net_nonzero_fee_warns(self):
        row = make_row(Gross="0.49", Fee="-0.49", Net="0.00")
        _, findings, _ = audit_rows([row])
        self.assertIn("zero-net-completed", codes(findings))

    def test_unknown_status(self):
        _, findings, _ = audit_rows([sale(Status="Banana")])
        self.assertIn("unknown-status", codes(findings))

    def test_missing_status(self):
        _, findings, _ = audit_rows([sale(Status="")])
        self.assertIn("missing-status", codes(findings))

    def test_missing_type(self):
        _, findings, _ = audit_rows([sale(Type="")])
        self.assertIn("missing-type", codes(findings))

    def test_missing_currency(self):
        _, findings, _ = audit_rows([sale(Currency="")])
        self.assertIn("missing-currency", codes(findings))

    def test_invalid_currency(self):
        _, findings, _ = audit_rows([sale(Currency="US")])
        self.assertIn("invalid-currency", codes(findings))

    def test_missing_counterparty(self):
        _, findings, _ = audit_rows(
            [sale(name="", **{"From Email Address": ""})])
        self.assertIn("missing-counterparty", codes(findings))

    def test_zero_amount_row(self):
        row = make_row(Gross="0.00", Fee="0.00", Net="0.00")
        _, findings, _ = audit_rows([row])
        self.assertIn("zero-amount-row", codes(findings))

    def test_memo_zero_row_quiet(self):
        row = make_row(Gross="0.00", Fee="0.00", Net="0.00",
                       **{"Balance Impact": "Memo"})
        _, findings, _ = audit_rows([row])
        self.assertNotIn("zero-amount-row", codes(findings))

    def test_missing_date_error(self):
        _, findings, _ = audit_rows([sale(date="")])
        self.assertIn("missing-date", codes(findings))

    def test_invalid_date_error(self):
        _, findings, _ = audit_rows([sale(date="junk")])
        self.assertIn("invalid-date", codes(findings))


def conversion_pair(key, usd_amount, date="12/15/2026",
                    start=1):
    eur = make_row(
        Date=date, Name="", Type="Currency Conversion",
        Currency="EUR", Gross="-100.00", Fee="0.00",
        Net="-100.00", **{
            "From Email Address": "",
            "Transaction ID": "TXNFX%d" % start,
            "Reference Txn ID": key, "Invoice Number": ""})
    usd = make_row(
        Date=date, Name="", Type="Currency Conversion",
        Currency="USD", Gross=usd_amount, Fee="0.00",
        Net=usd_amount, **{
            "From Email Address": "",
            "Transaction ID": "TXNFX%d" % (start + 1),
            "Reference Txn ID": key, "Invoice Number": ""})
    return [eur, usd]


class FxTests(unittest.TestCase):
    def test_outlier_rate_flagged(self):
        rows = (conversion_pair("FX-A", "110.00", start=1)
                + conversion_pair("FX-B", "110.00", start=3)
                + conversion_pair("FX-C", "130.00", start=5))
        _, findings, _ = audit_rows(rows)
        self.assertIn("fx-rate-outlier", codes(findings))

    def test_same_rates_quiet(self):
        rows = (conversion_pair("FX-A", "110.00", start=1)
                + conversion_pair("FX-B", "110.00", start=3)
                + conversion_pair("FX-C", "111.00", start=5))
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("fx-rate-outlier", codes(findings))

    def test_two_conversions_not_judged(self):
        rows = (conversion_pair("FX-A", "110.00", start=1)
                + conversion_pair("FX-B", "130.00", start=3))
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("fx-rate-outlier", codes(findings))

    def test_wider_fx_tolerance_quiet(self):
        rows = (conversion_pair("FX-A", "110.00", start=1)
                + conversion_pair("FX-B", "110.00", start=3)
                + conversion_pair("FX-C", "130.00", start=5))
        _, findings, _ = audit_rows(
            rows, fx_tolerance=Decimal("0.50"))
        self.assertNotIn("fx-rate-outlier", codes(findings))

    def test_different_days_not_compared(self):
        rows = (conversion_pair("FX-A", "110.00",
                                date="12/13/2026", start=1)
                + conversion_pair("FX-B", "110.00",
                                  date="12/14/2026", start=3)
                + conversion_pair("FX-C", "130.00",
                                  date="12/15/2026", start=5))
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("fx-rate-outlier", codes(findings))

    def test_shared_id_conversion_legs_not_duplicate(self):
        rows = conversion_pair("FX-A", "110.00", start=1)
        rows[1]["Transaction ID"] = rows[0]["Transaction ID"]
        rows[0]["Reference Txn ID"] = ""
        rows[1]["Reference Txn ID"] = ""
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("duplicate-transaction-id",
                         codes(findings))

    def test_unpaired_leg_quiet(self):
        rows = conversion_pair("FX-A", "110.00", start=1)[:1]
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("fx-rate-outlier", codes(findings))


class BalanceTests(unittest.TestCase):
    def test_consistent_balance_quiet(self):
        rows = [sale("TXN1", Balance="96.02"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     Balance="143.78")]
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("balance-mismatch", codes(findings))

    def test_balance_mismatch_flagged(self):
        rows = [sale("TXN1", Balance="96.02"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     Balance="200.00")]
        _, findings, _ = audit_rows(rows)
        self.assertIn("balance-mismatch", codes(findings))

    def test_newest_first_balance_quiet(self):
        rows = [sale("TXN2", gross="50.00", date="12/06/2026",
                     Balance="143.78"),
                sale("TXN1", date="12/05/2026",
                     Balance="96.02")]
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("balance-mismatch", codes(findings))

    def test_negative_balance_error(self):
        _, findings, _ = audit_rows([sale(Balance="-5.00")])
        self.assertIn("negative-balance", codes(findings))

    def test_positive_balance_quiet(self):
        _, findings, _ = audit_rows([sale(Balance="96.02")])
        self.assertNotIn("negative-balance", codes(findings))

    def test_impact_credit_negative_net(self):
        row = refund(reference="TXNOLD",
                     **{"Balance Impact": "Credit"})
        _, findings, _ = audit_rows([row])
        self.assertIn("balance-impact-mismatch", codes(findings))

    def test_impact_debit_positive_net(self):
        _, findings, _ = audit_rows(
            [sale(**{"Balance Impact": "Debit"})])
        self.assertIn("balance-impact-mismatch", codes(findings))

    def test_impact_memo_completed_money(self):
        _, findings, _ = audit_rows(
            [sale(**{"Balance Impact": "Memo"})])
        self.assertIn("balance-impact-mismatch", codes(findings))

    def test_impact_amount_mismatch(self):
        _, findings, _ = audit_rows(
            [sale(**{"Balance Impact": "50.00"})])
        self.assertIn("balance-impact-mismatch", codes(findings))

    def test_impact_amount_match_quiet(self):
        _, findings, _ = audit_rows(
            [sale(**{"Balance Impact": "96.02"})])
        self.assertEqual(findings, [])

    def test_pending_row_balance_not_judged(self):
        rows = [sale("TXN1", Balance="96.02"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     Status="Pending", Balance="96.02"),
                sale("TXN3", gross="20.00", time="12:00:00",
                     Balance="114.83")]
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("balance-mismatch", codes(findings))


class InvoiceChargebackTransferTests(unittest.TestCase):
    def three_sales(self):
        return [sale("TXN1"),
                sale("TXN2", gross="50.00", time="11:00:00"),
                sale("TXN3", gross="20.00", time="12:00:00",
                     **{"Invoice Number": ""})]

    def test_missing_invoice_when_most_have_one(self):
        _, findings, _ = audit_rows(self.three_sales())
        self.assertIn("missing-invoice-number", codes(findings))

    def test_missing_invoice_minority_quiet(self):
        rows = self.three_sales()
        rows[1]["Invoice Number"] = ""
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("missing-invoice-number",
                         codes(findings))

    def test_missing_invoice_few_sales_quiet(self):
        rows = [sale("TXN1"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     **{"Invoice Number": ""})]
        _, findings, _ = audit_rows(rows)
        self.assertNotIn("missing-invoice-number",
                         codes(findings))

    def test_duplicate_invoice_number(self):
        rows = [sale("TXN1"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     **{"Invoice Number": "INV-TXN1"})]
        _, findings, _ = audit_rows(rows)
        self.assertIn("duplicate-invoice-number", codes(findings))

    def chargeback(self, txn, name="Grace Hill",
                   gross="-25.00", date="12/09/2026"):
        return make_row(
            Date=date, Name=name, Type="Chargeback",
            Gross=gross, Fee="0.00", Net=gross,
            **{"Transaction ID": txn,
               "Reference Txn ID": "TXN1",
               "Invoice Number": ""})

    def test_single_chargeback_no_repeat_warning(self):
        _, findings, _ = audit_rows(
            [sale(), self.chargeback("TXNC1")])
        self.assertNotIn("repeat-chargeback-counterparty",
                         codes(findings))

    def test_repeat_chargeback_same_counterparty(self):
        _, findings, _ = audit_rows([
            sale(), self.chargeback("TXNC1"),
            self.chargeback("TXNC2", gross="-30.00",
                            date="12/10/2026")])
        self.assertIn("repeat-chargeback-counterparty",
                      codes(findings))

    def test_chargebacks_different_counterparties_quiet(self):
        _, findings, _ = audit_rows([
            sale(), self.chargeback("TXNC1"),
            self.chargeback("TXNC2", name="Other Person",
                            gross="-30.00", date="12/10/2026")])
        self.assertNotIn("repeat-chargeback-counterparty",
                         codes(findings))

    def withdrawal(self, gross="-1000.00"):
        return make_row(
            Name="", Type="General Withdrawal", Gross=gross,
            Fee="0.00", Net=gross,
            **{"From Email Address": "",
               "Transaction ID": "TXNW1",
               "Invoice Number": ""})

    def test_large_round_withdrawal_flagged(self):
        _, findings, _ = audit_rows([self.withdrawal()])
        self.assertIn("large-round-transfer", codes(findings))

    def test_large_nonround_withdrawal_quiet(self):
        _, findings, _ = audit_rows(
            [self.withdrawal("-1234.56")])
        self.assertNotIn("large-round-transfer", codes(findings))

    def test_small_round_withdrawal_quiet(self):
        _, findings, _ = audit_rows([self.withdrawal("-500.00")])
        self.assertNotIn("large-round-transfer", codes(findings))

    def test_large_round_payment_sent_quiet(self):
        row = make_row(
            Type="Payment Sent", Gross="-2000.00", Fee="0.00",
            Net="-2000.00", **{"Invoice Number": ""})
        _, findings, _ = audit_rows([row])
        self.assertNotIn("large-round-transfer", codes(findings))

    def test_custom_large_transfer_threshold(self):
        _, findings, _ = audit_rows(
            [self.withdrawal("-500.00")],
            large_transfer=Decimal("500"))
        self.assertIn("large-round-transfer", codes(findings))


class SummaryTests(unittest.TestCase):
    def test_counts(self):
        _, _, summary = audit_rows(
            [sale("TXN1"),
             sale("TXN2", gross="50.00", time="11:00:00")])
        self.assertEqual(summary["rows"], 2)
        self.assertEqual(summary["transactions"], 2)
        self.assertEqual(summary["counterparties"], 1)

    def test_gross_in_sales_only(self):
        rows = [sale(), refund(gross="-40.00")]
        _, _, summary = audit_rows(rows)
        self.assertEqual(summary["gross_in"], "100.00")

    def test_fees_net_of_refund_credit(self):
        _, _, summary = audit_rows([sale(), refund()])
        self.assertEqual(summary["fees"], "0.00")

    def test_refunds_total(self):
        _, _, summary = audit_rows(
            [sale(), refund(gross="-40.00")])
        self.assertEqual(summary["refunds"], "40.00")

    def test_monthly_two_months(self):
        rows = [sale("TXN1", date="11/05/2026"),
                sale("TXN2", gross="50.00", date="12/05/2026")]
        _, _, summary = audit_rows(rows)
        self.assertEqual(
            [entry["month"] for entry in summary["monthly"]],
            ["2026-11", "2026-12"])

    def test_monthly_fee_share(self):
        _, _, summary = audit_rows([sale()])
        self.assertEqual(
            summary["monthly"][0]["fee_share_percent"], 4.0)

    def test_per_currency_split(self):
        rows = [sale("TXN1"),
                sale("TXN2", gross="50.00", time="11:00:00",
                     Currency="EUR")]
        _, _, summary = audit_rows(rows)
        self.assertEqual(summary["currencies"], 2)
        self.assertEqual(len(summary["per_currency"]), 2)

    def test_health_score_formula(self):
        _, _, summary = audit_rows([make_row(Net="90.00")])
        self.assertEqual(summary["health_score"], 0)

    def test_clean_health_100(self):
        _, _, summary = audit_rows([sale()])
        self.assertEqual(summary["health_score"], 100)

    def test_date_range(self):
        rows = [sale("TXN1", date="12/01/2026"),
                sale("TXN2", gross="50.00", date="12/09/2026")]
        _, _, summary = audit_rows(rows)
        self.assertEqual(summary["date_from"], "2026-12-01")
        self.assertEqual(summary["date_to"], "2026-12-09")

    def test_findings_by_code(self):
        _, _, summary = audit_rows([make_row(Net="90.00")])
        self.assertEqual(
            summary["findings_by_code"]["net-mismatch"], 1)

    def test_counterparty_risk(self):
        _, _, summary = audit_rows([make_row(Net="90.00")])
        entry = summary["per_counterparty"][0]
        self.assertEqual(entry["score"], 10)
        self.assertEqual(entry["risk"], "MEDIUM")

    def test_status_and_type_counts(self):
        _, _, summary = audit_rows([sale()])
        self.assertEqual(summary["status_counts"]["completed"], 1)
        self.assertEqual(
            summary["type_counts"]["express checkout payment"], 1)


def run_cli(argv, stdin_text=None):
    stdout = io.StringIO()
    stderr = io.StringIO()
    old_stdin = sys.stdin
    if stdin_text is not None:
        sys.stdin = io.StringIO(stdin_text)
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = doctor.main(argv)
    finally:
        sys.stdin = old_stdin
    return code, stdout.getvalue(), stderr.getvalue()


class CliTests(unittest.TestCase):
    def sample(self, name):
        return os.path.join(EXAMPLES, name)

    def test_clean_exit_zero(self):
        code, out, _ = run_cli(
            [self.sample("clean.csv"), "--as-of", "2026-12-20"])
        self.assertEqual(code, 0)
        self.assertIn("Health score: 100/100", out)

    def test_messy_exit_one(self):
        code, _, _ = run_cli(
            [self.sample("sample.csv"), "--as-of", "2026-12-20"])
        self.assertEqual(code, 1)

    def test_warnings_only_default_exit_zero(self):
        code, _, _ = run_cli(
            [self.sample("warnings-only.csv"),
             "--as-of", "2026-12-20"])
        self.assertEqual(code, 0)

    def test_warnings_only_strict_exit_one(self):
        code, _, _ = run_cli(
            [self.sample("warnings-only.csv"),
             "--as-of", "2026-12-20", "--strict"])
        self.assertEqual(code, 1)

    def test_check_flag(self):
        code, _, _ = run_cli(
            [self.sample("sample.csv"), "--as-of", "2026-12-20",
             "--check"])
        self.assertEqual(code, 1)

    def test_fail_on_never(self):
        code, _, _ = run_cli(
            [self.sample("sample.csv"), "--as-of", "2026-12-20",
             "--fail-on", "never"])
        self.assertEqual(code, 0)

    def test_fail_on_warning(self):
        code, _, _ = run_cli(
            [self.sample("warnings-only.csv"),
             "--as-of", "2026-12-20", "--fail-on", "warning"])
        self.assertEqual(code, 1)

    def test_json_output(self):
        code, out, _ = run_cli(
            [self.sample("clean.csv"), "--as-of", "2026-12-20",
             "--json"])
        report = json.loads(out)
        self.assertEqual(report["tool"],
                         "paypal-transaction-doctor")
        self.assertEqual(report["summary"]["health_score"], 100)
        self.assertEqual(code, 0)

    def test_csv_format(self):
        _, out, _ = run_cli(
            [self.sample("sample.csv"), "--as-of", "2026-12-20",
             "--format", "csv"])
        self.assertTrue(out.startswith(
            "subject,code,severity,message,line"))
        self.assertIn("net-mismatch", out)

    def test_missing_file_exit_two(self):
        code, _, err = run_cli(["/nonexistent/activity.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_bad_as_of_exit_two(self):
        code, _, _ = run_cli(
            [self.sample("clean.csv"), "--as-of", "junk"])
        self.assertEqual(code, 2)

    def test_negative_tolerance_exit_two(self):
        code, _, _ = run_cli(
            [self.sample("clean.csv"), "--tolerance", "-1"])
        self.assertEqual(code, 2)

    def test_fee_rate_over_one_exit_two(self):
        code, _, _ = run_cli(
            [self.sample("clean.csv"), "--fee-rate", "2"])
        self.assertEqual(code, 2)

    def test_stdin(self):
        with open(self.sample("clean.csv")) as handle:
            text = handle.read()
        code, out, _ = run_cli(
            ["-", "--as-of", "2026-12-20"], stdin_text=text)
        self.assertEqual(code, 0)
        self.assertIn("Rows: 6", out)

    def test_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "report.txt")
            code, out, _ = run_cli(
                [self.sample("clean.csv"),
                 "--as-of", "2026-12-20", "--out", target])
            self.assertEqual(code, 0)
            self.assertEqual(out, "")
            with open(target) as handle:
                self.assertIn("Health score: 100/100",
                              handle.read())

    def test_max_examples_truncates(self):
        rows = [sale("TXN%d" % i, Status="Pending",
                     time="1%d:00:00" % i) for i in range(7)]
        _, findings, summary = audit_rows(rows)
        opts = doctor.default_opts()
        opts["max_examples"] = 2
        text = doctor.render_text(summary, findings, opts, AS_OF)
        self.assertIn("and 5 more", text)

    def test_verbose_shows_all(self):
        rows = [sale("TXN%d" % i, Status="Pending",
                     time="1%d:00:00" % i) for i in range(7)]
        _, findings, summary = audit_rows(rows)
        opts = doctor.default_opts()
        opts["verbose"] = True
        text = doctor.render_text(summary, findings, opts, AS_OF)
        self.assertNotIn("more (use --verbose)", text)


class SampleTests(unittest.TestCase):
    def audit_sample(self, name):
        rows, findings = doctor.parse_activity(
            os.path.join(EXAMPLES, name), AS_OF)
        findings.extend(
            doctor.audit(rows, AS_OF, doctor.default_opts()))
        return rows, findings, doctor.summarize(rows, findings)

    def test_clean_sample(self):
        rows, findings, summary = self.audit_sample("clean.csv")
        self.assertEqual(len(rows), 6)
        self.assertEqual(findings, [])
        self.assertEqual(summary["health_score"], 100)

    def test_warnings_only_sample(self):
        _, findings, summary = self.audit_sample(
            "warnings-only.csv")
        self.assertEqual(summary["rows"], 9)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["warnings"], 6)
        self.assertEqual(summary["health_score"], 87)

    def test_messy_sample_counts(self):
        _, _, summary = self.audit_sample("sample.csv")
        self.assertEqual(summary["rows"], 28)
        self.assertEqual(summary["errors"], 12)
        self.assertEqual(summary["warnings"], 10)
        self.assertEqual(summary["health_score"], 50)

    def test_messy_sample_covers_core_checks(self):
        _, findings, _ = self.audit_sample("sample.csv")
        found = set(codes(findings))
        for code in ("net-mismatch", "duplicate-transaction-id",
                     "duplicate-row", "refund-no-original",
                     "refund-exceeds-original",
                     "fee-rate-outlier", "unresolved-status",
                     "fx-rate-outlier", "negative-balance",
                     "missing-invoice-number",
                     "repeat-chargeback-counterparty",
                     "large-round-transfer", "future-date",
                     "missing-transaction-id", "missing-date",
                     "malformed-row"):
            self.assertIn(code, found)

    def test_messy_sample_monthly(self):
        _, _, summary = self.audit_sample("sample.csv")
        months = {(entry["month"], entry["currency"])
                  for entry in summary["monthly"]}
        self.assertIn(("2026-11", "USD"), months)
        self.assertIn(("2026-12", "EUR"), months)

    def test_clean_sample_totals(self):
        _, _, summary = self.audit_sample("clean.csv")
        self.assertEqual(summary["gross_in"], "245.00")
        self.assertEqual(summary["net_total"], "115.67")


class DiffModeTests(unittest.TestCase):
    def write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8",
            newline="")
        handle.write(text)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def run_diff(self, old_rows, new_rows, *args):
        old = self.write(make_text(old_rows))
        new = self.write(make_text(new_rows))
        return run_cli([new, "--diff", old, "--as-of",
                        "2026-12-20"] + list(args))

    OLD = [
        sale("TXN1"),
        sale("TXN2", gross="50.00", name="Bob Chen"),
        sale("TXN3", gross="20.00", name="Carol Diaz"),
        sale("TXN4", gross="70.00", name="Dan Evans"),
    ]
    NEW = [
        sale("TXN1"),
        sale("TXN2", gross="50.00", name="Bob Chen",
             Status="Pending"),
        sale("TXN3", gross="25.00", name="Carol Diaz"),
        sale("TXN5", gross="30.00", name="Eve Foster"),
    ]

    def diff_json(self, old_rows, new_rows):
        _code, out, _err = self.run_diff(old_rows, new_rows,
                                         "--format", "json")
        return json.loads(out)["diff"]

    def test_added_removed_changed_unchanged(self):
        diff = self.diff_json(self.OLD, self.NEW)
        self.assertEqual([r["transaction_id"]
                          for r in diff["added"]], ["TXN5"])
        self.assertEqual([r["transaction_id"]
                          for r in diff["removed"]], ["TXN4"])
        self.assertEqual(diff["unchanged"], 1)
        changed = {r["transaction_id"]: r["changes"]
                   for r in diff["changed"]}
        self.assertEqual(sorted(changed), ["TXN2", "TXN3"])
        self.assertEqual(changed["TXN2"]["status"],
                         {"old": "Completed", "new": "Pending"})
        self.assertNotIn("net", changed["TXN2"])
        self.assertEqual(changed["TXN3"]["net"]["old"], "18.81")
        self.assertEqual(changed["TXN3"]["net"]["new"], "23.64")

    def test_identical_downloads_have_no_differences(self):
        diff = self.diff_json(self.OLD, self.OLD)
        self.assertEqual(diff["added"], [])
        self.assertEqual(diff["removed"], [])
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["unchanged"], len(self.OLD))

    def test_rows_without_id_are_skipped_and_counted(self):
        old = self.OLD + [sale("", name="No Id")]
        diff = self.diff_json(old, self.OLD)
        self.assertEqual(diff["removed"], [])
        self.assertEqual(diff["skipped_without_id"],
                         {"old": 1, "new": 0})

    def test_text_report_appends_diff_section(self):
        _code, out, _err = self.run_diff(self.OLD, self.NEW)
        self.assertIn("Diff against the old download:", out)
        self.assertIn("Added: 1  Removed: 1  Changed: 2  "
                      "Unchanged: 1", out)
        self.assertIn("status Completed -> Pending", out)
        self.assertIn("net 18.81 -> 23.64", out)

    def test_messy_sample_against_clean_example(self):
        _code, out, _err = run_cli([
            os.path.join(EXAMPLES, "clean.csv"), "--diff",
            os.path.join(EXAMPLES, "sample.csv"),
            "--format", "json"])
        diff = json.loads(out)["diff"]
        self.assertTrue(diff["added"])
        self.assertTrue(diff["removed"])
        self.assertTrue(all(r["transaction_id"]
                            for r in diff["added"] + diff["removed"]))

    def test_missing_old_file_exits_two(self):
        new = self.write(make_text([sale("TXN1")]))
        code, _out, err = run_cli([new, "--diff",
                                   "/nonexistent/old.csv"])
        self.assertEqual(code, 2)
        self.assertIn("--diff", err)

    def test_without_diff_output_has_no_diff_block(self):
        path = self.write(make_text(self.NEW))
        _code, out, _err = run_cli([path, "--format", "json"])
        self.assertNotIn("diff", json.loads(out))
        _code, out, _err = run_cli([path])
        self.assertNotIn("Diff against", out)


if __name__ == "__main__":
    unittest.main()

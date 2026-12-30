"""Regression tests for the active IPO GMP source adapter."""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import gmp_fallback as gmp

NOW = datetime(2026, 12, 30, 14, 35, tzinfo=gmp.IST)
RECORD = dict(name="Example Technologies Ltd", type="MAINBOARD",
              price_high=265, end_date="2026-12-30", gmp_value=265,
              gmp_gain_pct=100)

QUOTE = "GMP ₹2.75 (+1.0% on the ₹265 upper band), at 2:15 pm."

def page(quote=QUOTE, name="Example Technologies", band="₹252–265",
         close="30 Dec", stamp="2:15 pm", segment="mainboard"):
    return f"""<h3>IPO GMP today</h3>
    <p>Wednesday, 30 December 2026, as of {stamp} IST</p>
    <h3>Open for bidding now</h3><h4>{name} ({segment})</h4>
    <p>Bidding Mon 28 Dec – Wed 30 Dec, closes Wed {close}.
    Price band {band}, lot 56 shares (₹14,840 at the upper band);
    issue size ₹429.07 crore.</p>
    <p>{quote} Subscribed 7.69× overall at 2:24 pm: QIB 0.97×,
    NII 22.49×, retail 5.19×.</p>
    <h3>Bidding closed: allotment and listing</h3>"""


class GMPTests(unittest.TestCase):
    def validate(self, html, record=RECORD, now=NOW):
        with patch.object(gmp, "_load_page", side_effect=lambda n: gmp._parse_page(html, n)):
            return gmp.validate_or_fill_gmp(record, now_ist=now)

    def assert_incomplete(self, result):
        self.assertIsNone(result["gmp_value"])
        self.assertIsNone(result["gmp_gain_pct"])
        self.assertFalse(result["gmp_validation"]["complete"])

    def test_valid_quote_replaces_bad_100_percent(self):
        out = self.validate(page())
        self.assertEqual(out["gmp_value"], 2.75)
        self.assertEqual(out["gmp_gain_pct"], 1.04)
        self.assertTrue(out["gmp_validation"]["complete"])
        self.assertEqual(out["gmp_validation"]["observed_at_ist"], "2026-12-30T14:15:00+05:30")

    def test_no_reported_premium_is_not_zero_quote(self):
        out = self.validate(page("No grey-market premium reported (₹0)."))
        self.assertIsNone(out["gmp_value"])
        self.assertEqual(out["gmp_validation"]["status"], "ZERO_UNVERIFIED")
        self.assertTrue(out["gmp_validation"]["complete"])

    def test_negative_premium(self):
        out = self.validate(page("GMP ₹-5 (-1.9% on the ₹265 upper band), at 2:15 pm."))
        self.assertEqual(out["gmp_value"], -5)
        self.assertEqual(out["gmp_gain_pct"], -1.89)

    def test_stale_source(self):
        self.assert_incomplete(self.validate(page(), now=NOW + timedelta(hours=3)))

    def test_future_source(self):
        self.assert_incomplete(self.validate(page(stamp="3:15 pm")))

    def test_stale_individual_quote(self):
        self.assert_incomplete(self.validate(page(QUOTE.replace("2:15 pm", "10:15 am"))))

    def test_wrong_name(self):
        self.assert_incomplete(self.validate(page(name="Other Technologies")))

    def test_wrong_price_band(self):
        self.assert_incomplete(self.validate(page(band="₹252–260")))

    def test_wrong_segment(self):
        self.assert_incomplete(self.validate(page(segment="SME")))

    def test_wrong_close(self):
        self.assert_incomplete(self.validate(page(close="31 Dec")))

    def test_wrong_percent(self):
        self.assert_incomplete(self.validate(page(QUOTE.replace("+1.0%", "+100%"))))

    def test_missing_quote_does_not_parse_subscription_or_price(self):
        self.assert_incomplete(self.validate(page("No GMP field.")))

    def test_network_failure_does_not_reuse_legacy_values(self):
        with patch.object(gmp, "_load_page", side_effect=OSError("offline")):
            out = gmp.validate_or_fill_gmp(RECORD, previous=RECORD, now_ist=NOW)
        self.assert_incomplete(out)


if __name__ == "__main__":
    unittest.main()

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import news
from merge_storage import merge_storage


class StorageMergeTests(unittest.TestCase):
    def test_news_seen_from_both_runs_is_preserved(self):
        remote = {"news_seen": [{"id": "old", "symbol": "W", "title": "old", "url": "u1", "ts": 10}]}
        local = {"news_seen": [{"id": "new", "symbol": "W", "title": "new", "url": "u2", "ts": 20}]}
        merged = merge_storage(remote, local)
        self.assertEqual({x["id"] for x in merged["news_seen"]}, {"old", "new"})

    def test_duplicate_seen_ids_are_merged_once(self):
        remote = {"news_seen": [{"id": "same", "symbol": "W", "title": "old", "url": "u", "ts": 10}]}
        local = {"news_seen": [{"id": "same", "symbol": "W", "title": "new", "url": "u", "ts": 20}]}
        merged = merge_storage(remote, local)
        self.assertEqual(len(merged["news_seen"]), 1)
        self.assertEqual(merged["news_seen"][0]["title"], "new")

    def test_price_history_from_both_runs_is_preserved(self):
        remote = {"W": {"price_history": [{"timestamp": 1, "price": 0.1}]}}
        local = {"W": {"price_history": [{"timestamp": 2, "price": 0.2}]}}
        merged = merge_storage(remote, local)
        self.assertEqual(len(merged["W"]["price_history"]), 2)


class NewsDeduplicationTests(unittest.TestCase):
    def test_news_impact_icons_match_direction(self):
        self.assertEqual(news._impact_icon("MOŻLIWY POZYTYWNY WPŁYW"), "🟢")
        self.assertEqual(news._impact_icon("MOŻLIWY NEGATYWNY WPŁYW"), "🔴")
        self.assertEqual(news._impact_icon("DO WERYFIKACJI"), "🔵")

    def test_rendered_news_contains_colored_impact_icon(self):
        item = {
            "symbol": "PYTH",
            "title": "Pyth Network announces a new integration",
            "link": "https://example.com/pyth-news",
            "published": "Tue, 01 Dec 2026 10:00:00 GMT",
            "description": "New integration announced",
            "kind": "NEWS",
        }
        storage = {}
        with patch.object(news, "_fetch_rss", return_value=[item]), patch.object(
            news, "_fetch_unlocks", return_value=[]
        ), patch.object(news, "_translate_to_polish", side_effect=lambda value: value):
            result = news.get_news(storage)
        self.assertEqual(len(result), 1)
        self.assertIn("🟢 MOŻLIWY POZYTYWNY WPŁYW", result[0])

    def test_translation_to_polish(self):
        class FakeResponse:
            def raise_for_status(self):
                pass
            def json(self):
                return [[["Partnerstwo ogłoszone", "Partnership announced"]]]
        with patch.object(news.requests, "get", return_value=FakeResponse()):
            self.assertEqual(news._translate_to_polish("Partnership announced"), "Partnerstwo ogłoszone")

    def test_rss_html_description_is_cleaned(self):
        raw = '<a href="https://example.com">Read article</a><font color="#6f6f6f">KuCoin</font>'
        self.assertEqual(news._clean(raw), "Read article KuCoin")

    def test_double_escaped_rss_html_is_cleaned(self):
        raw = '&lt;a href="https://example.com"&gt;Jupiter Price&lt;/a&gt; &lt;font color="#6f6f6f"&gt;Binance&lt;/font&gt;'
        self.assertEqual(news._clean(raw), "Jupiter Price Binance")

    def test_irrelevant_w_currency_conversion_is_filtered(self):
        self.assertFalse(news._is_relevant("W", "Przelicz 0,1 UAH na W (hrywna ukraińska) - Bybit"))
        self.assertTrue(news._is_relevant("W", "Wormhole announces a new integration"))

    def test_relevant_jup_and_mew_headlines_are_kept(self):
        self.assertTrue(news._is_relevant("JUP", "Jupiter announces a new Solana integration"))
        self.assertTrue(news._is_relevant("MEW", "Cat in a dogs world token update"))

    def test_generic_price_and_converter_pages_are_filtered(self):
        self.assertFalse(news._is_relevant("MEW", "Cat in a dogs world price, live chart and market cap"))
        self.assertFalse(news._is_relevant("W", "Wormhole currency converter"))
        self.assertFalse(news._is_relevant("W", "Przelicz 0,1 UAH na W (tunnel czasoprzestrzenny)"))

    def test_repetitive_price_headlines_are_filtered_for_all_tokens(self):
        self.assertFalse(news._is_relevant("JUP", "Oto dlaczego cena Jupiter rośnie - Binance"))
        self.assertFalse(news._is_relevant("MEW", "Kot w psim świecie Cena MEW dzisiaj - CryptoRank"))
        self.assertFalse(news._is_relevant("PYTH", "Pyth price chart and market cap"))

    def test_market_only_price_commentary_is_filtered_but_developments_are_kept(self):
        self.assertFalse(news._is_relevant(
            "PYTH", "Pyth Network drops 3.07 points amid market pullback"
        ))
        self.assertFalse(news._is_relevant(
            "JUP", "Jupiter JUP drops 3.87% amid weak crypto market"
        ))
        self.assertTrue(news._is_relevant(
            "PYTH", "Pyth Network expands in China with 42 new equities"
        ))

    def test_exact_recent_cryptoslate_style_market_headlines_are_filtered(self):
        self.assertFalse(news._is_relevant(
            "PYTH", "Pyth Network (PYTH) Drops 3.07 Points Amid Market Pullback"
        ))
        self.assertFalse(news._is_relevant(
            "JUP", "Token JUP Jupiter Drops 3.87% Amid Weak Crypto Market"
        ))
        self.assertFalse(news._is_relevant(
            "JUP", "Jupiter (JUP) Drops 3.87% Amid Broad Cryptocurrency Market Weakness"
        ))

    def test_old_news_is_rejected_by_publication_date(self):
        item = {
            "kind": "NEWS",
            "published": "Wed, 26 Mar 2025 17:00:00 GMT",
        }
        now = datetime(2026, 12, 1, 13, 40, tzinfo=timezone.utc)
        self.assertFalse(news._is_recent_news(item, now=now))

    def test_recent_news_is_kept(self):
        item = {
            "kind": "NEWS",
            "published": "Mon, 30 Nov 2026 13:40:00 GMT",
        }
        now = datetime(2026, 12, 1, 13, 40, tzinfo=timezone.utc)
        self.assertTrue(news._is_recent_news(item, now=now))

    def test_news_without_valid_date_is_rejected(self):
        now = datetime(2026, 12, 1, 13, 40, tzinfo=timezone.utc)
        self.assertFalse(news._is_recent_news({"kind": "NEWS", "published": ""}, now=now))
        self.assertFalse(news._is_recent_news({"kind": "NEWS", "published": "unknown"}, now=now))

    def test_unlocks_are_not_filtered_by_news_age(self):
        self.assertTrue(news._is_recent_news({"kind": "UNLOCK", "published": ""}))

    def test_same_item_is_sent_only_once(self):
        item = {
            "symbol": "PYTH",
            "title": "Pyth Network announces new integration",
            "link": "https://example.com/story?utm_source=rss",
            "published": "Tue, 01 Dec 2026 10:00:00 GMT",
            "description": "New integration announced",
            "kind": "NEWS",
        }
        storage = {}
        with patch.object(news, "_fetch_rss", return_value=[item]), patch.object(
            news, "_fetch_unlocks", return_value=[]
        ):
            first = news.get_news(storage)
            second = news.get_news(storage)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])

    def test_paraphrased_same_wormhole_story_is_suppressed(self):
        storage = {"news_seen": [{
            "id": "old", "symbol": "W",
            "title": "wormhole launches in house bug bounty platform offers up to 500 000 usdc bloomingbit",
            "url": "https://different.example/story", "ts": 1796120000,
        }]}
        item = {
            "symbol": "W",
            "title": "Wormhole launches its own bug bounty platform and reports now cost W tokens - Crypto Briefing",
            "link": "https://another.example/article",
            "published": "Tue, 01 Dec 2026 10:00:00 GMT",
            "description": "", "kind": "NEWS",
        }
        with patch.object(news, "_fetch_rss", return_value=[item]), patch.object(
            news, "_fetch_unlocks", return_value=[]
        ):
            result = news.get_news(storage)
        self.assertEqual(result, [])

    def test_different_wormhole_developments_are_not_merged(self):
        self.assertFalse(news._same_story_title(
            "Wormhole launches bug bounty platform",
            "Wormhole announces new cross-chain integration",
        ))

    def test_syndicated_duplicate_title_is_suppressed(self):
        storage = {"news_seen": [{
            "id": "old", "symbol": "JUP",
            "title": "jupiter announces major protocol integration",
            "url": "https://different.example/story", "ts": 1796120000,
        }]}
        item = {
            "symbol": "JUP",
            "title": "Jupiter announces major protocol integration!",
            "link": "https://another.example/article",
            "published": "Tue, 01 Dec 2026 10:00:00 GMT",
            "description": "", "kind": "NEWS",
        }
        with patch.object(news, "_fetch_rss", return_value=[item]), patch.object(
            news, "_fetch_unlocks", return_value=[]
        ):
            result = news.get_news(storage)
        self.assertEqual(result, [])

    def test_unlock_is_rendered_and_remembered(self):
        event = {
            "symbol": "W", "title": "Unlock W — 2026-12-10 12:00 UTC",
            "link": "https://cryptorank.io/price/w/vesting",
            "published": "2026-12-10 12:00 UTC",
            "description": "Tokeny: 1000000 | Wartość USD: 50000",
            "kind": "UNLOCK",
        }
        storage = {}
        with patch.object(news, "_fetch_rss", return_value=[]), patch.object(
            news, "_fetch_unlocks", return_value=[event]
        ):
            result = news.get_news(storage)
        self.assertEqual(len(result), 1)
        self.assertIn("UNLOCK", result[0])
        self.assertEqual(len(storage["news_seen"]), 1)


if __name__ == "__main__":
    unittest.main()

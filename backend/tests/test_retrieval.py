"""Tokenizing, query expansion and search filters."""
from retrieval import expand_query, stem, tokenize


def test_stem_strips_common_suffixes():
    assert stem("starting") == "start"
    assert stem("lamps") == "lamp"
    assert stem("glass") == "glass"          # double-s words are left alone
    assert stem("10w-30") == "10w-30"        # codes are left alone


def test_tokenize_drops_stopwords_and_keeps_codes():
    toks = tokenize("How do I check the SAE 10W-30 oil?")
    assert "how" not in toks and "the" not in toks
    assert "10w-30" in toks and "oil" in toks


def test_expand_query_adds_manual_vocabulary():
    q = expand_query("when should I do an oil change")
    assert "interval" in q and q.startswith("when should I do an oil change")
    assert expand_query("zzz qqq") == "zzz qqq"


def test_search_stays_inside_the_chosen_manual(bot):
    hits = bot.retriever.search("engine oil change", manual_id="2645", k=6)
    assert hits and all(h["manual_id"] == "2645" for h in hits)


def test_search_results_are_ranked_and_cite_pages(bot):
    hits = bot.retriever.search("tire pressure", manual_id="2638", k=6)
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert all(h["pages"] and all(isinstance(p, int) for p in h["pages"]) for h in hits)


def test_every_configured_manual_is_indexed(bot):
    import config
    assert {m["manual_id"] for m in config.MANUALS} <= set(bot.retriever.manual_ids)

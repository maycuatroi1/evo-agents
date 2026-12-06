from evo_agents.kg.glossary import english_terms


def test_a_vietnamese_phrase_gives_its_english_words_before_its_syllables_and_none_the_query_holds():
    assert english_terms("Máy chủ xếp hạng kết quả") == ["server", "rank", "ranking", "result"]
    assert "queue" in english_terms("hàng đợi của worker")
    assert english_terms("che secret") == [w for w in english_terms("che secret") if w != "secret"]
    assert english_terms("rank the results") == []

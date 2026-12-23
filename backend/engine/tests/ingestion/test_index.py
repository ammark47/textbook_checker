from engine.ingestion.index import expand_pages, parse_index_line


def test_parses_term_pages_ranges_and_see_references() -> None:
    entry = parse_index_line("aggregate demand, 12, 45-47")
    assert entry is not None
    assert entry.term == "aggregate demand"
    assert entry.pages == (12, 45, 46, 47)

    see = parse_index_line("elasticity see demand")
    assert see is not None
    assert see.see == "demand"
    assert see.pages == ()

    assert parse_index_line("A") is None
    assert expand_pages("3-5") == (3, 4, 5)

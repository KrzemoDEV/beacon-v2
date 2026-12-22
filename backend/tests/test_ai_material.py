"""``ai.material.pack``: what of a generation's material fits its room."""

from beacon.ai.material import Packed, Piece, pack


def _piece(size: int, source: str | None = None) -> Piece[str]:
    return Piece("x" * size, source)


def test_a_head_too_large_for_the_room_packs_nothing() -> None:
    assert pack((_piece(100),), {"a": [_piece(1)]}, ("a",), 50) is None


def test_a_too_large_piece_is_skipped_and_a_later_smaller_one_still_fits() -> None:
    packed = pack(
        (_piece(10, "head"),),
        {"a": [_piece(500, "big"), _piece(5, "small")]},
        ("a",),
        100,
    )
    assert packed == Packed(
        lines=("x" * 10, "=== a ===", "x" * 5),
        sources=("head", "small"),
        no_room=1,
        over_share=0,
    )


def test_each_section_names_at_most_its_share_of_sources() -> None:
    sections = {
        "a": [_piece(1, f"a{n}") for n in range(4)],
        "b": [_piece(1, f"b{n}") for n in range(4)],
    }
    packed = pack((), sections, ("a", "b"), 10**6, {"a": 2, "b": 3})
    assert packed is not None
    assert packed.sources == ("a0", "a1", "b0", "b1", "b2")
    assert packed.over_share == 3
    assert packed.no_room == 0


def test_a_source_already_sent_is_neither_repeated_nor_counted_again() -> None:
    packed = pack(
        (_piece(1, "shared"),),
        {"a": [_piece(1, "shared"), _piece(1, "own")], "b": [_piece(1, "own")]},
        ("a", "b"),
        10**6,
        {"a": 1, "b": 0},
    )
    assert packed is not None
    assert packed.sources == ("shared", "own")
    assert packed.over_share == 0
    assert len(packed.lines) == 1 + 3 + 2


def test_pieces_without_a_source_are_not_capped() -> None:
    packed = pack((), {"a": [_piece(1)] * 3}, ("a",), 10**6, {"a": 0})
    assert packed is not None
    assert packed.lines == ("=== a ===", "x", "x", "x")

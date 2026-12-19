import pytest

from app.units import (canonical_unit, format_value, input_value, parse_value, search_variants,
                       smd_code, unit_label)


@pytest.mark.parametrize("raw,expected", [
    ("4k7", 4700), ("4.7k", 4700), ("4,7к", 4700), ("4.7kOhm", 4700), ("4,7 кОм", 4700),
    ("10K", 10000), ("1M", 1e6), ("1МОм", 1e6), ("1мОм", 1e-3), ("4R7", 4.7), ("R47", 0.47), ("10R", 10),
    ("100n", 1e-7), ("100nF", 1e-7), ("2u2", 2.2e-6), ("2.2uF", 2.2e-6), ("10мкФ", 1e-5), ("22p", 22e-12),
    ("1/4", 0.25), ("1/4W", 0.25), ("250mW", 0.25), ("0.25 Вт", 0.25), ("5V", 5), ("50В", 50),
    ("100mA", 0.1), ("16MHz", 16e6), ("1%", 1), (3.3, 3.3), ("1e-6", 1e-6),
])
def test_parse(raw, expected):
    assert parse_value(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["", "abc", "4k7k", "1.2k3"])
def test_parse_bad(raw):
    with pytest.raises(ValueError):
        parse_value(raw)


def test_format():
    assert format_value(4700, "Ω") == "4.7 kΩ"
    assert format_value(1e-7, "F") == "100 nF"
    assert format_value(0.25, "W") == "0.25 W"
    assert format_value(1e6, "Ω") == "1 MΩ"
    assert format_value(2.2e-6, "F") == "2.2 µF"


def test_format_in_ukrainian():
    assert format_value(4700, "Ω", "uk") == "4.7 кОм"
    assert format_value(1e-7, "F", "uk") == "100 нФ"
    assert format_value(0.25, "W", "uk") == "0.25 Вт"
    assert format_value(1e6, "Ω", "uk") == "1 МОм"
    assert format_value(2.2e-6, "F", "uk") == "2.2 мкФ"
    assert format_value(5, "mm", "uk") == "5 мм" and format_value(5, "my unit", "uk") == "5 my unit"


def test_units_are_stored_as_symbols():
    assert canonical_unit("Ом") == "Ω" and canonical_unit("Гц") == "Hz" and canonical_unit(" В ") == "V"
    assert canonical_unit("Ω") == "Ω" and canonical_unit("my unit") == "my unit"
    assert unit_label("Ω", "uk") == "Ом" and unit_label("Ω", "en") == "Ω"
    assert input_value(4700, "Ω") == "4.7k" and input_value(2.2e-6, "F") == "2.2u" and input_value(0.25, "W") == "0.25"


def test_variants():
    v = search_variants(4700, "Ω")
    for s in ("4k7", "4.7k", "4.7к", "4к7", "472", "v:4700", "4.7 kω", "4.7 ком"):
        assert s in v, s
    assert "104" in search_variants(1e-7, "F")
    assert smd_code(4700) == "472"

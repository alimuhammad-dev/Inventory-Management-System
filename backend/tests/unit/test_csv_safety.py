"""Unit tests for the CSV formula-injection sanitizer (spec §4.3(7), tasks 6.3 verify).

The MVP ships no export endpoint (deferred scope); sanitize_csv_cell is the
reusable primitive every future export path must route through.
"""
import pytest

from inventory_os.core.csv_safety import sanitize_csv_cell


@pytest.mark.parametrize(
    "dangerous",
    ["=SUM(A1:A2)", "+1|cmd", "-2+3", "@import", "\tabc", "\rcrlf"],
)
def test_formula_cells_are_neutralized(dangerous):
    sanitized = sanitize_csv_cell(dangerous)
    assert sanitized.startswith("'")
    assert sanitized[1:] == dangerous


@pytest.mark.parametrize(
    "safe",
    ["widget", "SKU-1", "10.5", "", "plain text with = inside", "None"],
)
def test_plain_cells_pass_through(safe):
    assert sanitize_csv_cell(safe) == safe


def test_non_strings_are_stringified():
    assert sanitize_csv_cell(42) == "42"
    assert sanitize_csv_cell(3.5) == "3.5"
    assert sanitize_csv_cell(True) == "True"


def test_none_becomes_empty_cell():
    assert sanitize_csv_cell(None) == ""
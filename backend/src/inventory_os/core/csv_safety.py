"""Spreadsheet formula-injection sanitization for CSV export paths (spec §4.3(7)).

Any cell that a spreadsheet application could interpret as a formula
(leading ``=``, ``+``, ``-``, ``@``, tab or carriage return) is neutralized
with a leading single quote — the standard mitigation — so exported data
can never execute when opened in Excel/LibreOffice/Sheets.
"""

FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Return the value safe for spreadsheet consumption.

    None becomes an empty cell; non-strings are stringified via str();
    strings beginning with a formula trigger are prefixed with a single
    quote (spreadsheet apps render the quote invisibly and treat the cell
    as plain text).
    """
    if value is None:
        return ""
    text_value = value if isinstance(value, str) else str(value)
    if text_value.startswith(FORMULA_TRIGGERS):
        return f"'{text_value}"
    return text_value
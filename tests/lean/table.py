"""Row tables: one test, many cases that differ only in their values."""


def rows(test, table, check):
    """Run `check(*row)` for every row as its own subTest, named by the row's first value."""
    for row in table:
        row = row if isinstance(row, tuple) else (row,)
        with test.subTest(case=row[0]):
            check(*row)

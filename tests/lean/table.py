"""Row tables: one test, many cases that differ only in their values."""


def rows(test, table, check):
    """Run `check(*row)` for every row (a tuple, or a list as JSON gives it) as its own subTest, named by its first
    value.
    """
    for row in table:
        row = tuple(row) if isinstance(row, (tuple, list)) else (row,)
        with test.subTest(case=row[0]):
            check(*row)

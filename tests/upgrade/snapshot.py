"""Compares every row in the database from before the upgrade with what is there afterwards."""

from collections import Counter
from dataclasses import dataclass

from common import Database, Report

# Tables whose rows may change or go, with the reason. An upgrade that changes another table's
# rows on purpose needs a line here. Remove the line once that release is too old to test.
EXPECTED_CHANGES = {
    "connectors": "connectors write their new version and manifest when they start",
    "source_types": "connectors write their source types when they start",
    "token_usage_events": "omni-ai marks events once it has added them up",
    "token_usage_rollups": "omni-ai adds up token use from time to time",
}

# Columns that the upgrade rewrites on purpose, and what to compare instead. The rest of
# the row still has to stay the same.
COMPARED_AS = {
    # Migration 148 stores "Allow write tools" in every source's config.
    ("sources", "config"): "config - 'read_only' - 'write_tools_enabled'",
    ("sources", "updated_at"): "null",
}


@dataclass
class Table:
    columns: list[str]
    rows: Counter[str]


Snapshot = dict[str, Table]


def read_columns(database: Database) -> dict[str, list[str]]:
    rows = database.query(
        "select c.table_name, c.column_name from information_schema.columns c"
        " join information_schema.tables t using (table_schema, table_name)"
        " where c.table_schema = 'public' and t.table_type = 'BASE TABLE'"
        " order by c.table_name, c.ordinal_position"
    )
    tables: dict[str, list[str]] = {}
    for row in rows.splitlines():
        table, column = row.split("|")
        tables.setdefault(table, []).append(column)
    return tables


def read_rows(database: Database, table: str, columns: list[str]) -> Counter[str]:
    names = ", ".join(
        COMPARED_AS.get((table, column), f'"{column}"') for column in columns
    )
    return Counter(
        database.query(f'select md5(row({names})::text) from "{table}"').splitlines()
    )


def take_snapshot(database: Database) -> Snapshot:
    return {
        table: Table(columns, read_rows(database, table, columns))
        for table, columns in read_columns(database).items()
    }


def check_data_kept(before: Snapshot, database: Database, report: Report) -> None:
    """Checks that no old row changed. New tables, columns and rows are fine."""
    now = read_columns(database)
    problems: list[str] = []
    for name, table in before.items():
        if name in EXPECTED_CHANGES or not table.rows:
            continue
        gone = [column for column in table.columns if column not in now.get(name, [])]
        if name not in now:
            problems.append(
                f"{name}: the table is gone, and had {table.rows.total()} rows"
            )
        elif gone:
            problems.append(f"{name}: the columns {', '.join(gone)} are gone")
        elif lost := table.rows - read_rows(database, name, table.columns):
            problems.append(
                f"{name}: {lost.total()} of {table.rows.total()} rows changed or gone"
            )
    report.check(
        f"every row is kept, in {len(before)} tables", not problems, "; ".join(problems)
    )


def check_migrations(migrations: int, database: Database, report: Report) -> None:
    row = database.query(
        "select count(*), count(*) filter (where success) from _sqlx_migrations"
    )
    report.check(
        f"all {migrations} migrations ran", row == f"{migrations}|{migrations}", row
    )

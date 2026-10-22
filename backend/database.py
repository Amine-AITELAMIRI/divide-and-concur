"""SQLite locally, PostgreSQL in hosting. Application SQL uses qmark parameters.

The small adapter keeps the existing transaction boundaries intact. PostgreSQL's
transaction advisory lock mirrors SQLite's single writer for this small service.
No application tables live in Supabase's exposed public schema.
"""
import re


class Row(dict):
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


def row_factory(cursor):
    names = [column.name for column in cursor.description or ()]
    return lambda values: Row(zip(names, values))


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        if sql.strip().upper() == 'BEGIN IMMEDIATE':
            return self.connection.execute('SELECT pg_advisory_xact_lock(70819216)')
        # Queries are application-owned constants. Parameter values are never
        # interpolated, and question marks in quoted SQL literals are preserved.
        sql = re.sub(r"('(?:[^']|'')*')|\?", lambda m: m[1] or '%s', sql)
        return self.connection.execute(sql, params)

    def executescript(self, sql):
        for statement in sql.split(';'):
            if statement.strip():
                self.execute(statement)

    def columns(self, table):
        return {r['column_name'] for r in self.execute(
            'SELECT column_name FROM information_schema.columns WHERE table_schema=\'organizer\' AND table_name=?', (table,))}

    def table_exists(self, table):
        return bool(self.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='organizer' AND table_name=?", (table,)).fetchone())

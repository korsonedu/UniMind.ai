import re
import sqlite3
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.db import connection


def delete_legacy_mem0_data(user_ids):
    """Remove the requested accounts' archived vectors and their local SDK history."""
    owners = [str(user_id) for user_id in user_ids]
    deleted_ids = {}
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT table_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name ~ '^inst_[0-9]+$'
                GROUP BY table_name
                HAVING count(*) FILTER (
                    WHERE (column_name = 'id' AND udt_name = 'uuid')
                       OR (column_name = 'payload' AND udt_name = 'jsonb')
                       OR (column_name = 'vector' AND udt_name = 'vector')
                ) = 3
            """)
            for (table,) in cursor.fetchall():
                name = connection.ops.quote_name(table)
                cursor.execute(
                    f"DELETE FROM public.{name} WHERE payload->>'user_id' = ANY(%s) RETURNING id",
                    [owners],
                )
                deleted_ids[table] = [str(row[0]) for row in cursor.fetchall()]

    directory = Path(settings.BASE_DIR) / '.cache' / 'mem0'
    for path in sorted(directory.glob('history_inst_*.db')):
        if not re.fullmatch(r'history_inst_[0-9]+\.db', path.name):
            continue
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True)) as history, history:
            tables = {row[0] for row in history.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if 'history' in tables:
                key = path.stem.removeprefix('history_')
                history.executemany(
                    'DELETE FROM history WHERE memory_id = ?',
                    [(memory_id,) for memory_id in deleted_ids.get(key, ())],
                )
            if 'messages' in tables:
                history.executemany(
                    "DELETE FROM messages WHERE instr('&' || session_scope || '&', ?) > 0",
                    [(f'&user_id={owner}&',) for owner in owners],
                )

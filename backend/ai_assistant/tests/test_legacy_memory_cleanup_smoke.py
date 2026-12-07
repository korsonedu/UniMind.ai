from contextlib import closing
import sqlite3
from unittest.mock import patch

from ai_assistant.services.state.legacy_memory_cleanup import delete_legacy_mem0_data


def test_legacy_memory_cleanup_keeps_other_owners_history(tmp_path, settings):
    settings.BASE_DIR = tmp_path
    directory = tmp_path / '.cache' / 'mem0'
    directory.mkdir(parents=True)
    path = directory / 'history_inst_1.db'
    with closing(sqlite3.connect(path)) as history, history:
        history.execute('CREATE TABLE history (memory_id TEXT)')
        history.executemany('INSERT INTO history VALUES (?)', [('selected',), ('other',)])
        history.execute('CREATE TABLE messages (session_scope TEXT)')
        history.executemany('INSERT INTO messages VALUES (?)', [
            ('user_id=42',), ('agent_id=old&user_id=42',), ('user_id=420',),
        ])

    with patch('ai_assistant.services.state.legacy_memory_cleanup.connection') as connection:
        connection.vendor = 'postgresql'
        connection.ops.quote_name.return_value = '"inst_1"'
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[('inst_1',)], [('selected',)]]
        delete_legacy_mem0_data([42])
        assert cursor.execute.call_args.args[1] == [['42']]

    with closing(sqlite3.connect(path)) as history:
        assert history.execute('SELECT memory_id FROM history').fetchall() == [('other',)]
        assert history.execute('SELECT session_scope FROM messages').fetchall() == [('user_id=420',)]

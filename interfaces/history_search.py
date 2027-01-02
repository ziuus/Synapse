"""Opt-in offline literal search of the existing local SQLite message history."""

from contextlib import closing
from datetime import date
from pathlib import Path
import json
import sqlite3
import sys
import time

DEFAULT_DB = Path("data/synapse.db")


def add_arguments(parser):
    search = parser.add_argument_group("Offline history search")
    search.add_argument("--search-history", metavar="TEXT",
                        help="literal case-sensitive message search; use - to read one line from stdin")
    scope = search.add_mutually_exclusive_group()
    scope.add_argument("--session-id", help="search only this exact session ID")
    scope.add_argument("--all-sessions", action="store_true", help="explicitly search all existing sessions")
    search.add_argument("--history-db", type=Path, help="existing local history DB (default data/synapse.db)")
    search.add_argument("--history-role", help="exact stored role")
    search.add_argument("--from-date", help="first stored calendar date, inclusive (YYYY-MM-DD)")
    search.add_argument("--to-date", help="last stored calendar date, inclusive (YYYY-MM-DD)")
    search.add_argument("--history-limit", type=int, help="maximum matches (default 20, range 1–100)")
    search.add_argument("--history-offset", type=int, help="skip matches in current result order (default 0)")


def has_filters(args):
    return any(value is not None for value in
               (args.session_id, args.history_db, args.history_role, args.from_date,
                args.to_date, args.history_limit, args.history_offset)) or args.all_sessions


def date_string(value):
    if value is None:
        return None
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("dates must use YYYY-MM-DD")
    return value


def _text_excerpt(content, query):
    # SQLite substr stops at embedded NUL even when instr finds the term beyond
    # it. Python slices the complete Unicode string, including control characters.
    start = max(0, content.find(query) - 32)
    return content[start:start + 320]


def search_messages(path, query, *, session_id=None, all_sessions=False,
                    role=None, from_date=None, to_date=None, limit=20, offset=0):
    """Read only canonical current message rows; return bounded excerpts, never a new index."""
    if bool(session_id) == bool(all_sessions):
        raise ValueError("select exactly one session scope")
    if not query.strip() or len(query) > 256 or "\x00" in query:
        raise ValueError("enter 1–256 characters of nonblank literal text")
    if role is not None and (not role or len(role) > 64):
        raise ValueError("role must be 1–64 characters")
    if not 1 <= limit <= 100 or not 0 <= offset <= 2147483647:
        raise ValueError("invalid limit or offset")
    from_date, to_date = date_string(from_date), date_string(to_date)
    if from_date and to_date and from_date > to_date:
        raise ValueError("start date is after end date")

    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("expected an existing local history database")
    filters = ["typeof(m.content) = 'text'", "instr(m.content, ?) > 0"]
    values = [query]
    if session_id is not None:
        filters.append("m.session_id = ?")
        values.append(session_id)
    if role is not None:
        filters.append("m.role = ?")
        values.append(role)
    if from_date is not None:
        filters.append("substr(m.created_at, 1, 10) >= ?")
        values.append(from_date)
    if to_date is not None:
        filters.append("substr(m.created_at, 1, 10) <= ?")
        values.append(to_date)
    # Read one snapshot; no migration, model/embedding call or duplicate plaintext index.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.create_function("history_text_excerpt", 2, _text_excerpt, deterministic=True)
        deadline = time.monotonic() + 5
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        conn.execute("BEGIN")
        if session_id is not None and not conn.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone():
            raise ValueError("session not found")
        # 320 characters preserves the complete maximum-length term plus context.
        # Use native SQLite slicing for ordinary rows; the fallback returns
        # only the bounded slice even for long control-bearing messages.
        sql = """SELECT m.id, m.session_id, m.role, m.created_at,
                        CASE WHEN instr(m.content, char(0)) > 0
                             THEN history_text_excerpt(m.content, ?)
                             ELSE substr(m.content, max(1, instr(m.content, ?) - 32), 320)
                        END AS excerpt
                 FROM messages AS m JOIN sessions AS s ON s.id = m.session_id
                 WHERE """ + " AND ".join(filters) + """
                 ORDER BY m.created_at DESC, m.id ASC LIMIT ? OFFSET ?"""
        return [dict(row) for row in conn.execute(sql, [query, query, *values, limit, offset])]


def run(args):
    try:
        query = args.search_history
        if query == "-":
            query = sys.stdin.readline(258).removesuffix("\n").removesuffix("\r")
        results = search_messages(args.history_db or DEFAULT_DB, query,
                                  session_id=args.session_id, all_sessions=args.all_sessions,
                                  role=args.history_role, from_date=args.from_date, to_date=args.to_date,
                                  limit=20 if args.history_limit is None else args.history_limit,
                                  offset=0 if args.history_offset is None else args.history_offset)
    except (ValueError, OSError, sqlite3.Error):
        # Do not echo the query, database path, records or SQLite internals in errors.
        print("History search failed: check the scope, dates, limits and existing readable history DB.",
              file=sys.stderr)
        return 1
    print(json.dumps(results, ensure_ascii=True))
    return 0

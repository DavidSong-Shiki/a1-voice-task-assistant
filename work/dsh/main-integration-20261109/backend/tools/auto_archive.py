#!/usr/bin/env python3
"""Archive old completed/cancelled tasks through app.archive_job in bounded batches.
Use auto_archive_days when --days is omitted; stored null disables automatic archival.
Dry runs print JSON counts without writes; --apply requires an explicit database path.
There is no default database."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import quote

BACKEND_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_DIR / 'src'
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

def main(argv=None):
    """Run archive_job against the explicit database, using read-only access unless apply is requested."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, help='SQLite database path (required)')
    parser.add_argument('--apply', action='store_true', help='write archives (default: dry run)')
    parser.add_argument('--days', type=int, help='override the stored auto_archive_days')
    parser.add_argument('--now', help='override now as an ISO instant (timezone required)')
    parser.add_argument('--batch-size', type=int)
    args = parser.parse_args(argv)
    path = Path(args.database).expanduser()
    if not path.is_file():
        parser.error(f'database not found: {path}')
    from app import archive_job  # imported after --help / argument errors, so they work unconfigured
    batch_size = args.batch_size or archive_job.BATCH
    if args.apply:
        engine = create_engine('sqlite+pysqlite:///' + quote(str(path.resolve())))
    # Dry runs use SQLite read-only mode as an additional guard against incidental writes.
    else:
        engine = create_engine(
            'sqlite+pysqlite:///file:' + quote(str(path.resolve())) + '?mode=ro&uri=true',
            connect_args={'uri': True},
        )
    Session = sessionmaker(engine, expire_on_commit=False)
    try:
        with Session() as db:
            result = archive_job.run(db, days=args.days, now_at=args.now,
                                     apply=args.apply, batch_size=batch_size)
    finally:
        engine.dispose()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

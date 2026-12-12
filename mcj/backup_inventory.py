"""Bounded archive reconciliation and keyset paging of every recorded attempt."""
import base64
import json
import math
from pathlib import Path
import re
import stat
import time

ARCHIVE = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\.tar\.gz')


def archive_info(root, row):
    result = {'archive_state': 'not_created', 'archive_available': False,
              'restore_status': row.get('restore_status') or 'not_tested',
              'restore_tested': row.get('restore_tested')}
    name = row.get('path')
    if not name:
        return result
    if not isinstance(name, str) or not ARCHIVE.fullmatch(name):
        return {**result, 'archive_state': 'unsafe'}
    root = Path(root)
    if row.get('archive_expiry') in ('expiring', 'expired'):
        try:
            (root / name).lstat()
        except FileNotFoundError:
            return {**result, 'archive_state': 'expired'}
        except OSError:
            return {**result, 'archive_state': 'unknown'}
        if row['archive_expiry'] == 'expired':
            return {**result, 'archive_state': 'inconsistent'}
    metadata_path = root / (name[:-7] + '.json')
    metadata = None
    try:
        info = metadata_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            return {**result, 'archive_state': 'unsafe'}
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        if not isinstance(metadata, dict) or metadata.get('path') != name:
            return {**result, 'archive_state': 'inconsistent'}
    except FileNotFoundError:
        pass
    except (OSError, ValueError, UnicodeError):
        return {**result, 'archive_state': 'unknown'}
    try:
        info = (root / name).lstat()
    except FileNotFoundError:
        return {**result, 'archive_state': 'expired' if metadata and metadata.get('archive_state') == 'expired' else 'missing'}
    except OSError:
        return {**result, 'archive_state': 'unknown'}
    if not stat.S_ISREG(info.st_mode):
        return {**result, 'archive_state': 'unsafe'}
    if metadata is None:
        return {**result, 'archive_state': 'metadata_missing'}
    if (metadata.get('archive_state') == 'expired' or metadata.get('state') != 'verified'
            or not isinstance(row.get('sha256'),str) or not re.fullmatch('[0-9a-f]{64}',row['sha256'])
            or metadata.get('sha256') != row.get('sha256')
            or metadata.get('size') != row.get('size') or info.st_size != row.get('size')):
        return {**result, 'archive_state': 'inconsistent'}
    # A newer recorded failed test must not be hidden by an older metadata success.
    tested = metadata.get('restore_tested')
    if isinstance(tested, (int, float)) and math.isfinite(tested) and tested > (result['restore_tested'] or 0):
        result.update(restore_tested=tested, restore_status=metadata.get('restore_status') or 'not_tested')
    return {**result, 'archive_state': 'available', 'archive_available': row['state'] == 'verified'}


def require_available(root, row):
    if not row or not archive_info(root, dict(row))['archive_available']:
        raise ValueError('backup_unavailable')


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


def file_identity(path):
    try:
        return fingerprint(path.lstat())
    except FileNotFoundError:
        return None


def record_expiry(db, row, state, metadata):
    """Preserve the newest restore test when the metadata file is discarded."""
    match = (row['id'], row['path'], row['sha256'], row['size'])
    result = db.execute(
        "UPDATE backups SET archive_expiry=? WHERE id=? AND path=? AND sha256=? AND size=? AND state='verified'",
        (state, *match),
    )
    if result.rowcount != 1:
        raise RuntimeError('backup_history_changed')
    tested = metadata.get('restore_tested')
    status = metadata.get('restore_status')
    if state == 'expired' and type(tested) in (float, int) and math.isfinite(tested) and isinstance(status, str):
        db.execute("UPDATE backups SET restore_tested=?,restore_status=? WHERE id=? AND COALESCE(restore_tested,0)<?",
                   (tested, status, row['id'], tested))


def prune(st, root, days, now=None, protected=()):
    """Expire only inventoried archives and migrate matching legacy metadata."""
    root = Path(root)
    cutoff = (time.time() if now is None else now) - days * 86400
    with st.db() as db:
        history = {}
        for record in db.execute("SELECT * FROM backups WHERE path IS NOT NULL"):
            name = record['path']
            history[name] = dict(record) if name not in history else None

    candidates, completed = [], []
    for path in root.glob('*.json'):
        try:
            info = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            continue
        try:
            metadata = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            continue
        if not isinstance(metadata, dict):
            continue
        name = path.stem + '.tar.gz'
        if not ARCHIVE.fullmatch(name) or metadata.get('path') != name or metadata.get('state') != 'verified':
            continue
        row = history.get(name)
        matched = (row is not None and row['state'] == 'verified'
                   and type(row['size']) is int and metadata.get('size') == row['size']
                   and isinstance(row['sha256'], str) and re.fullmatch('[0-9a-f]{64}', row['sha256'])
                   and metadata.get('sha256') == row['sha256'])
        archive = root / name
        try:
            archived = archive.lstat()
        except FileNotFoundError:
            if matched and (metadata.get('archive_state') == 'expired'
                            or row['archive_expiry'] in ('expiring', 'expired')):
                completed.append((path, archive, info, row, metadata))
            continue
        created = metadata.get('created')
        if (type(created) not in (int, float) or not math.isfinite(created)
                or not stat.S_ISREG(archived.st_mode) or archived.st_size != metadata.get('size')
                or not isinstance(metadata.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', metadata['sha256'])
                or metadata.get('archive_state') == 'expired'
                or name in history and (not matched or row['archive_expiry'] == 'expired')):
            continue
        # The freshly created archive counts towards the two newest even while
        # its caller is still registering it in the history.
        candidates.append((created, name, path, archive, info, archived, row if matched else None, metadata))

    expired = []
    for _, name, path, archive, info, archived, row, metadata in sorted(candidates, reverse=True)[2:]:
        if (row is None or name in protected or type(row['created']) not in (int, float)
                or not math.isfinite(row['created']) or row['created'] >= cutoff or metadata['created'] >= cutoff):
            continue
        if file_identity(archive) != fingerprint(archived) or file_identity(path) != fingerprint(info):
            raise RuntimeError('backup_files_changed')
        # Persist intent before unlink so an interrupted cleanup is distinguishable
        # from an archive that vanished unexpectedly. While it exists it is usable.
        with st.db(immediate=True) as db:
            record_expiry(db, row, 'expiring', metadata)
        try:
            archive.unlink()
        except OSError:
            if file_identity(archive) == fingerprint(archived):
                with st.db(immediate=True) as db:
                    record_expiry(db, row, None, metadata)
            raise
        completed.append((path, archive, info, row, metadata))
        expired.append(name)

    completed = [(path, archive, info, row, metadata) for path, archive, info, row, metadata in completed
                 if file_identity(archive) is None and file_identity(path) == fingerprint(info)]
    if completed:
        with st.db(immediate=True) as db:
            for _, _, _, row, metadata in completed:
                record_expiry(db, row, 'expired', metadata)
        for path, archive, info, _, _ in completed:
            if file_identity(archive) is None and file_identity(path) == fingerprint(info):
                path.unlink()
    return expired


def page(st, root, *, limit=100, cursor='', state='', kind='', after=0, before=0):
    if not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError('invalid_backup_filter')
    if state and state not in {'running', 'verified', 'failed', 'interrupted'}:
        raise ValueError('invalid_backup_filter')
    if kind and not re.fullmatch('[a-z_]{1,40}', kind):
        raise ValueError('invalid_backup_filter')
    if not all(math.isfinite(x) and x >= 0 for x in (after, before)) or (before and before < after):
        raise ValueError('invalid_backup_filter')
    filters = [state, kind, after, before]
    where, args = [], []
    for column, value in [('state', state), ('kind', kind)]:
        if value:
            where.append(column + '=?'); args.append(value)
    if after:
        where.append('created>=?'); args.append(after)
    if before:
        where.append('created<=?'); args.append(before)
    if cursor:
        try:
            if len(cursor) > 2048: raise ValueError()
            data = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
            created, identifier = data['created'], data['id']
            if data['filters'] != filters or not isinstance(created, (float, int)) or not math.isfinite(created): raise ValueError()
            if not isinstance(identifier, str) or not re.fullmatch('[0-9a-f]{32}', identifier): raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError('invalid_backup_cursor') from None
        where.append('(created<? OR (created=? AND id<?))'); args.extend([created, created, identifier])
    query = 'SELECT * FROM backups' + (' WHERE ' + ' AND '.join(where) if where else '')
    with st.db() as db:
        records = [dict(x) for x in db.execute(query + ' ORDER BY created DESC,id DESC LIMIT ?', [*args, limit + 1])]
    more = len(records) > limit
    records = records[:limit]
    next_cursor = ''
    if more:
        last = records[-1]
        raw = json.dumps({'created': last['created'], 'id': last['id'], 'filters': filters}, separators=(',', ':')).encode()
        next_cursor = base64.urlsafe_b64encode(raw).decode().rstrip('=')
    return {'records': [{**row, **archive_info(root, row)} for row in records], 'next_cursor': next_cursor}

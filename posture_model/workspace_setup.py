"""Durable, owner-scoped snapshots for the workstation setup checklist."""
import json
import sqlite3
import urllib.error
import urllib.parse
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone

from workspace_profiles import WorkspaceProfiles, request


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class SetupContext:
    server: str
    owner: str
    device: str
    workspace: str
    generation: str

    @property
    def key(self):
        return (self.server, self.owner, self.device, self.workspace)


class WorkspaceSetup:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS setup_sync (
                    server TEXT, owner TEXT, device TEXT, workspace TEXT,
                    cameras TEXT NOT NULL, generation TEXT NOT NULL, camera_at TEXT,
                    calibration_at TEXT, pending INTEGER NOT NULL,
                    PRIMARY KEY (server, owner, device, workspace))
            """)

    def select(self, auth, device, workspace, cameras):
        key = (*WorkspaceProfiles.identity(auth, device), workspace)
        # Camera selectors are indices, scoped to this application and machine.
        value = dict(cameras)
        for role in ('side', 'front'):
            source = value[role]
            value[role] = -1 if source.lower() in ('off', 'none') else int(source)
        encoded = json.dumps(value, sort_keys=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                INSERT INTO setup_sync VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 1)
                ON CONFLICT (server, owner, device, workspace) DO UPDATE SET
                    cameras=excluded.cameras, generation=excluded.generation,
                    camera_at=NULL, calibration_at=NULL, pending=1
                WHERE setup_sync.cameras != excluded.cameras
            """, (*key, encoded, str(uuid.uuid4())))
            generation, = db.execute("""
                SELECT generation FROM setup_sync WHERE server=? AND owner=? AND device=? AND workspace=?
            """, key).fetchone()
        return SetupContext(*key, generation)

    def confirm(self, context, action, at):
        column = {'CAMERA': 'camera_at', 'CALIBRATION': 'calibration_at'}[action]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f"""
                UPDATE setup_sync SET {column}=?, pending=1
                WHERE server=? AND owner=? AND device=? AND workspace=? AND generation=?
                AND ({column} IS NULL OR {column} < ?)
            """, (at, *context.key, context.generation, at))

    def _current(self, context):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("""
                SELECT 1 FROM setup_sync WHERE server=? AND owner=? AND device=? AND workspace=? AND generation=?
            """, (*context.key, context.generation)).fetchone() is not None

    def flush(self, auth, device, stop):
        identity = WorkspaceProfiles.identity(auth, device)
        with closing(sqlite3.connect(self.path)) as db:
            pending = db.execute("""
                SELECT workspace, generation, camera_at, calibration_at FROM setup_sync
                WHERE server=? AND owner=? AND device=? AND pending=1
            """, identity).fetchall()
        if not pending or stop.is_set():
            return
        try:
            registered = request(auth, 'devices/current?' + urllib.parse.urlencode({'deviceId': device}))['device']
            if not registered or registered['status'] != 'ACTIVE':
                return
            key = registered['deviceKey']
            for workspace, generation, camera_at, calibration_at in pending:
                context = SetupContext(*identity, workspace, generation)
                if stop.is_set():
                    return
                try:
                    self._send(auth, key, context, camera_at, calibration_at, stop)
                except urllib.error.HTTPError as error:
                    if error.code not in (404, 409):
                        raise
                    # A moved/archived pair or superseded generation must not block other workspaces.
                    error.close()
        except (OSError, ValueError):
            # Keep the latest snapshot on disk. The normal sync timer retries after reconnect.
            return

    def _send(self, auth, key, context, camera_at, calibration_at, stop):
        if not self._current(context):
            return
        path = f'workspaces/{context.workspace}/setup'
        generation = context.generation
        active = request(auth, path + '?' + urllib.parse.urlencode({'deviceKey': key}))['technical']['generation']
        common = dict(deviceId=context.device, generation=generation)

        def send(**body):
            return request(auth, path + '/technical', {**common, **body})['generation'] == generation

        if active != generation:
            if stop.is_set() or not self._current(context) or not send(
                    action='CONFIGURE', operationId=generation, expectedGeneration=active):
                return
        for action, at in (('CAMERA', camera_at), ('CALIBRATION', calibration_at)):
            if at is None:
                continue
            operation = str(uuid.uuid5(uuid.UUID(generation), action + '/' + at))
            if stop.is_set() or not self._current(context) or not send(
                    action=action, operationId=operation, occurredAt=at):
                return
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                UPDATE setup_sync SET pending=0
                WHERE server=? AND owner=? AND device=? AND workspace=? AND generation=?
                AND camera_at IS ? AND calibration_at IS ?
            """, (*context.key, generation, camera_at, calibration_at))

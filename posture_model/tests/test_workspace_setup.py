"""Offline queue coverage without a webcam or HTTP server."""
from contextlib import closing
from threading import Event
from types import SimpleNamespace
import sqlite3

import workspace_setup
from workspace_setup import WorkspaceSetup, now


def camera(side):
    return dict(side=side, front='-1', settings={})


def test_latest_snapshot_replaces_old_camera_evidence_and_keeps_other_workspace(tmp_path, monkeypatch):
    store = WorkspaceSetup(str(tmp_path / 'setup.db'))
    auth = SimpleNamespace(base_url='http://127.0.0.1:8080', user_id='owner')
    home = store.select(auth, 'pc', 'home', camera('0'))
    office = store.select(auth, 'pc', 'office', camera('0'))
    store.confirm(home, 'CAMERA', now())
    store.confirm(home, 'CALIBRATION', now())
    store.confirm(office, 'CAMERA', now())
    assert store.select(auth, 'pc', 'home', camera('00')) == home
    home_new = store.select(auth, 'pc', 'home', camera('1'))
    assert home_new.generation != home.generation
    store.confirm(home, 'CALIBRATION', now())

    calls = []
    fail_once = True

    def request(session, path, body=None):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise OSError('Offline')
        assert session is auth
        if path.startswith('devices/current?'):
            return {'device': {'status': 'ACTIVE', 'deviceKey': 'key', 'deviceId': 'pc'}, 'workspace': None}
        if body is None:
            return {'technical': {'generation': None}}
        calls.append((path, body))
        return {'generation': body['generation']}

    monkeypatch.setattr(workspace_setup, 'request', request)
    store.flush(auth, 'pc', Event())
    assert not calls
    store.flush(auth, 'pc', Event())
    home_actions = [body for path, body in calls if '/home/' in path]
    office_actions = [body for path, body in calls if '/office/' in path]
    assert [(body['generation'], body['action']) for body in home_actions] == [(home_new.generation, 'CONFIGURE')]
    assert [(body['generation'], body['action']) for body in office_actions] == [
        (office.generation, 'CONFIGURE'), (office.generation, 'CAMERA')]
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute('SELECT sum(pending) FROM setup_sync').fetchone() == (0,)


def test_result_replay_keeps_operation_identity(tmp_path, monkeypatch):
    store = WorkspaceSetup(str(tmp_path / 'setup.db'))
    auth = SimpleNamespace(base_url='http://127.0.0.1:8080', user_id='owner')
    home = store.select(auth, 'pc', 'home', camera('0'))
    store.confirm(home, 'CALIBRATION', now())
    writes = []

    def request(session, path, body=None):
        if path.startswith('devices/current?'):
            return {'device': {'status': 'ACTIVE', 'deviceKey': 'key', 'deviceId': 'pc'}, 'workspace': None}
        if body is None:
            return {'technical': {'generation': home.generation}}
        writes.append(body)
        if len(writes) == 1:
            raise OSError('Receipt lost')
        return {'generation': home.generation}

    monkeypatch.setattr(workspace_setup, 'request', request)
    store.flush(auth, 'pc', Event())
    store.flush(auth, 'pc', Event())
    store.flush(auth, 'pc', Event())
    assert len(writes) == 2 and writes[0] == writes[1]

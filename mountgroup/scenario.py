"""失标组联动的脚本场景，供 demo 与 check_project 复用。

全部走与 HTTP 相同的 ``Application.handle`` 入口，使用独立临时库，
断言失败会抛出异常，从而让验证入口以非零码退出。
"""
import tempfile
from contextlib import closing
from pathlib import Path

from catalog.seed import load_sample
from dispatch.site import Application, open_database


def _boot_sample():
    directory = tempfile.TemporaryDirectory(prefix='tour-group-scenario-')
    path = Path(directory.name) / 'tour.sqlite3'
    app = Application(path)
    with closing(open_database(path)) as db:
        load_sample(db)
    return directory, path, app


def _call(app, method, path, fields=None):
    view = app.handle(method, path, fields or {})
    return view.status, view.data


def lifecycle_record():
    """先撤一座、两件再交被拦，撤尽后开出新单，晚证收窄并核对旧账。"""
    directory, path, app = _boot_sample()
    try:
        _, edition = _call(app, 'POST', '/editions', {'revision': 'river-1'})
        edition_id = edition['id']
        tickets = {}
        for replica in ('R1', 'R2', 'R3'):
            status, receipt = _call(app, 'POST', '/handoffs',
                                    {'edition_id': edition_id, 'replica_id': replica})
            assert status == 201, (status, receipt)
            tickets[replica] = receipt['ticket']['id']
        t1, t2, t3 = tickets['R1'], tickets['R2'], tickets['R3']

        status, group = _call(app, 'POST', '/mount-groups', {
            'handoff_ids': [t1, t2],
            'seats': [
                {'base_id': 'U1', 'pad_id': 'X', 'candidates': [t1, t2]},
                {'base_id': 'U2', 'pad_id': 'X', 'candidates': [t1, t2]},
            ],
        })
        assert status == 201, (status, group)
        gid = group['id']

        status, after_first = _call(app, 'POST', f'/mount-groups/{gid}/removals',
                                    {'base_id': 'U1', 'reason': '撤展搬回'})
        assert status == 201, (status, after_first)
        blocked_after_one = {h['handoff_id']: h['can_rehandoff']
                             for h in after_first['handoffs']}
        assert blocked_after_one == {t1: False, t2: False}, blocked_after_one

        blocked_status = {}
        for replica in ('R1', 'R2'):
            blocked_status[replica] = _call(app, 'POST', '/handoffs',
                                            {'edition_id': edition_id,
                                             'replica_id': replica})[0]
        assert blocked_status == {'R1': 409, 'R2': 409}, blocked_status

        r3_status, r3_mount = _call(app, 'POST', '/mounts',
                                    {'handoff_id': t3, 'base_id': 'U1', 'pad_id': 'X'})
        assert r3_status == 201, (r3_status, r3_mount)

        status, after_second = _call(app, 'POST', f'/mount-groups/{gid}/removals',
                                     {'base_id': 'U2', 'reason': '第二座撤回'})
        assert status == 201, (status, after_second)
        released = {h['handoff_id']: h['can_rehandoff'] for h in after_second['handoffs']}
        assert released == {t1: True, t2: True}, released

        new_tickets = {}
        for replica in ('R1', 'R2'):
            status, receipt = _call(app, 'POST', '/handoffs',
                                    {'edition_id': edition_id, 'replica_id': replica})
            assert status == 201, (status, receipt)
            new_tickets[replica] = receipt['ticket']['id']

        mount_status, r1_mount = _call(app, 'POST', '/mounts', {
            'handoff_id': new_tickets['R1'], 'base_id': 'U2', 'pad_id': 'X'})
        assert mount_status == 201, (mount_status, r1_mount)

        closeout_status, closeout = _call(app, 'POST', '/closeouts', {'exhibition': 'river'})
        assert closeout_status == 201, (closeout_status, closeout)
        frozen = closeout['mount_groups'][0]
        assert all(h['can_rehandoff'] for h in frozen['handoffs'])
        assert frozen['seats'][0]['handoff_id'] is None

        duplicate_status = _call(app, 'POST', '/handoffs',
                                 {'edition_id': edition_id, 'replica_id': 'R1'})[0]
        assert duplicate_status == 409

        # 重开服务后补报晚到实读。
        restarted = Application(path)
        status, evidence = _call(restarted, 'POST', f'/mount-groups/{gid}/evidence',
                                 {'base_id': 'U1', 'handoff_id': t2})
        assert status == 200, (status, evidence)
        determined = {seat['base_id']: seat['handoff_id'] for seat in evidence['seats']}
        assert determined == {'U1': t2, 'U2': t1}, determined

        contradiction_status, contradiction = _call(
            restarted, 'POST', f'/mount-groups/{gid}/evidence',
            {'base_id': 'U2', 'handoff_id': t2})
        assert contradiction_status == 409, (contradiction_status, contradiction)

        restart_duplicate = _call(restarted, 'POST', '/handoffs',
                                  {'edition_id': edition_id, 'replica_id': 'R1'})[0]
        assert restart_duplicate == 409

        reclaimed_status, reclaimed = _call(restarted, 'GET', f'/closeouts/{closeout["id"]}')
        assert reclaimed_status == 200
        assert reclaimed == closeout, '旧班末账未能原样重领'

        return {
            'case_id': 'G1',
            'tickets': tickets,
            'group_id': gid,
            'after_remove_U1_can_rehandoff': blocked_after_one,
            'rehandoff_blocked_status_after_one': blocked_status,
            'R3_mount_U1_status': r3_status,
            'after_remove_U2_can_rehandoff': released,
            'new_tickets': new_tickets,
            'R1_new_mount_U2_status': mount_status,
            'duplicate_R1_handoff_status': duplicate_status,
            'closeout_id': closeout['id'],
            'late_evidence_determined': determined,
            'contradictory_evidence_status': contradiction_status,
            'restart_duplicate_R1_status': restart_duplicate,
            'old_closeout_reclaimed_unchanged': reclaimed == closeout,
        }
    finally:
        directory.cleanup()


def anti_mismatch_record():
    """两种归属都合到货证据时，所有相容对应都须配片合格，否则整组拒绝。"""
    directory, path, app = _boot_sample()
    try:
        _call(app, 'POST', '/proofs', {
            'exhibition': 'river', 'revision': 'river-x', 'parent': 'river-1',
            'replicas': ['R1', 'R2', 'R3'], 'bases': ['U1', 'U2'], 'pads': ['X', 'Y'],
            'groups': [{'back': 'A', 'slot': 'u', 'banned_pads': ['Y']}]})
        _call(app, 'POST', '/proofs', {
            'exhibition': 'river', 'revision': 'river-y', 'parent': 'river-x',
            'replicas': ['R1', 'R2', 'R3'], 'bases': ['U1', 'U2'], 'pads': ['X', 'Y'],
            'groups': [{'back': 'A', 'slot': 'u', 'banned_pads': ['X']}]})
        ex = _call(app, 'POST', '/editions', {'revision': 'river-x'})[1]
        ey = _call(app, 'POST', '/editions', {'revision': 'river-y'})[1]
        t1 = _call(app, 'POST', '/handoffs',
                   {'edition_id': ex['id'], 'replica_id': 'R1'})[1]['ticket']['id']
        t2 = _call(app, 'POST', '/handoffs',
                   {'edition_id': ey['id'], 'replica_id': 'R2'})[1]['ticket']['id']

        bad_status, bad = _call(app, 'POST', '/mount-groups', {
            'handoff_ids': [t1, t2],
            'seats': [
                {'base_id': 'U1', 'pad_id': 'X', 'candidates': [t1, t2]},
                {'base_id': 'U2', 'pad_id': 'Y', 'candidates': [t1, t2]},
            ]})
        assert bad_status == 409, (bad_status, bad)
        with closing(__import__('sqlite3').connect(path)) as db:
            assert db.execute('SELECT COUNT(*) FROM mount_groups').fetchone()[0] == 0
            assert db.execute('SELECT COUNT(*) FROM base_occupancy').fetchone()[0] == 0

        good_status, good = _call(app, 'POST', '/mount-groups', {
            'handoff_ids': [t1, t2],
            'seats': [
                {'base_id': 'U1', 'pad_id': 'X', 'candidates': [t1, t2]},
                {'base_id': 'U2', 'pad_id': 'Y', 'candidates': [t2]},
            ]})
        assert good_status == 201, (good_status, good)
        seat_map = {s['base_id']: s['handoff_id'] for s in good['seats']}
        assert seat_map == {'U1': t1, 'U2': t2}, seat_map
        return {'case_id': 'G2', 'rejected_full_candidates_status': bad_status,
                'rejected_left_no_occupancy': True,
                'narrowed_success_status': good_status, 'determined': seat_map}
    finally:
        directory.cleanup()


def verify_group_linkage():
    records = [anti_mismatch_record(), lifecycle_record()]
    return records

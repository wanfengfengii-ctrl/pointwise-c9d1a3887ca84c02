from tests.support import Forms, SiteCase, group


class MountGroupCase(SiteCase):
    def setUp(self):
        super().setUp()
        self.catalog()
        self.draft()
        self.edition = self.issue()

    def tickets(self, *replicas):
        return [self.handoff(self.edition, replica) for replica in replicas]

    @staticmethod
    def seat(base='U1', pad='X', candidates=(1, 2)):
        return {'base_id': base, 'pad_id': pad, 'candidates': list(candidates)}

    def group(self, ids, seats, status=201, **kwargs):
        payload = {'handoff_ids': ids, 'seats': seats}
        return self.post('/mount-groups', payload, status=status, **kwargs)

    def full_pair(self, first=1, second=2, pad='X'):
        ids = [first, second]
        return self.group(ids, [
            self.seat('U1', pad, ids),
            self.seat('U2', pad, ids),
        ])


class TestMountGroupContract(MountGroupCase):
    def test_detail_shape_and_handoff_view(self):
        t1, t2 = self.tickets('R1', 'R2')
        created = self.full_pair(t1, t2)
        self.assertEqual({'id', 'exhibition', 'seats', 'handoffs'}, set(created))
        self.assertEqual(1, created['id'])
        self.assertEqual('river', created['exhibition'])
        self.assertEqual(2, len(created['seats']))
        self.assertEqual(2, len(created['handoffs']))
        for seat in created['seats']:
            self.assertEqual(
                {'base_id', 'slot', 'pad_id', 'candidates', 'observed_handoff_id',
                 'possible_handoff_ids', 'handoff_id', 'removal'}, set(seat))
            self.assertIsNone(seat['observed_handoff_id'])
            self.assertIsNone(seat['handoff_id'])
            self.assertIsNone(seat['removal'])
            self.assertEqual([t1, t2], seat['possible_handoff_ids'])
        for item in created['handoffs']:
            self.assertEqual(
                {'handoff_id', 'replica_id', 'edition_id', 'possible_base_ids',
                 'base_id', 'can_rehandoff'}, set(item))
            self.assertEqual(['U1', 'U2'], item['possible_base_ids'])
            self.assertIsNone(item['base_id'])
            self.assertFalse(item['can_rehandoff'])
        self.assertEqual(created, self.get(f"/mount-groups/{created['id']}"))
        receipt = self.receipt(t1)
        self.assertEqual(created['id'], receipt['group_id'])
        self.assertEqual(['U1', 'U2'], receipt['possible_base_ids'])
        self.assertIsNone(receipt['base_id'])
        self.assertFalse(receipt['can_rehandoff'])
        self.assertEqual(created['seats'], receipt['seats'])
        self.assertEqual([('U1',), ('U2',)], self.rows(
            'SELECT base_id FROM base_occupancy ORDER BY base_id'))

    def test_html_create_forms_and_actions(self):
        t1, t2 = self.tickets('R1', 'R2')
        page = Forms(self.get('/mount-groups', html=True)).get('/mount-groups', 'post')
        self.assertIn('handoff_ids', page['inputs'])
        html = self.post('/mount-groups', {
            'handoff_ids': f'{t1},{t2}',
            'seats': f'U1,X,{t1}|{t2}\nU2,X,{t1}|{t2}',
        }, form=True, html=True)
        self.assertIn('失标组 1', html)
        self.assertIn(f'href="/handoffs/{t1}"', html)
        self.assertIn('未能确认', self.get(f'/handoffs/{t1}', html=True))
        detail_html = self.get('/mount-groups/1', html=True)
        removal_form = Forms(detail_html).get('/mount-groups/1/removals', 'post')
        self.assertEqual('U1', removal_form['inputs']['base_id'])
        result = self.post('/mount-groups/1/removals',
                           {**removal_form['inputs'], 'reason': '撤展搬回'},
                           status=201, form=True, html=True)
        self.assertIn('撤展搬回', result)
        evidence_form = Forms(self.get('/mount-groups/1', html=True)).get('/mount-groups/1/evidence', 'post')
        self.assertEqual('U1', evidence_form['inputs']['base_id'])
        ev = self.post('/mount-groups/1/evidence',
                       {**evidence_form['inputs'], 'handoff_id': str(t2)},
                       status=200, form=True, html=True)
        self.assertIn('补报已收窄', ev)
        receipt_html = self.get(f'/handoffs/{t1}', html=True)
        self.assertIn('U2', receipt_html)


class TestAntiMismatch(MountGroupCase):
    def publish_xy(self):
        x = {"exhibition": "river", "revision": "river-x", "parent": "r1",
             "replicas": ["R1", "R2", "R3"], "bases": ["U1", "U2"], "pads": ["X", "Y"],
             "groups": [{"back": "A", "slot": "u", "banned_pads": ["Y"]}]}
        y = {"exhibition": "river", "revision": "river-y", "parent": "river-x",
             "replicas": ["R1", "R2", "R3"], "bases": ["U1", "U2"], "pads": ["X", "Y"],
             "groups": [{"back": "A", "slot": "u", "banned_pads": ["X"]}]}
        self.post('/proofs', x)
        self.post('/proofs', y)
        ex = self.issue('river-x')
        ey = self.issue('river-y')
        self.assertEqual(['X'], ex['groups'][0]['allowed_pads'])
        self.assertEqual(['Y'], ey['groups'][0]['allowed_pads'])
        return ex, ey

    def test_all_bijections_must_fit_then_narrow(self):
        ex, ey = self.publish_xy()
        t1 = self.handoff(ex, 'R1')
        t2 = self.handoff(ey, 'R2')
        rejected = self.group([t1, t2], [
            self.seat('U1', 'X', [t1, t2]),
            self.seat('U2', 'Y', [t1, t2]),
        ], status=409)
        self.assertIn('error', rejected)
        self.assertEqual(0, self.count('mount_groups'))
        self.assertEqual(0, self.count('base_occupancy'))
        detail = self.group([t1, t2], [
            self.seat('U1', 'X', [t1, t2]),
            self.seat('U2', 'Y', [t2]),
        ])
        u1, u2 = detail['seats']
        self.assertEqual([t1, t2], u1['candidates'])  # 原始到货候选原样保留
        self.assertEqual([t1], u1['possible_handoff_ids'])  # T2 进不了任何整组对应
        self.assertEqual(t1, u1['handoff_id'])
        self.assertEqual([t2], u2['possible_handoff_ids'])
        self.assertEqual(t2, u2['handoff_id'])
        self.assertEqual(['U1'], detail['handoffs'][0]['possible_base_ids'])
        self.assertEqual('U1', detail['handoffs'][0]['base_id'])


class TestLifecycle(MountGroupCase):
    def test_remove_one_blocks_both_then_release_and_rehandoff(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        gid = self.full_pair(t1, t2)['id']
        # 普通实装识别组内旧单与在用底座。
        self.get('/mounts', {'handoff_id': t1, 'base_id': 'U1'}, status=409)
        self.mount(t1, status=409)
        self.mount(t3, status=409)
        # 撤 U1：两件在所有相容对应里都仍有未撤座，均不可再交。
        detail = self.post(f'/mount-groups/{gid}/removals',
                           {'base_id': 'U1', 'reason': '撤展搬回'}, status=201)
        self.assertEqual(['撤展搬回'], [s['removal']['reason'] for s in detail['seats']
                                       if s['base_id'] == 'U1'])
        self.assertFalse(any(h['can_rehandoff'] for h in detail['handoffs']))
        self.handoff(self.edition, 'R1', status=409)
        self.handoff(self.edition, 'R2', status=409)
        self.mount(t1, base='U2', status=409)
        # U1 当即释放，R3 普通单可装 U1；U2 仍被组座占用。
        self.mount(t3, base='U1')
        self.assertEqual([('U1',), ('U2',)],
                         self.rows('SELECT base_id FROM base_occupancy ORDER BY base_id'))
        # 重复撤装 409。
        self.post(f'/mount-groups/{gid}/removals',
                  {'base_id': 'U1', 'reason': '再撤'}, status=409)
        # 撤 U2 后两件均可再开单。
        detail = self.post(f'/mount-groups/{gid}/removals',
                           {'base_id': 'U2', 'reason': '第二座'}, status=201)
        self.assertTrue(all(h['can_rehandoff'] for h in detail['handoffs']))
        new_r1 = self.handoff(self.edition, 'R1')
        new_r2 = self.handoff(self.edition, 'R2')
        self.mount(new_r1, base='U2')
        self.handoff(self.edition, 'R1', status=409)
        self.assertEqual(2, self.count('base_occupancy'))
        # R2 新单尚未实装，仍可正常装到空闲底座之外的 U? U1/R3、U2/R1new 均占，
        # 这里只验证它是普通在途单且没有组限制字段。
        receipt = self.receipt(new_r2)
        self.assertNotIn('group_id', receipt)

    def test_evidence_after_both_removed_and_frozen_closeout(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        gid = self.full_pair(t1, t2)['id']
        self.post(f'/mount-groups/{gid}/removals', {'base_id': 'U1', 'reason': '一撤'}, status=201)
        self.post(f'/mount-groups/{gid}/removals', {'base_id': 'U2', 'reason': '二撤'}, status=201)
        closeout = self.post('/closeouts', {'exhibition': 'river'}, status=201)
        self.assertIn('mount_groups', closeout)
        frozen = closeout['mount_groups'][0]
        self.assertEqual([t1, t2], frozen['seats'][0]['possible_handoff_ids'])
        self.assertIsNone(frozen['seats'][0]['handoff_id'])
        self.assertTrue(all(h['can_rehandoff'] for h in frozen['handoffs']))
        self.assertEqual([t3], [e['ticket']['id'] for e in closeout['categories']['pending']])
        new_r1 = self.handoff(self.edition, 'R1')
        self.handoff(self.edition, 'R2')
        self.mount(new_r1, base='U2')
        self.mount(t3, base='U1')
        self.reopen()
        ev = self.post(f'/mount-groups/{gid}/evidence',
                       {'base_id': 'U1', 'handoff_id': t2}, status=200)
        self.assertEqual(t2, ev['seats'][0]['handoff_id'])
        self.assertEqual(t1, ev['seats'][1]['handoff_id'])
        self.assertEqual('U1', ev['handoffs'][1]['base_id'])
        self.assertEqual('U2', ev['handoffs'][0]['base_id'])
        self.post(f'/mount-groups/{gid}/evidence',
                  {'base_id': 'U2', 'handoff_id': t2}, status=409)
        self.handoff(self.edition, 'R1', status=409)
        # 晚证只收窄旧组，后来的 R3/U1 与 R1 新单/U2 占用原样保留。
        occupancy = dict(self.rows(
            'SELECT o.base_id, i.handoff_id FROM base_occupancy o '
            'JOIN installations i ON i.id = o.installation_id ORDER BY o.base_id'))
        self.assertEqual({'U1': t3, 'U2': new_r1}, occupancy)
        reclaimed = self.get(f"/closeouts/{closeout['id']}")
        self.assertEqual(closeout, reclaimed)
        self.assertIsNone(reclaimed['mount_groups'][0]['seats'][0]['handoff_id'])
        later = self.post('/closeouts', {'exhibition': 'river'}, status=201)
        narrowed = later['mount_groups'][0]
        self.assertEqual(t2, narrowed['seats'][0]['handoff_id'])
        mounted_ids = [e['ticket']['id'] for e in later['categories']['mounted']]
        self.assertEqual(sorted([new_r1, t3]), sorted(mounted_ids))

    def test_single_removal_then_evidence_only_one_released(self):
        t1, t2 = self.tickets('R1', 'R2')
        gid = self.full_pair(t1, t2)['id']
        self.post(f'/mount-groups/{gid}/removals', {'base_id': 'U1', 'reason': '只撤首座'}, status=201)
        ev = self.post(f'/mount-groups/{gid}/evidence',
                       {'base_id': 'U1', 'handoff_id': t2}, status=200)
        by_id = {h['handoff_id']: h for h in ev['handoffs']}
        self.assertTrue(by_id[t2]['can_rehandoff'])
        self.assertFalse(by_id[t1]['can_rehandoff'])
        self.assertEqual(['U1'], by_id[t2]['possible_base_ids'])
        self.assertEqual(['U2'], by_id[t1]['possible_base_ids'])
        self.handoff(self.edition, 'R2', status=201)
        self.handoff(self.edition, 'R1', status=409)
        # 原号可查两种不同结论。
        self.assertTrue(self.receipt(t2)['can_rehandoff'])
        self.assertFalse(self.receipt(t1)['can_rehandoff'])

    def test_ordinary_ticket_options_avoid_group_bases(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        self.full_pair(t1, t2)
        # 普通单的选片领取也要识别仍被组占用的底座。
        self.get('/mounts', {'handoff_id': t3, 'base_id': 'U1'}, status=409)
        self.get('/mounts', {'handoff_id': t3, 'base_id': 'U2'}, status=409)
        self.mount(t3, status=409)

    def test_evidence_before_removal_then_release(self):
        t1, t2 = self.tickets('R1', 'R2')
        gid = self.full_pair(t1, t2)['id']
        ev = self.post(f'/mount-groups/{gid}/evidence',
                       {'base_id': 'U1', 'handoff_id': t2}, status=200)
        self.assertFalse(any(h['can_rehandoff'] for h in ev['handoffs']))
        detail = self.post(f'/mount-groups/{gid}/removals',
                           {'base_id': 'U1', 'reason': '先证后撤'}, status=201)
        by_id = {h['handoff_id']: h for h in detail['handoffs']}
        self.assertTrue(by_id[t2]['can_rehandoff'])
        self.assertFalse(by_id[t1]['can_rehandoff'])
        self.handoff(self.edition, 'R2', status=201)
        self.handoff(self.edition, 'R1', status=409)

    def test_mixed_closeout_keeps_ordinary_categories(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        gid = self.full_pair(t1, t2)['id']
        closeout = self.post('/closeouts', {'exhibition': 'river'}, status=201)
        self.assertEqual([t3], [e['ticket']['id'] for e in closeout['categories']['pending']])
        self.assertEqual([], closeout['categories']['mounted'])
        self.assertEqual([], closeout['categories']['removed'])
        self.assertEqual([gid], [g['id'] for g in closeout['mount_groups']])
        # 网页核对页同时出现普通单与组号。
        html = self.get(f"/closeouts/{closeout['id']}", html=True)
        self.assertIn(f'失标组号 {gid}', html)
        self.assertIn('R3', html)

    def test_evidence_idempotent_and_query_by_id(self):
        t1, t2 = self.tickets('R1', 'R2')
        gid = self.full_pair(t1, t2)['id']
        first = self.post(f'/mount-groups/{gid}/evidence',
                          {'base_id': 'U1', 'handoff_id': t1}, status=200)
        second = self.post(f'/mount-groups/{gid}/evidence',
                           {'base_id': 'U1', 'handoff_id': str(t1)}, status=200)
        self.assertEqual(first, second)
        via_query = self.get('/mount-groups', {'id': str(gid)})
        self.assertEqual(first, via_query)

    def test_three_seat_partial_ambiguity(self):
        self.post('/parts', {'kind': 'base', 'id': 'U3', 'slot': 'u',
                             'minimum': 10, 'maximum': 11})
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        detail = self.group([t1, t2, t3], [
            self.seat('U1', 'X', [t1, t2]),
            self.seat('U2', 'X', [t1, t2]),
            self.seat('U3', 'X', [t1, t2, t3]),
        ])
        by_base = {s['base_id']: s for s in detail['seats']}
        self.assertEqual([t1, t2], by_base['U1']['possible_handoff_ids'])
        self.assertEqual([t1, t2], by_base['U2']['possible_handoff_ids'])
        self.assertEqual([t3], by_base['U3']['possible_handoff_ids'])
        self.assertEqual(t3, by_base['U3']['handoff_id'])
        by_h = {h['handoff_id']: h for h in detail['handoffs']}
        self.assertEqual(['U3'], by_h[t3]['possible_base_ids'])
        self.assertEqual('U3', by_h[t3]['base_id'])
        self.assertIsNone(by_h[t1]['base_id'])


class TestGroupErrors(MountGroupCase):
    def test_format_errors_422(self):
        t1, t2 = self.tickets('R1', 'R2')
        bad_payloads = [
            {'handoff_ids': [t1], 'seats': [self.seat('U1', 'X', [t1])]},
            {'handoff_ids': list(range(1, 8)), 'seats': [self.seat()] * 7},
            {'handoff_ids': [t1, t1], 'seats': [self.seat('U1'), self.seat('U2')]},
            {'handoff_ids': [t1, t2], 'seats': [self.seat('U1')]},
            {'handoff_ids': [t1, t2], 'seats': [self.seat('U1'), self.seat('U1')]},
            {'handoff_ids': [t1, t2], 'seats': [
                self.seat('U1', candidates=[]), self.seat('U2')]},
            {'handoff_ids': [t1, t2], 'seats': [
                self.seat('U1', candidates=[t1, t1]), self.seat('U2')]},
            {'handoff_ids': [t1, t2], 'seats': [
                self.seat('U1', candidates=[999]), self.seat('U2')]},
            {'handoff_ids': ['abc', t2], 'seats': [self.seat('U1'), self.seat('U2')]},
            {'handoff_ids': [t1, t2], 'seats': ['not-an-object', self.seat('U2')]},
        ]
        for payload in bad_payloads:
            self.post('/mount-groups', payload, status=422)
        self.assertEqual(0, self.count('mount_groups'))

    def test_not_found_cases(self):
        t1, t2 = self.tickets('R1', 'R2')
        self.get('/mount-groups/999', status=404)
        self.get('/mount-groups/abc', status=404)
        self.post('/mount-groups/999/removals', {'base_id': 'U1', 'reason': 'x'}, status=404)
        self.post('/mount-groups/999/evidence',
                  {'base_id': 'U1', 'handoff_id': t1}, status=404)
        self.group([t1, 999], [self.seat('U1', candidates=[t1, 999]),
                               self.seat('U2', candidates=[999])], status=404)
        self.group([t1, t2], [self.seat('U9'), self.seat('U2')], status=404)
        gid = self.full_pair(t1, t2)['id']
        self.post(f'/mount-groups/{gid}/removals',
                  {'base_id': 'U9', 'reason': 'x'}, status=404)
        self.post(f'/mount-groups/{gid}/evidence',
                  {'base_id': 'U9', 'handoff_id': t1}, status=404)
        self.post(f'/mount-groups/{gid}/evidence',
                  {'base_id': 'U1', 'handoff_id': 999}, status=404)

    def test_no_correspondence_conflict(self):
        t1, t2 = self.tickets('R1', 'R2')
        self.group([t1, t2], [self.seat('U1', candidates=[t1]),
                              self.seat('U2', candidates=[t1])], status=409)
        self.assertEqual(0, self.count('mount_groups'))

    def test_occupied_base_conflict(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        self.mount(t3, base='U1')
        self.group([t1, t2], [self.seat('U1'), self.seat('U2')], status=409)
        self.assertEqual(0, self.count('mount_groups'))

    def test_inactive_parts_conflict(self):
        t1, t2 = self.tickets('R1', 'R2')
        self.post('/parts/availability', {'kind': 'base', 'id': 'U2', 'active': False}, status=200)
        self.group([t1, t2], [self.seat('U1'), self.seat('U2')], status=409)
        self.post('/parts/availability', {'kind': 'base', 'id': 'U2', 'active': True}, status=200)
        self.post('/parts/availability', {'kind': 'pad', 'id': 'X', 'active': False}, status=200)
        self.group([t1, t2], [self.seat('U1', 'X'), self.seat('U2', 'X')], status=409)
        self.assertEqual(0, self.count('mount_groups'))

    def test_cross_exhibition_and_duplicate_group(self):
        river1, river2 = self.tickets('R1', 'R2')
        self.draft('coast-1', exhibition='coast', groups=[group('B', 'u')])
        coast_edition = self.issue('coast-1')
        other = self.handoff(coast_edition, 'R4')
        self.group([river1, other], [self.seat('U1', candidates=[river1, other]),
                                     self.seat('U2', candidates=[river1, other])], status=409)
        gid = self.full_pair(river1, river2)['id']
        river3 = self.handoff(self.edition, 'R3')
        self.group([river1, river3], [self.seat('U1', candidates=[river1, river3]),
                                      self.seat('U2', candidates=[river1, river3])], status=409)
        self.get(f'/mount-groups/{gid}')

    def test_evidence_existing_but_outside_group_is_conflict(self):
        t1, t2, t3 = self.tickets('R1', 'R2', 'R3')
        gid = self.full_pair(t1, t2)['id']
        # R3 的单真实存在但不是本组原单：归为矛盾补报 409，而非记录缺失 404。
        self.post(f'/mount-groups/{gid}/evidence',
                  {'base_id': 'U1', 'handoff_id': t3}, status=409)
        self.assertIsNone(self.get(f'/mount-groups/{gid}')['seats'][0]['observed_handoff_id'])

    def test_plain_closeout_shape_unchanged(self):
        self.tickets('R1')
        closeout = self.post('/closeouts', {'exhibition': 'river'}, status=201)
        self.assertEqual({'id', 'exhibition', 'categories'}, set(closeout))

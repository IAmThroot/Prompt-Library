"""Tests for v1.2 features: health/WAL diagnostics, versions, search, compare, duplicates, and restore faults."""
from pathlib import Path
import json
import time
import unittest
from unittest.mock import patch

import test_library as base
import test_routes as adapters
from test_features import archives, db, library, load

insights = load('insights')


class V12Tests(unittest.TestCase):
    setUp = base.StorageTests.setUp
    tearDown = base.StorageTests.tearDown
    run_async = adapters.RouteTests.run_async

    def test_lock_stats_health_and_wal_checkpoint(self):
        db.save_prompt({'positive': 'health check prompt'})
        info = db.health(check_integrity=True)
        self.assertEqual(info['integrity_check'], 'ok')
        self.assertEqual(info['foreign_key_issues'], 0)
        self.assertEqual(info['counts']['prompts'], 1)
        self.assertGreater(info['lock']['acquisitions'], 0)
        self.assertIn('wal_bytes', info)
        self.assertIn('thumbs_bytes', info)
        cp = db.checkpoint_wal()
        self.assertIn('busy', cp)
        self.assertIn('checkpointed', cp)

    def test_prompt_version_history_and_restore(self):
        pid, _ = db.save_prompt({'positive': 'original prompt', 'negative': 'bad'}, title='v1', tags='alpha')
        db.update_prompt(pid, {'positive': 'edited prompt', 'title': 'v2', 'tags': 'beta'})
        versions = db.prompt_versions(pid)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]['positive'], 'original prompt')
        self.assertEqual(versions[0]['title'], 'v1')
        db.restore_prompt_version(pid, versions[0]['id'])
        current = db.list_prompts()['items'][0]
        self.assertEqual(current['positive'], 'original prompt')
        self.assertEqual(current['title'], 'v1')
        self.assertEqual(len(db.prompt_versions(pid)), 2)

    def test_advanced_metadata_filters(self):
        now = time.time()
        p1, _ = db.save_prompt({'positive': 'mountain lake'})
        p2, _ = db.save_prompt({'positive': 'city neon'})
        with db.db() as conn:
            conn.execute('UPDATE prompts SET meta=?, last_seen=? WHERE id=?',
                         (json.dumps({'model': 'flux_dev.safetensors', 'lora': 'film_grain',
                                      'sampler': 'euler', 'scheduler': 'normal', 'seed': 12345,
                                      'resolution': '1024x1024'}), now - 100, p1))
            conn.execute('UPDATE prompts SET meta=?, last_seen=? WHERE id=?',
                         (json.dumps({'model': 'sdxl_base.safetensors', 'sampler': 'dpmpp_2m',
                                      'seed': 67890, 'resolution': '1280x720'}), now, p2))
        self.assertEqual([r['id'] for r in db.list_prompts(model='flux_dev')['items']], [p1])
        self.assertEqual([r['id'] for r in db.list_prompts(lora='film_grain')['items']], [p1])
        self.assertEqual([r['id'] for r in db.list_prompts(sampler='dpmpp_2m')['items']], [p2])
        self.assertEqual([r['id'] for r in db.list_prompts(seed='12345')['items']], [p1])
        self.assertEqual([r['id'] for r in db.list_prompts(resolution='1280x720')['items']], [p2])
        self.assertEqual([r['id'] for r in db.list_prompts(date_from=now - 50)['items']], [p2])
        self.assertEqual([r['id'] for r in db.list_prompts(date_to=now - 50)['items']], [p1])

    def test_duplicate_detection_and_compare(self):
        p1, _ = db.save_prompt({'positive': 'sunset over misty ocean cliffs dramatic lighting', 'negative': 'blur'})
        p2, _ = db.save_prompt({'positive': 'sunset over misty ocean cliffs golden lighting', 'negative': 'blur'})
        p3, _ = db.save_prompt({'positive': 'minimal geometric vector logo blue square', 'negative': 'text'})
        with db.db() as conn:
            conn.execute('UPDATE prompts SET meta=? WHERE id=?', (json.dumps({'seed': 777, 'model': 'flux'}), p1))
            conn.execute('UPDATE prompts SET meta=? WHERE id=?', (json.dumps({'seed': 777, 'model': 'sdxl'}), p2))
        dupes = insights.find_duplicates(threshold=0.7)
        self.assertEqual(len(dupes['pairs']), 1)
        self.assertEqual({dupes['pairs'][0]['left_id'], dupes['pairs'][0]['right_id']}, {p1, p2})
        self.assertEqual(len(dupes['shared_seeds']), 1)
        self.assertEqual(dupes['shared_seeds'][0]['seed'], '777')

        cmp_data = insights.compare_entries(p1, p2)
        self.assertGreater(cmp_data['similarity']['positive'], 0.7)
        self.assertEqual(cmp_data['similarity']['negative'], 1.0)
        self.assertTrue(any(row['key'] == 'model' and row['changed'] for row in cmp_data['meta_diff']))
        self.assertNotEqual(p3, cmp_data['left']['id'])

    def test_v12_routes(self):
        p1, _ = db.save_prompt({'positive': 'route prompt alpha beta gamma'})
        p2, _ = db.save_prompt({'positive': 'route prompt alpha beta delta'})
        db.update_prompt(p1, {'positive': 'route prompt alpha beta gamma updated'})
        self.assertEqual(self.run_async(adapters.routes.health(adapters.Request(query={'integrity': '1'}))).data['integrity_check'], 'ok')
        self.assertIn('checkpointed', self.run_async(adapters.routes.health_checkpoint(adapters.Request())).data)
        versions = self.run_async(adapters.routes.prompt_versions(adapters.Request(id=p1))).data['items']
        self.assertEqual(len(versions), 1)
        self.assertTrue(self.run_async(adapters.routes.restore_prompt_version(
            adapters.Request(id=p1, version_id=versions[0]['id']))).data['ok'])
        self.assertIn('pairs', self.run_async(adapters.routes.duplicates(adapters.Request(query={'threshold': '0.5'}))).data)
        cmp_res = self.run_async(adapters.routes.compare(adapters.Request(query={'left': p1, 'right': p2})))
        self.assertEqual(cmp_res.status, 200)
        self.assertEqual(self.run_async(adapters.routes.compare(adapters.Request(query={}))).status, 400)

    def test_restore_fault_injection_during_preview_replacement(self):
        from PIL import Image
        pid = db.save_prompt({'positive': 'before restore'})[0]
        thumb = Path(db.thumb_path(pid))
        with Image.new('RGB', (8, 8), 'green') as image:
            image.save(thumb, 'JPEG')
        original_bytes = thumb.read_bytes()
        safety = archives.create_backup()
        catalog = archives.list_backups()
        archives.restore_recovery.begin(safety, catalog)
        # Simulate crash leaving preview missing while journal exists.
        thumb.unlink()
        real_write = Path.write_bytes
        failed = {'once': False}
        def flaky_write(self_path, data):
            if self_path == thumb and not failed['once']:
                failed['once'] = True
                raise OSError('simulated disk fault during preview write')
            return real_write(self_path, data)
        with patch.object(Path, 'write_bytes', flaky_write):
            with self.assertRaisesRegex(OSError, 'simulated disk fault'):
                archives.restore_recovery.recover()
        self.assertTrue(archives.restore_recovery.journal_path().exists())
        self.assertTrue(db._blocked_for_recovery)
        # Retry recovery after fault clears: must succeed and restore preview.
        self.assertTrue(archives.restore_recovery.recover())
        self.assertFalse(db._blocked_for_recovery)
        self.assertFalse(archives.restore_recovery.journal_path().exists())
        self.assertEqual(thumb.read_bytes(), original_bytes)

    def test_selection_accepts_advanced_filters_and_rejects_nonfinite_dates(self):
        p1, _ = db.save_prompt({'positive': 'filter select one'})
        p2, _ = db.save_prompt({'positive': 'filter select two'})
        with db.db() as conn:
            conn.execute('UPDATE prompts SET meta=? WHERE id=?', (json.dumps({'model': 'flux_dev', 'sampler': 'euler'}), p1))
            conn.execute('UPDATE prompts SET meta=? WHERE id=?', (json.dumps({'model': 'sdxl_base', 'sampler': 'dpmpp'}), p2))
        sel = {'filters': {'model': 'flux_dev'}}
        library.validate_selection(sel)
        self.assertEqual(library.selected_ids(sel), [p1])
        # Key-aware matching must not cross-match sampler="euler" when filtering by model="euler".
        self.assertEqual(db.list_prompts(model='euler')['items'], [])
        for bad in (float('nan'), float('inf'), float('-inf'), True, '2026-01-01'):
            with self.assertRaises(ValueError):
                library.validate_selection({'filters': {'date_from': bad}})

    def test_prompt_versions_capped_at_max(self):
        pid, _ = db.save_prompt({'positive': 'v0'})
        for i in range(1, db.MAX_PROMPT_VERSIONS + 10):
            db.update_prompt(pid, {'positive': f'v{i}'})
        self.assertEqual(len(db.prompt_versions(pid)), db.MAX_PROMPT_VERSIONS)

    def test_exact_duplicates_with_common_tokens_and_diff_truncation(self):
        # Insert 105 prompts sharing "cinematic portrait lighting", plus one exact normalized duplicate.
        with db.db() as conn:
            now = time.time()
            for i in range(105):
                conn.execute(
                    "INSERT INTO prompts(hash,title,positive,negative,created_at,updated_at,last_seen) VALUES (?,?,?,?,?,?,?)",
                    (f'common-{i}', f'p{i}', f'cinematic portrait lighting {i}', '', now, now, now))
            conn.execute(
                "INSERT INTO prompts(hash,title,positive,negative,created_at,updated_at,last_seen) VALUES (?,?,?,?,?,?,?)",
                ('exact-a', 'exact a', 'cinematic portrait lighting', '', now, now, now))
            conn.execute(
                "INSERT INTO prompts(hash,title,positive,negative,created_at,updated_at,last_seen) VALUES (?,?,?,?,?,?,?)",
                ('exact-b', 'exact b', '  Cinematic   Portrait  Lighting  ', '', now, now, now))
        dupes = insights.find_duplicates(threshold=0.75, scan_limit=200)
        self.assertTrue(any(p['exact'] and {'exact a', 'exact b'} == {p['left_title'], p['right_title']} for p in dupes['pairs']))

        big_a, _ = db.save_prompt({'positive': 'a' * (insights.MAX_DIFF_CHARS + 100)})
        big_b, _ = db.save_prompt({'positive': 'b' * (insights.MAX_DIFF_CHARS + 100)})
        self.assertTrue(insights.compare_entries(big_a, big_b)['diff_truncated'])

    def test_route_security_helpers(self):
        self.assertIsNone(adapters.routes._float_or_none('nan'))
        self.assertIsNone(adapters.routes._float_or_none('inf'))
        self.assertEqual(adapters.routes._float_or_none('123.5'), 123.5)
        self.assertNotIn('/home/user/secret', adapters.routes._safe_error(ValueError('Failed at /home/user/secret/file.db')))
        request = adapters.Request({'positive': 'ok'})
        request.content_length = -1
        with self.assertRaises(Exception):
            self.run_async(adapters.routes._body(request))

    def test_merge_duplicates_and_reclaim_space(self):
        p1, _ = db.save_prompt({'positive': 'keep this prompt'}, title='', tags='alpha, beta', notes='first note')
        p2, _ = db.save_prompt({'positive': 'remove this duplicate'}, title='Recovered Title', tags='beta, gamma', notes='second note')
        cid = library.collection_save('Curated')
        library.bulk({'ids': [p2]}, 'collection_add', cid)
        db.update_prompt(p2, {'favorite': True})

        res = self.run_async(adapters.routes.merge_duplicates(adapters.Request({'keep_id': p1, 'remove_id': p2})))
        self.assertEqual(res.status, 200)
        self.assertEqual(res.data, {'keep_id': p1, 'removed_id': p2, 'relinked': True})
        merged = db.list_prompts()['items']
        self.assertEqual(len(merged), 1)
        item = merged[0]
        self.assertEqual(item['id'], p1)
        self.assertEqual(item['title'], 'Recovered Title')
        self.assertEqual(item['tags'], 'alpha, beta, gamma')
        self.assertIn('first note', item['notes'])
        self.assertIn('second note', item['notes'])
        self.assertEqual(item['favorite'], 1)
        self.assertEqual([r['id'] for r in db.list_prompts(collection=cid)['items']], [p1])
        self.assertEqual(self.run_async(adapters.routes.merge_duplicates(adapters.Request({'keep_id': p1, 'remove_id': p1}))).status, 400)

        reclaim = self.run_async(adapters.routes.health_reclaim(adapters.Request())).data
        self.assertIn('before_bytes', reclaim)
        self.assertIn('after_bytes', reclaim)
        self.assertIn('reclaimed_bytes', reclaim)

    def test_merge_relinks_provenance_and_saves_undo_version(self):
        p1, _ = db.save_prompt({'positive': 'keeper prompt'}, tags='keep')
        p2, _ = db.save_prompt({'positive': 'duplicate prompt'}, tags='dup')
        with db.db() as conn:
            wid = library.store_workflow(conn, {'nodes': []}, None)
            library.link_workflow(conn, p2, wid)
            db.record_file(conn, 'dup.png', p2, 'image', 100.0, 1234, result={'positive': 'duplicate prompt'})
        result = insights.merge_duplicates(p1, p2, relink=True)
        self.assertTrue(result['relinked'])
        # Keeper snapshot was saved before merge so it can be undone via version history.
        versions = db.prompt_versions(p1)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]['tags'], 'keep')
        # Files, generations, and workflows now belong to p1.
        with db.db() as conn:
            self.assertEqual(conn.execute('SELECT prompt_id FROM files WHERE path=?', ('dup.png',)).fetchone()[0], p1)
            self.assertEqual(conn.execute('SELECT prompt_id FROM generations WHERE path=?', ('dup.png',)).fetchone()[0], p1)
            self.assertEqual(conn.execute('SELECT prompt_id FROM prompt_workflows WHERE workflow_id=?', (wid,)).fetchone()[0], p1)

    def test_restore_fault_before_finish_and_during_catalog_rewrite(self):
        from PIL import Image
        pid = db.save_prompt({'positive': 'journal test'})[0]
        thumb = Path(db.thumb_path(pid))
        with Image.new('RGB', (8, 8), 'blue') as image:
            image.save(thumb, 'JPEG')
        safety = archives.create_backup()
        catalog = archives.list_backups()
        archives.restore_recovery.begin(safety, catalog)
        # Crash before finish(): previews already match, stale journal left on disk.
        with patch.object(archives.restore_recovery, 'finish', side_effect=OSError('crash before finish')):
            with self.assertRaisesRegex(OSError, 'crash before finish'):
                archives.restore_recovery.recover()
        self.assertTrue(archives.restore_recovery.journal_path().exists())
        self.assertTrue(db._blocked_for_recovery)
        # Next startup recovers idempotently and removes the stale journal.
        self.assertTrue(archives.restore_recovery.recover())
        self.assertFalse(archives.restore_recovery.journal_path().exists())
        self.assertFalse(db._blocked_for_recovery)

    def test_composite_indexes_exist(self):
        with db.db() as conn:
            indexes = {r[1] for r in conn.execute("SELECT type, name FROM sqlite_master WHERE type='index'")}
        self.assertIn('idx_generations_prompt_mtime', indexes)
        self.assertIn('idx_prompts_last_seen', indexes)


if __name__ == '__main__':
    unittest.main()

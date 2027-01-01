"""Local updates run against disposable repositories and isolated plugin stores."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bin'))
import harness_cli as hc
import harness_plugins as hp
from tests.test_genaudio_plugin import plugin_workspace, GENAUDIO_DIR


def git(repo, *args):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def write(repo, rel, data):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


class LocalHarnessUpdates(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source, self.target = root / 'dev', root / 'personal'
        self.source.mkdir()
        git(self.source, 'init', '-b', 'master')
        self.configure(self.source)
        write(self.source, 'app.txt', 'base\n')
        write(self.source, 'delete.txt', 'remove me\n')
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', 'base')
        git(root, 'clone', str(self.source), str(self.target))
        self.configure(self.target)
        git(self.target, 'switch', '-c', 'personal')
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(hc, 'ENV_FILE', root / 'settings.env'))
        self.stack.enter_context(mock.patch.object(hc, 'UPDATE_CHECK_CACHE_FILE', root / 'cache.json'))
        self.refresh = self.stack.enter_context(mock.patch.object(hp, 'refresh_local_plugins', return_value=[]))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def configure(self, repo):
        git(repo, 'config', 'user.email', 'local@example.invalid')
        git(repo, 'config', 'user.name', 'Local Update Test')

    def update(self, **kwargs):
        return hc.update_harness(self.target, auto_confirm=True, source=str(self.source), **kwargs)

    def commit(self, message='change'):
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', message)

    def dirty(self):
        write(self.source, 'app.txt', 'dirty\n')
        write(self.source, 'plugins/genaudio/new.py', 'audio = True\n').chmod(0o755)
        (self.source / 'delete.txt').unlink()

    def test_committed_local_and_origin_updates_without_network(self):
        write(self.source, 'app.txt', 'committed\n')
        self.commit()
        origin = git(self.target, 'remote', 'get-url', 'origin')
        self.assertTrue(self.update(include_working_tree=False)[0])
        self.assertEqual((self.target / 'app.txt').read_text(), 'committed\n')
        self.assertEqual(git(self.target, 'remote', 'get-url', 'origin'), origin)
        self.assertTrue(hc.update_harness(self.target, auto_confirm=True)[0])
        self.refresh.assert_called_with(self.target)

    def test_dirty_idempotence_and_transition_to_committed(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        state = hc._read_sync_state(self.target)
        self.assertEqual(set(state['overlaid_files']), {'app.txt'})
        self.assertEqual(set(state['created_files']), {'plugins/genaudio/new.py'})
        self.assertEqual(state['deleted_tracked'], ['delete.txt'])
        self.assertEqual((self.target / 'plugins/genaudio/new.py').stat().st_mode & 0o777, 0o755)
        self.assertFalse((self.target / 'delete.txt').exists())
        ok, message = self.update()
        self.assertTrue(ok, message)
        self.assertIn('unchanged', message)
        self.commit()
        self.assertTrue(self.update()[0])
        self.assertFalse(hc._sync_state_path(self.target).exists())
        self.assertEqual(git(self.target, 'status', '--porcelain'), '')
        self.refresh.assert_called()

    def test_hand_edit_and_custom_agent_collision(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        write(self.target, 'app.txt', 'my edits\n')
        ok, message = self.update()
        self.assertFalse(ok)
        self.assertIn('app.txt', message)
        self.assertEqual((self.target / 'app.txt').read_text(), 'my edits\n')

    def test_untracked_agent_collision(self):
        rel = '.opencode/agents/friend.md'
        write(self.source, rel, 'incoming')
        write(self.target, rel, 'mine')
        ok, message = self.update()
        self.assertFalse(ok)
        self.assertIn('friend.md', message)
        self.assertEqual((self.target / rel).read_text(), 'mine')
        self.assertFalse(hc._sync_state_path(self.target).exists())

    def test_paths_secrets_generated_files_and_symlinks(self):
        for rel in ('../escape', '/tmp/escape', 'a/../../escape', 'a\\..\\escape', '.git/config',
                    '.env', 'a/.env.secret', '__pycache__/x.pyc', '.opencode/agents/plg-x.md',
                    '.opencode/skills/plg-x/SKILL.md'):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                hc._sync_path(self.source, rel)
        write(self.source, '.env', 'SECRET')
        (self.source / 'secret-alias.txt').symlink_to('.env')
        (self.source / 'git-alias').symlink_to('.git', target_is_directory=True)
        with self.assertRaises(ValueError):
            hc._sync_path(self.source, 'git-alias/config')
        write(self.source, '.env.private', 'SECRET')
        write(self.source, '.env.example', 'EXAMPLE')
        write(self.source, '.opencode/agents/plg-demo.md', 'generated')
        (self.source / 'escaped').symlink_to(Path(self.temp.name) / 'settings.env')
        self.assertTrue(self.update()[0])
        self.assertFalse((self.target / '.env').exists())
        self.assertFalse((self.target / 'secret-alias.txt').exists())
        self.assertFalse((self.target / '.env.private').exists())
        self.assertTrue((self.target / '.env.example').exists())
        self.assertFalse((self.target / '.opencode/agents/plg-demo.md').exists())
        state = hc._read_sync_state(self.target)
        state['created_files']['../escape'] = 'bad'
        hc._sync_state_path(self.target).write_text(json.dumps(state))
        self.assertFalse(self.update()[0])

    def test_personal_commits_and_custom_agent_survive(self):
        write(self.target, 'personal.txt', 'mine')
        git(self.target, 'add', '.')
        git(self.target, 'commit', '-m', 'personal work')
        personal = git(self.target, 'rev-parse', 'HEAD')
        write(self.target, '.opencode/agents/friend.md', 'friend')
        write(self.source, 'app.txt', 'upstream')
        self.commit()
        self.assertTrue(self.update()[0])
        git(self.target, 'merge-base', '--is-ancestor', personal, 'HEAD')
        self.assertEqual((self.target / 'personal.txt').read_text(), 'mine')
        self.assertEqual((self.target / '.opencode/agents/friend.md').read_text(), 'friend')

    def test_cancel_and_merge_failure_preserve_prior_overlay(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        before = hc._sync_state_path(self.target).read_bytes()
        write(self.source, 'next.txt', 'next')
        self.commit()
        with mock.patch.object(hc, '_confirm', return_value=False):
            ok, _ = hc.update_harness(self.target, source=str(self.source))
        self.assertFalse(ok)
        self.assertEqual(hc._sync_state_path(self.target).read_bytes(), before)
        run = hc._run_git
        def fail(repo, *args):
            if args[0] == 'merge' and '--abort' not in args:
                return subprocess.CompletedProcess(args, 1, '', 'injected merge failure')
            return run(repo, *args)
        with mock.patch.object(hc, '_run_git', side_effect=fail):
            self.assertFalse(self.update()[0])
        self.assertEqual(json.loads(hc._sync_state_path(self.target).read_text()), json.loads(before))
        self.assertEqual((self.target / 'app.txt').read_text(), 'dirty\n')
        self.assertTrue((self.target / 'plugins/genaudio/new.py').exists())
        self.assertFalse((self.target / 'delete.txt').exists())

    def test_actual_merge_conflict_restores_overlay(self):
        write(self.target, 'app.txt', 'personal conflict\n')
        git(self.target, 'add', '.')
        git(self.target, 'commit', '-m', 'personal conflict')
        write(self.source, 'overlay.txt', 'overlay')
        self.assertTrue(self.update()[0])
        write(self.source, 'app.txt', 'upstream conflict\n')
        self.commit()
        self.assertFalse(self.update(include_working_tree=False)[0])
        self.assertEqual((self.target / 'app.txt').read_text(), 'personal conflict\n')
        self.assertEqual((self.target / 'overlay.txt').read_text(), 'overlay')
        self.assertFalse((self.target / '.git/MERGE_HEAD').exists())

    def test_env_check_detects_dirty_and_clean_transition(self):
        hc.update_env_vars({'UPDATE_SOURCE': str(self.source), 'UPDATE_LOCAL_WORKING_TREE': 'true'})
        self.assertEqual(hc.load_env_vars()['UPDATE_SOURCE'], str(self.source))
        self.assertEqual(hc.check_for_updates(self.target, force=True)['status'], 'up_to_date')
        self.dirty()
        self.assertEqual(hc.check_for_updates(self.target, force=True)['status'], 'update_available')
        self.assertTrue(hc.update_harness(self.target, auto_confirm=True)[0])
        self.assertEqual(hc.check_for_updates(self.target, force=True)['status'], 'up_to_date')
        write(self.source, 'app.txt', 'changed again')
        self.assertEqual(hc.check_for_updates(self.target)['status'], 'update_available')
        hc.update_env_vars({'UPDATE_LOCAL_WORKING_TREE': 'false'})
        self.assertTrue(hc.update_harness(self.target, auto_confirm=True)[0])
        self.assertEqual((self.target / 'app.txt').read_text(), 'base\n')

    def test_cli_flags(self):
        with mock.patch.object(hc, 'update_harness', return_value=(True, 'ok')) as update:
            self.assertEqual(hc.main(['update', '--yes', '--source', str(self.source), '--target', str(self.target), '--working-tree']), 0)
            update.assert_called_with(auto_confirm=True, source=str(self.source), target=self.target, include_working_tree=True)
            self.assertEqual(hc.main(['--source=' + str(self.source), '--yes', '--target', str(self.target), '--working-tree', '--pause-on-error', 'update']), 0)
            update.assert_called_with(auto_confirm=True, source=str(self.source), target=self.target, include_working_tree=True)
            hc.main(['update', '--committed-only'])
            self.assertFalse(update.call_args.kwargs['include_working_tree'])
        self.dirty()
        self.assertEqual(hc.main(['update', '--yes', '--source', str(self.source), '--target', str(self.target), '--committed-only']), 0)
        self.assertFalse((self.target / 'plugins/genaudio/new.py').exists())

    def test_validation_and_file_url(self):
        for source in ('http://example.invalid/repo', str(self.source / 'missing')):
            self.assertFalse(hc.update_harness(self.target, auto_confirm=True, source=source)[0])
        self.assertTrue(hc.update_harness(self.target, auto_confirm=True, source=self.source.as_uri())[0])

    def test_push_local_flag_uses_separate_install(self):
        fake_home = Path(self.temp.name) / 'home'
        install = fake_home / '.local/share/harness-personal'
        install.parent.mkdir(parents=True)
        install.symlink_to(self.target, target_is_directory=True)
        with mock.patch.object(hc.Path, 'home', return_value=fake_home), mock.patch.object(hc, 'WORKSPACE', self.source), mock.patch.object(hc, 'update_harness', return_value=(True, 'ok')) as update:
            self.assertEqual(hc.main(['update', '--push-local', '--yes']), 0)
            update.assert_called_with(auto_confirm=True, source=str(self.source), target=install, include_working_tree=None)
            self.assertEqual(hc.main(['--pause-on-error', 'update', '--push-local', '--yes']), 0)
            update.assert_called_with(auto_confirm=True, source=str(self.source), target=install, include_working_tree=None)
            self.assertEqual(hc.main(['--pause-on-error', 'update', '--source', str(self.source), '--target', str(self.target), '--working-tree', '--yes']), 0)
            update.assert_called_with(auto_confirm=True, source=str(self.source), target=self.target, include_working_tree=True)
            self.assertEqual(hc.main(['--pause-on-error', 'update', '--committed-only', '--yes']), 0)
            self.assertFalse(update.call_args.kwargs['include_working_tree'])

    def test_bare_source_and_target_symlink_guard(self):
        bare = Path(self.temp.name) / 'bare.git'
        git(Path(self.temp.name), 'clone', '--bare', str(self.source), str(bare))
        self.assertTrue(hc.update_harness(self.target, auto_confirm=True, source=str(bare))[0])
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        (self.target / 'linked').symlink_to(outside, target_is_directory=True)
        write(self.source, 'linked/new.txt', 'incoming')
        self.assertFalse(self.update()[0])
        self.assertFalse((outside / 'new.txt').exists())

    def test_partial_overlay_write_failure_restores_prior_state(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        prior = hc._read_sync_state(self.target)
        write(self.source, 'app.txt', 'new version')
        write(self.source, 'new.txt', 'another')
        writer = hc._write_sync_file
        failed = False
        def fail_once(path, data, mode):
            nonlocal failed
            if path.name == 'new.txt' and not failed:
                failed = True
                raise OSError('injected write failure')
            return writer(path, data, mode)
        with mock.patch.object(hc, '_write_sync_file', side_effect=fail_once):
            self.assertFalse(self.update()[0])
        self.assertEqual(hc._read_sync_state(self.target), prior)
        self.assertEqual((self.target / 'app.txt').read_text(), 'dirty\n')
        self.assertFalse((self.target / 'new.txt').exists())

    def test_staged_rename_deletes_original(self):
        git(self.source, 'mv', 'app.txt', 'renamed.txt')
        self.assertTrue(self.update()[0])
        self.assertFalse((self.target / 'app.txt').exists())
        self.assertEqual((self.target / 'renamed.txt').read_text(), 'base\n')

    def test_same_content_personal_commit_is_not_a_conflict(self):
        write(self.target, 'app.txt', 'shared change\n')
        git(self.target, 'add', '.')
        git(self.target, 'commit', '-m', 'personal change')
        write(self.source, 'app.txt', 'shared change\n')
        self.assertTrue(self.update()[0])
        self.assertEqual((self.target / 'app.txt').read_text(), 'shared change\n')

    def test_confirmation_rechecks_files_before_removing_overlay(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        prior = hc._read_sync_state(self.target)
        def edit_during_prompt(*args, **kwargs):
            write(self.target, 'plugins/genaudio/new.py', 'concurrent hand edit')
            return True
        with mock.patch.object(hc, '_confirm', side_effect=edit_during_prompt):
            self.assertFalse(hc.update_harness(self.target, source=str(self.source))[0])
        self.assertEqual((self.target / 'plugins/genaudio/new.py').read_text(), 'concurrent hand edit')
        self.assertEqual(hc._read_sync_state(self.target), prior)

    def test_write_failure_after_merge_restores_head_and_overlay(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        prior = hc._read_sync_state(self.target)
        pre_head = git(self.target, 'rev-parse', 'HEAD')
        write(self.target, '.opencode/agents/friend.md', 'keep friend')
        # Commit only this file; the previous source overlay remains uncommitted.
        write(self.source, 'committed.txt', 'new commit')
        git(self.source, 'add', 'committed.txt')
        git(self.source, 'commit', '-m', 'committed update')
        write(self.source, 'z-fail.txt', 'new overlay')
        writer = hc._write_sync_file
        def fail(path, data, mode):
            if path.name == 'z-fail.txt':
                raise OSError('injected post-merge failure')
            return writer(path, data, mode)
        with mock.patch.object(hc, '_write_sync_file', side_effect=fail):
            self.assertFalse(self.update()[0])
        self.assertEqual(git(self.target, 'rev-parse', 'HEAD'), pre_head)
        self.assertEqual(hc._read_sync_state(self.target), prior)
        self.assertEqual((self.target / 'app.txt').read_text(), 'dirty\n')
        self.assertTrue((self.target / 'plugins/genaudio/new.py').exists())
        self.assertFalse((self.target / 'delete.txt').exists())
        self.assertFalse((self.target / 'committed.txt').exists())
        self.assertFalse((self.target / 'z-fail.txt').exists())
        self.assertEqual((self.target / '.opencode/agents/friend.md').read_text(), 'keep friend')

    def test_journal_survives_interruption_and_recovers(self):
        self.dirty()
        self.assertTrue(self.update()[0])
        prior = hc._read_sync_state(self.target)
        write(self.source, 'new-overlay.txt', 'incoming')
        real_clear = hc._clear_overlay
        def interrupted(repo, state):
            journal = hc._read_sync_state(repo)
            self.assertTrue(journal['in_progress'])
            self.assertEqual(journal['previous_state'], prior)
            self.assertEqual(set(journal['paths']), {'app.txt', 'delete.txt', 'plugins/genaudio/new.py', 'new-overlay.txt'})
            real_clear(repo, state)
            raise KeyboardInterrupt('simulated termination')
        # Suppress the normal exception rollback to simulate process termination.
        with mock.patch.object(hc, '_clear_overlay', side_effect=interrupted), mock.patch.object(hc, '_write_sync_file', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.update()
        self.assertTrue(hc._read_sync_state(self.target)['in_progress'])
        self.assertTrue(self.update()[0])
        self.assertFalse(hc._read_sync_state(self.target).get('in_progress'))
        self.assertEqual((self.target / 'new-overlay.txt').read_text(), 'incoming')
        self.assertEqual((self.target / 'app.txt').read_text(), 'dirty\n')

    def test_gui_update_confirmation_and_reload(self):
        try:
            os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
            from PySide6.QtWidgets import QApplication
            import harness_gui as hg
        except ImportError as exc:
            self.skipTest(f'PySide6 unavailable: {exc}')
        app = QApplication.instance() or QApplication([])
        parent = hg.QWidget()
        parent.tabs = mock.Mock()
        parent.models_tab = hg.QWidget()
        parent.reload_all = mock.Mock()
        parent._start_update_check = mock.Mock()
        parent._run_cli_console = mock.Mock(side_effect=lambda argv, on_finished: on_finished())
        hc.update_env_vars({'UPDATE_SOURCE': str(self.source), 'UPDATE_LOCAL_WORKING_TREE': 'true'})
        with mock.patch.object(hg, 'WORKSPACE', self.target), mock.patch.object(hg.QMessageBox, 'question', return_value=hg.QMessageBox.Yes) as question:
            hg.HarnessMainWindow._update_harness_gui(parent)
        self.assertIn(str(self.source), question.call_args.args[2])
        self.assertIn('enabled', question.call_args.args[2])
        parent.reload_all.assert_called_once()
        parent._start_update_check.assert_called_once_with(force=True)
        parent.models_tab.deleteLater()
        parent.deleteLater()
        app.processEvents()


class LocalPluginRefresh(unittest.TestCase):
    def test_update_and_refresh_runtime_and_settings(self):
        with plugin_workspace() as (_, ws), mock.patch.object(hp, '_fetch_github', side_effect=AssertionError('network forbidden')):
            bundled = ws / 'plugins/genaudio'
            shutil.copytree(GENAUDIO_DIR, bundled)
            (ws / 'assets').mkdir(exist_ok=True)
            shutil.copy2(ROOT / 'assets/plugin-catalog.json', ws / 'assets/plugin-catalog.json')
            hp.install('genaudio', ws, local=True)
            # Simulate a catalog fallback install which was originally attempted online.
            registry = hp.load_registry()
            registry['plugins']['genaudio']['source']['local'] = False
            hp._save_registry(registry)
            runtime = hp.STORE_DIR / 'genaudio/.runtime'
            write(runtime, 'venv/bin/real-python', 'runtime binary')
            (runtime / 'venv/bin/python').symlink_to('real-python')
            write(runtime, 'repos/repo/weights', 'retained')
            write(runtime, 'runtime-info.json', '{"ok": true}')
            hp.set_plugin_settings('genaudio', {'GENAUDIO_AUTO_PLAY': True})
            hp.set_plugin_secrets('genaudio', {'ELEVENLABS_API_KEY': 'private-test-value'})
            write(bundled, 'local-marker.txt', 'version 2')
            hp.update('genaudio', ws)
            self.assertEqual((hp.STORE_DIR / 'genaudio/local-marker.txt').read_text(), 'version 2')
            self.assertTrue((runtime / 'venv/bin/python').is_symlink())
            self.assertEqual((runtime / 'venv/bin/python').read_text(), 'runtime binary')
            self.assertEqual((runtime / 'repos/repo/weights').read_text(), 'retained')
            hp.disable('genaudio', ws)
            write(bundled, 'local-marker.txt', 'version 3')
            self.assertEqual(hp.refresh_local_plugins(ws), ['genaudio'])
            self.assertFalse(hp.get_plugin('genaudio', ws)['enabled'])
            self.assertTrue(hp.get_plugin_settings('genaudio')['GENAUDIO_AUTO_PLAY'])
            self.assertEqual(hp._load_secrets()['genaudio']['ELEVENLABS_API_KEY'], 'private-test-value')
            self.assertTrue((runtime / 'venv/bin/python').is_symlink())
            self.assertEqual((runtime / 'runtime-info.json').read_text(), '{"ok": true}')

    def test_local_path_refresh_prefers_workspace_and_rolls_runtime_back(self):
        with plugin_workspace() as (_, ws), mock.patch.object(hp, '_fetch_github', side_effect=AssertionError('network forbidden')):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            original_source = dict(hp.load_registry()['plugins']['genaudio']['source'])
            bundled = ws / 'plugins/genaudio'
            shutil.copytree(GENAUDIO_DIR, bundled)
            write(bundled, 'marker.txt', 'workspace wins')
            runtime = hp.STORE_DIR / 'genaudio/.runtime'
            write(runtime, 'venv/bin/python-real', 'runtime')
            (runtime / 'venv/bin/python').symlink_to('python-real')
            with mock.patch.object(hp, '_verify_servers', side_effect=hp.PluginError('failure')):
                self.assertEqual(hp.refresh_local_plugins(ws), [])
            self.assertEqual((runtime / 'venv/bin/python').read_text(), 'runtime')
            self.assertEqual(hp.refresh_local_plugins(ws), ['genaudio'])
            self.assertEqual((hp.STORE_DIR / 'genaudio/marker.txt').read_text(), 'workspace wins')
            self.assertEqual(hp.load_registry()['plugins']['genaudio']['source'], original_source)

    def test_unchanged_plugins_skip_deployment_and_runtime_noise(self):
        with plugin_workspace() as (_, ws):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            installed = hp.STORE_DIR / 'genaudio'
            before = hp.load_registry()
            for rel in ('.runtime/mcp/node_modules/cache', '__pycache__/cache.pyc', 'cache.pyc', '.git/state', '.disabled/agent.md'):
                write(installed, rel, 'generated')
            with mock.patch.object(hp, '_deploy', side_effect=AssertionError('unchanged redeployed')):
                self.assertEqual(hp.refresh_local_plugins(ws), [])
            self.assertEqual(hp.load_registry(), before)

    def test_mcp_runtime_preserved_and_pristine_after_failed_build_or_health(self):
        for failure in ('build', 'health', None):
            with self.subTest(failure=failure), plugin_workspace() as (_, ws):
                hp.install(str(GENAUDIO_DIR), ws, local=True)
                bundled = ws / 'plugins/genaudio'
                shutil.copytree(GENAUDIO_DIR, bundled)
                write(bundled, 'marker.txt', 'changed')
                runtime = hp.STORE_DIR / 'genaudio/.runtime'
                write(runtime, 'mcp/server/node_modules/pkg/index.js', 'working module')
                write(runtime, 'venv/bin/python-real', 'working python')
                (runtime / 'venv/bin/python').symlink_to('python-real')
                registry = hp.load_registry()
                registry['plugins']['genaudio']['servers'] = {'server': {'status': 'Ready'}}
                hp._save_registry(registry)
                def build(entry, *args):
                    self.assertEqual((runtime / 'mcp/server/node_modules/pkg/index.js').read_text(), 'working module')
                    if failure:
                        write(runtime, 'mcp/server/node_modules/pkg/index.js', 'broken module')
                    if failure == 'build':
                        raise hp.PluginError('injected build failure')
                    entry['servers'] = {'server': {'status': 'Unchecked'}}
                def verify(entry, *args):
                    entry['servers']['server']['status'] = 'Failed' if failure else 'Ready'
                with mock.patch.object(hp, '_build_servers', side_effect=build), mock.patch.object(hp, '_verify_servers', side_effect=verify):
                    self.assertEqual(hp.refresh_local_plugins(ws), [] if failure else ['genaudio'])
                self.assertEqual((runtime / 'mcp/server/node_modules/pkg/index.js').read_text(), 'working module')
                self.assertEqual((runtime / 'venv/bin/python').read_text(), 'working python')
                self.assertTrue((runtime / 'venv/bin/python').is_symlink())
                if failure:
                    self.assertEqual(hp.load_registry(), registry)
                    self.assertFalse((hp.STORE_DIR / 'genaudio/marker.txt').exists())

    def test_escaping_mcp_runtime_symlink_is_rejected(self):
        with plugin_workspace() as (root, ws):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            bundled = ws / 'plugins/genaudio'
            shutil.copytree(GENAUDIO_DIR, bundled)
            write(bundled, 'marker.txt', 'changed')
            outside = root / 'outside'
            write(outside, 'node_modules/pkg/index.js', 'do not touch')
            runtime = hp.STORE_DIR / 'genaudio/.runtime'
            runtime.mkdir(exist_ok=True)
            (runtime / 'mcp').symlink_to(outside, target_is_directory=True)
            self.assertEqual(hp.refresh_local_plugins(ws), [])
            self.assertTrue((runtime / 'mcp').is_symlink())
            self.assertEqual((outside / 'node_modules/pkg/index.js').read_text(), 'do not touch')

    def test_delegation_bullets(self):
        for name in ('chief-of-staff', 'dual-chief'):
            default = (ROOT / f'assets/defaults/agents/{name}.md').read_text()
            active = (ROOT / f'.opencode/agents/{name}.md').read_text().split('---', 2)[2]
            bullet = next(line for line in default.splitlines() if line.startswith('- Delegate matching domain'))
            self.assertIn(bullet, active)


if __name__ == '__main__':
    unittest.main()

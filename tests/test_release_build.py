"""Release configuration checks that do not compile or access the network."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

from scripts import build_release as build
from scripts import release_config as config


class ReleaseTests(unittest.TestCase):
    def test_versions_reject_shell_and_version_file_injection(self):
        for value in ('1.1.0', '2.0', '65535.0.1.2'):
            self.assertEqual(build.validate_version(value), value)
        for value in ('', 'v1.0', '1.0\n', '1.0;echo bad', "1.0'", '65536.0', '1.2.3.4.5'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                build.validate_version(value)

    def test_every_release_includes_all_five_native_packages(self):
        matrix = config.native_build_matrix()['include']
        self.assertEqual({(r['platform'], r['arch'], r['build_type']) for r in matrix}, {
            ('win', 'x86_64', 'Release'), ('win', 'x86_64', 'Debug'),
            ('linux', 'x86_64', 'Release'), ('macos', 'x86_64', 'Release'),
            ('macos', 'arm64', 'Release')})
        self.assertEqual(len(matrix), 5)
        self.assertEqual([r['os'] for r in matrix if r['platform'] == 'macos'],
                         ['macos-15-intel', 'macos-15'])

    def request(self):
        return dict(version='2.2.0', signing_policy='release-signing', publish=False,
                    repository='Loukious/TestTikTok', has_signpath_token=True)

    def test_private_repository_cannot_publish_even_with_production_signing(self):
        options = self.request()
        options['publish'] = True
        with self.assertRaisesRegex(ValueError, 'publishing is disabled'):
            config.validate_release_request(**options)

    def test_publication_requires_production_policy(self):
        for policy in ('unsigned', 'test-signing'):
            options = self.request()
            options.update(repository=config.PUBLIC_REPOSITORY, publish=True, signing_policy=policy)
            with self.assertRaisesRegex(ValueError, 'release_certificate_2026'):
                config.validate_release_request(**options)
        options['signing_policy'] = 'release-signing'
        config.validate_release_request(**options)

    def test_artifact_only_test_builds_and_missing_signer_credentials(self):
        options = self.request()
        for policy in ('release-signing', 'test-signing'):
            options['signing_policy'] = policy
            config.validate_release_request(**options)
            options['has_signpath_token'] = False
            with self.assertRaisesRegex(ValueError, 'SIGNPATH_API_TOKEN'):
                config.validate_release_request(**options)
            options['has_signpath_token'] = True
        options.update(signing_policy='unsigned', has_signpath_token=False)
        config.validate_release_request(**options)
        options['signing_policy'] = 'not-a-policy'
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            config.validate_release_request(**options)

    def test_test_certificate_publication_requires_explicit_opt_in(self):
        options = self.request()
        options.update(repository=config.PUBLIC_REPOSITORY, publish=True,
                       signing_policy='test-signing', allow_test_certificate_release=True)
        config.validate_release_request(**options)
        options['signing_policy'] = 'unsigned'
        with self.assertRaisesRegex(ValueError, 'release_certificate_2026'):
            config.validate_release_request(**options)
        options.update(signing_policy='test-signing', repository='Loukious/TestTikTok')
        with self.assertRaisesRegex(ValueError, 'publishing is disabled'):
            config.validate_release_request(**options)
        options.update(repository=config.PUBLIC_REPOSITORY, has_signpath_token=False)
        with self.assertRaisesRegex(ValueError, 'SIGNPATH_API_TOKEN'):
            config.validate_release_request(**options)

    def test_windows_build_keeps_metadata_in_debug_and_release(self):
        for kind in ('Release', 'Debug'):
            args = build.nuitka_command('1.2.3', kind, 'Windows')
            self.assertIn('--file-version=1.2.3', args)
            self.assertIn('--clang', args)
            self.assertIn('--product-name=TikTok Stream Key Generator', args)
            self.assertIn('--nofollow-import-to=DevTools,tests,pytest', args)
            self.assertEqual('--windows-console-mode=disable' in args, kind == 'Release')
        msvc = build.nuitka_command('1.2.3', 'Release', 'Windows', compiler='msvc')
        self.assertIn('--msvc=latest', msvc)
        self.assertNotIn('--clang', msvc)

    def test_telegram_secret_is_compiled_in_only_when_the_file_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(build, 'ROOT', Path(temp)), patch('builtins.print') as shown:
                self.assertNotIn('--include-module=_telegram_secret', build.nuitka_command('1.2.3', 'Release', 'Windows'))
                self.assertIn('_telegram_secret.py is missing', shown.call_args.args[0])
                (Path(temp) / '_telegram_secret.py').write_text('TELEGRAM_BOT_TOKEN = ""')
                self.assertIn('--include-module=_telegram_secret', build.nuitka_command('1.2.3', 'Release', 'Windows'))

    def test_find_iscc_checks_env_then_known_folders_then_path(self):
        env = {'ISCC': 'C:/env/ISCC.exe', 'LOCALAPPDATA': 'C:/local', 'ProgramFiles(x86)': 'C:/x86', 'ProgramFiles': 'C:/pf'}
        local = os.path.join('C:/local', 'Programs', 'Inno Setup 6', 'ISCC.exe')
        x86 = os.path.join('C:/x86', 'Inno Setup 6', 'ISCC.exe')
        pf = os.path.join('C:/pf', 'Inno Setup 6', 'ISCC.exe')
        with patch.dict(os.environ, env, clear=True):
            with patch('os.path.isfile', return_value=True):
                self.assertEqual(build.find_iscc(), 'C:/env/ISCC.exe')
            with patch('os.path.isfile', side_effect=lambda p: p in (local, x86, pf)):
                self.assertEqual(build.find_iscc(), local)
            with patch('os.path.isfile', side_effect=lambda p: p in (x86, pf)):
                self.assertEqual(build.find_iscc(), x86)
            with patch('os.path.isfile', side_effect=lambda p: p == pf):
                self.assertEqual(build.find_iscc(), pf)
            with patch('os.path.isfile', return_value=False), patch.object(build.shutil, 'which', return_value='iscc.exe'):
                self.assertEqual(build.find_iscc(), 'iscc.exe')
            with patch('os.path.isfile', return_value=False), patch.object(build.shutil, 'which', return_value=None):
                with self.assertRaisesRegex(RuntimeError, 'Inno Setup'):
                    build.find_iscc()

    def test_build_installer_passes_version_bundle_and_output_to_iscc(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(build, 'ROOT', Path(temp)), patch.object(build, 'find_iscc', return_value='ISCC.exe'), \
                    patch.object(build.subprocess, 'run') as run, patch('builtins.print'):
                setup = build.build_installer('1.2.3')
            command = run.call_args.args[0]
            self.assertEqual(command[0], 'ISCC.exe')
            self.assertIn('/DAppVersion=1.2.3', command)
            self.assertIn(f'/DSourceDir={Path(temp) / "build" / "TiktokStreamKeyGenerator.dist"}', command)
            self.assertIn(f'/DOutputDir={Path(temp) / "artifacts"}', command)
            self.assertEqual(command[-1], str(Path(temp) / 'installer' / 'TiktokStreamKeyGenerator.iss'))
            self.assertEqual(setup.name, 'TiktokStreamKeyGenerator-Setup-1.2.3.exe')

    def run_main(self, *argv, platform='win32', **patches):
        with patch.object(build.sys, 'argv', ['build_release.py', '--version', '1.2.3', *argv]), \
                patch.object(build.sys, 'platform', platform), patch.object(build.os, 'chdir'), \
                patch.object(build.subprocess, 'run') as run, patch.object(build, 'build_installer') as installer, \
                patch.object(build, 'find_iscc', **patches) as iscc:
            build.main()
        return run, installer, iscc

    def test_installer_flags_fail_fast_and_installer_only_skips_the_compile(self):
        with self.assertRaises(SystemExit):
            self.run_main('--installer', platform='linux')
        with self.assertRaisesRegex(RuntimeError, 'Inno Setup'):  # missing ISCC must stop before Nuitka
            self.run_main('--installer', side_effect=RuntimeError('Inno Setup 6 was not found'))
        with patch.object(build, 'executable_path', return_value=Path('missing.exe')):
            with self.assertRaises(SystemExit):
                self.run_main('--installer-only')
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'app.exe'
            exe.write_text('x')
            with patch.object(build, 'executable_path', return_value=exe):
                run, installer, _ = self.run_main('--installer-only')
            run.assert_not_called()
            installer.assert_called_once_with('1.2.3')

    def test_installer_script_waits_for_the_running_app_and_never_force_closes_it(self):
        text = (build.ROOT / 'installer' / 'TiktokStreamKeyGenerator.iss').read_text(encoding='utf-8')
        self.assertIn('AppMutex=TikTokStreamKeyGenerator.Running', text)
        self.assertIn('CloseApplications=no', text)
        self.assertIn('PrivilegesRequired=lowest', text)
        self.assertNotIn('[UninstallDelete]', text)
        from Libs import agent_protocol
        self.assertEqual(agent_protocol.MUTEX_NAME, 'TikTokStreamKeyGenerator.Running')

    def test_ffmpeg_extracts_only_the_binary_and_licenses(self):
        import io
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            licenses = directory / 'licenses'
            licenses.mkdir()
            files = [('archive/bin/ffmpeg.exe', lambda: io.BytesIO(b'binary')),
                     ('archive/LICENSE.txt', lambda: io.BytesIO(b'license')),
                     ('../../private.txt', lambda: self.fail('Unexpected archive member read'))]
            build.copy_ffmpeg_files(files, 'ffmpeg.exe', directory / 'ffmpeg.exe', licenses)
            self.assertEqual((directory / 'ffmpeg.exe').read_bytes(), b'binary')
            self.assertEqual((licenses / 'LICENSE.txt').read_bytes(), b'license')

    def test_pinned_download_rejects_and_removes_modified_binary(self):
        import io
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'ffmpeg'
            with patch.object(build.urllib.request, 'urlopen', return_value=io.BytesIO(b'wrong binary')):
                with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
                    build.download_file('https://example.invalid/ffmpeg', target, '0' * 64)
            self.assertFalse(target.exists())

    def test_signpath_signs_our_executable_inside_the_uploaded_zip(self):
        root = ET.parse(build.ROOT / '.signpath/windows-exe.xml').getroot()
        ns = {'s': 'http://signpath.io/artifact-configuration/v1'}
        executables = root.findall('s:zip-file/s:pe-file', ns)
        self.assertEqual([node.attrib['path'] for node in executables], ['TiktokStreamKeyGenerator.exe'])
        self.assertIsNotNone(executables[0].find('s:authenticode-sign', ns))

    def test_source_uses_hosted_signer_without_private_devtools(self):
        from Libs import signing_backend
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(signing_backend.is_development())


if __name__ == '__main__':
    unittest.main()

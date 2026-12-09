"""NSIS structure and packaging integration with an optional compiler smoke test."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release
import publish_release


class InstallerPackagingTests(unittest.TestCase):
    def stage(self, root):
        stage = root / "stage"
        stage.mkdir()
        for name, content in {"MaaPetit.exe": b"MZ-runtime", "interface.json": b'{"version":"0.2.2"}',
                              "python/python.exe": b"runtime", "python/module.py": b"pass", "python/__pycache__/bad.pyc": b"bad",
                              "debug/old.log": b"bad", "cache/image.png": b"bad", "config/user.json": b"bad",
                              "logs/old.log": b"bad", "client.pdb": b"bad"}.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return stage

    def test_nsis_is_unicode_user_writable_and_preserves_data(self):
        raw = (ROOT / "build/installer/maapetit.nsi").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbfUnicode true"))
        text = raw.decode("utf-8-sig")
        for expected in ('!include "MUI2.nsh"', 'MUI_LANGUAGE "SimpChinese"', 'MUI_LANGUAGE "English"',
                         'RequestExecutionLevel user', 'InstallDir "$LOCALAPPDATA\\Programs\\MaaPetit"',
                         'Function .onVerifyInstDir', '"$TEMP"', '"$PROGRAMFILES64"', 'Process32FirstW',
                         'WriteRegStr HKCU', '"InstallLocation"', '"DisplayVersion"', 'Section /o "$(Desktop)"',
                         'IfSilent keep_data', 'MB_DEFBUTTON2', '"${UNINSTALL_FILES}"'):
            self.assertIn(expected, text)
        self.assertNotIn('RMDir /r "$INSTDIR"', text)
        self.assertNotIn('RequestExecutionLevel admin', text)
        self.assertIn('SectionIn RO', text)
        safe_directory = text.split('!macro SafeDirectory PREFIX', 1)[1].split('!macroend', 1)[0]
        self.assertIn('!if "${PREFIX}" == "un."', safe_directory)
        self.assertIn('${un.GetRoot} "$0" $1', safe_directory)
        self.assertEqual(safe_directory.count('${GetRoot} "$0" $1'), 1)
        self.assertIn('OpenProcess(i 0x1000', text)
        self.assertIn('QueryFullProcessImageNameW', text)
        self.assertIn('python.exe', text)
        self.assertIn('pythonw.exe', text)
        self.assertIn('static file whitelist', text)
        check_running = text.split('!macro CheckRunning PREFIX', 1)[1].split('!macroend', 1)[0]
        self.assertIn('StrCmp $R0 "" free_python_length', check_running)
        self.assertIn('IntOp $R2 $R2 - 1', check_running)
        self.assertIn('StrCmp $R3 "\\" python_path_normalized', check_running)
        self.assertIn('StrCmp $R0 $R3 python_found', check_running)
        self.assertNotIn('lstrcmpiW', check_running)
        on_init = text.split('Function .onInit', 1)[1].split('FunctionEnd', 1)[0]
        self.assertNotIn('ReadRegStr $0 HKCU "Software\\MaaPetit" "InstallDir"', on_init)

    def test_build_uses_clean_stage_and_a_file_specific_uninstaller(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stage = self.stage(root)
            output = root / "artifacts/setup.exe"

            def compile_fixture(command, **kwargs):
                self.assertTrue(kwargs["check"])
                definitions = dict(arg[2:].split("=", 1) for arg in command if arg.startswith("/D"))
                install = Path(definitions["INSTALL_FILES"]).read_text(encoding="utf-8-sig")
                uninstall = Path(definitions["UNINSTALL_FILES"]).read_text(encoding="utf-8-sig")
                self.assertIn('File "/oname=MaaPetit.exe"', install)
                self.assertNotIn('$INSTDIR\\.', install)
                self.assertTrue(install.startswith('SetOutPath "$INSTDIR"\nFile '))
                root_block = install.split('SetOutPath "$INSTDIR\\python"')[0]
                self.assertIn('File "/oname=MaaPetit.exe"', root_block)
                self.assertIn('File "/oname=interface.json"', root_block)
                self.assertEqual(install.count('SetOutPath "$INSTDIR"'), 1)
                self.assertEqual(install.count('SetOutPath "$INSTDIR\\python"'), 1)
                self.assertEqual(install.count('SetOutPath '), 2)
                self.assertIn('Delete "$INSTDIR\\python\\python.exe"', uninstall)
                self.assertIn('RMDir "$INSTDIR\\python"', uninstall)
                self.assertNotIn('RMDir /r', uninstall)
                for forbidden in ('__pycache__', 'debug\\', 'config\\', 'cache\\', 'logs\\', '.pdb'):
                    self.assertNotIn(forbidden, install)
                    self.assertNotIn(forbidden, uninstall)
                self.assertEqual(definitions["APP_VERSION"], '0.2.2')
                Path(definitions["OUTPUT_FILE"]).write_bytes(b"MZ-fixture-installer-not-a-real-build")
            with mock.patch.object(release.subprocess, "run", side_effect=compile_fixture):
                self.assertEqual(
                    release.build_installer(stage, "0.2.2", output, makensis_path=Path("fake-makensis.exe")),
                    output.resolve(),
                )

    def test_modes_require_compiler_or_skip_and_checksum_optional_installer(self):
        for mode, compiler in (("auto", None), ("skip", None), ("auto", Path("fake.exe")), ("required", Path("fake.exe"))):
            with self.subTest(mode=mode, compiler=compiler), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                stage = self.stage(root)
                executable = root / 'mxu.exe'
                executable.write_bytes(b'MZ-fixture-client')
                (root / "interface.json").write_text('{"version":"0.2.2"}')
                source = root / "source.py"
                source.write_text('pass')

                def installer(_stage, _version, output, **_kwargs):
                    output.write_bytes(b"MZ-mocked")
                    return output
                with mock.patch.object(release, "ROOT", root), mock.patch.object(release, "find_makensis", return_value=compiler), \
                        mock.patch.object(release, "verify_source", return_value=[source]), mock.patch.object(release, "prepare", return_value=stage), \
                        mock.patch.object(release, "collect_dependency_licenses"), mock.patch.object(release, "build_installer", side_effect=installer) as build:
                    release.package(executable, installer_mode=mode)
                    sums = (root / "artifacts/MaaPetit-v0.2.2-SHA256SUMS.txt").read_text()
                    self.assertEqual('-setup.exe' in sums, compiler is not None)
                    self.assertEqual(build.call_count, int(compiler is not None))
        with mock.patch.object(release, "find_makensis", return_value=None):
            with self.assertRaisesRegex(FileNotFoundError, 'required'):
                release.package(Path('missing.exe'), installer_mode="required")

    @unittest.skipUnless(release.find_makensis() is not None, "NSIS makensis not installed")
    def test_real_makensis_compiles_nsis_when_available(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stage = root / "stage"
            stage.mkdir()
            (stage / "MaaPetit.exe").write_bytes(b"MZ-fixture")
            (stage / "interface.json").write_text('{"version":"0.2.2"}', encoding="utf-8")
            (stage / "python").mkdir()
            (stage / "python" / "python.exe").write_bytes(b"MZ-python-fixture")
            output = root / "artifacts" / "MaaPetit-setup.exe"

            result = release.build_installer(stage, "0.2.2", output)

            self.assertEqual(result, output.resolve())
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)

    def test_zip_input_rejects_traversal_and_supports_a_wrapped_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "portable.zip"
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('MaaPetit/MaaPetit.exe', b'MZ')
                z.writestr('MaaPetit/interface.json', '{"version":"0.2.2"}')
            with mock.patch.object(release, 'build_installer', return_value=root / 'setup.exe') as build:
                release.installer_from_input(archive)
                self.assertEqual(build.call_args.args[1], '0.2.2')
            for unsafe in ('../outside', '/absolute', 'C:/escape', '..\\escape'):
                with zipfile.ZipFile(archive, 'w') as z:
                    z.writestr(unsafe, 'bad')
                with self.assertRaisesRegex(ValueError, 'Unsafe'):
                    release.installer_from_input(archive)

    def test_compiler_discovery_honors_explicit_local_path_without_installing(self):
        with tempfile.TemporaryDirectory() as temp:
            compiler = Path(temp) / 'makensis.exe'
            compiler.write_bytes(b'MZ')
            with mock.patch.dict(os.environ, {'MAAPETIT_MAKENSIS': str(compiler)}):
                self.assertEqual(release.find_makensis(), compiler.resolve())

    def test_publish_requires_runtime_source_and_verifies_optional_setup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / 'artifacts'
            out.mkdir()
            names = ['MaaPetit-v0.2.2-win-x86_64.zip', 'MaaPetit-v0.2.2-source.zip', 'MaaPetit-v0.2.2-win-x86_64-setup.exe']
            for name in names:
                (out / name).write_bytes(name.encode())
            sums = out / 'MaaPetit-v0.2.2-SHA256SUMS.txt'
            def write_sums(files):
                sums.write_text(''.join(f'{hashlib.sha256((out / name).read_bytes()).hexdigest()}  {name}\n' for name in files))
            with mock.patch.object(publish_release, 'ROOT', root):
                write_sums(names[:2]); self.assertEqual(len(publish_release.verify_packages('0.2.2')), 3)
                write_sums(names); self.assertEqual(len(publish_release.verify_packages('0.2.2')), 4)
                (out / names[2]).write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError, 'checksum'):
                    publish_release.verify_packages('0.2.2')
                (out / names[2]).unlink()
                with self.assertRaises(OSError):
                    publish_release.verify_packages('0.2.2')
                sums.write_text(sums.read_text() + 'a' * 64 + '  unexpected.exe\n')
                with self.assertRaisesRegex(ValueError, 'only the optional'):
                    publish_release.verify_packages('0.2.2')

    def test_release_notes_and_ci_retain_portable_patch_and_installer_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'CHANGELOG.md').write_text('## [0.2.2]\n- updates\n')
            with mock.patch.object(publish_release, 'ROOT', root), mock.patch.dict(os.environ, {'GITHUB_REPOSITORY': 'example/MaaPetit'}):
                notes = publish_release.release_notes('0.2.2', 'v0.2.2', 'fixture')
            for suffix in ('-setup.exe', '-win-x86_64.zip', '.patch.zip'):
                self.assertIn(suffix, notes)
        workflow = (ROOT / '.github/workflows/build-windows.yml').read_text()
        self.assertIn('-InstallerMode Auto', workflow)
        self.assertNotIn('-InstallerMode Required', workflow)
        chinese_build = (ROOT / 'docs/zh-cn/develop/build.md').read_text(encoding='utf-8')
        english_build = (ROOT / 'docs/en-us/develop/build.md').read_text(encoding='utf-8')
        self.assertIn('静态文件白名单', chinese_build)
        self.assertIn('卸载', chinese_build)
        self.assertIn('static file whitelist', english_build.lower())
        self.assertIn('uninstall', english_build.lower())


if __name__ == '__main__':
    unittest.main()

"""Run companion loader/logging sections, never real NAS operations."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMPANIONS = (
    ('syno.plexupdate-reference.sh', 'SrceFolder', '# LOAD CONFIG FILE', '# PRINT SCRIPT STATUS'),
    ('Tools/syno.plexupdate-DSM6.sh', 'SPUSFolder',
     'if [ -f "$SPUSFolder/config.ini" ]; then', '#CHECK IF SCRIPT IS ARCHIVED'),
)


def cut(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def loader(text, start, end):
    # Keep the boundaries stable across the old source-based and safe loaders.
    if 'load_config() {' in text:
        start = '# LOAD CONFIG FILE'
    return cut(text, start, end)


def bash(code, **env):
    return subprocess.run(['bash', '-c', code], text=True, capture_output=True,
                          env=dict(os.environ, **{k: str(v) for k, v in env.items()}),
                          timeout=10)


class CompanionConfigTests(unittest.TestCase):
    def test_plex_token_is_sent_as_a_header_not_a_query_parameter(self):
        text = (ROOT / 'Tools/syno.plexupdate-DSM6.sh').read_text()
        self.assertNotIn('X-Plex-Token=$PlexOToken', text)
        self.assertNotIn('X-Plex-Token=', text.split('ChannelUrl=')[1].split('"')[0])
        self.assertIn('-H "X-Plex-Token: $PlexOToken"', text)

    def test_companion_status_never_prints_the_plex_token(self):
        """The scheduled task captures stdout into a log, so the status block
        must report the token's presence, never its value."""
        text = (ROOT / 'Tools/syno.plexupdate-DSM6.sh').read_text()
        code = cut(text, '# PRINT PLEX STATUS/DEBUG INFO', '# COMPARE PLEX VERSIONS')
        marker = 'sentinel-token-9f2c'
        result = bash(code, PlexOToken=marker, NewVersion='', SynoHModel='DS920+',
                      ArchFamily='x86_64', DSMVersion='6.2.4', PlexFolder='/plex',
                      RunVersion='1.32.0', ChannlName='Public', NewVerDate='0',
                      PackageAge='0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(marker, result.stdout)
        self.assertIn('Plex Token:', result.stdout)

    def test_config_cannot_execute_shell(self):
        for filename, folder, start, end in COMPANIONS:
            for payload in ('MinimumAge=$(touch {marker})',
                            'MinimumAge=7; touch {marker}',
                            'touch {marker}'):
                with self.subTest(script=filename, payload=payload), tempfile.TemporaryDirectory() as tmp:
                    marker = Path(tmp) / 'pwned'
                    (Path(tmp) / 'config.ini').write_text(payload.format(marker=shlex.quote(str(marker))) + '\n')
                    code = loader((ROOT / filename).read_text(), start, end)
                    result = bash(code, **{folder: tmp})
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(marker.exists(), 'config executed a command')

    def test_known_config_values(self):
        for filename, folder, start, end in COMPANIONS:
            with self.subTest(script=filename), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / 'config.ini').write_text(
                    '# comment\nMinimumAge=12\nOldUpdates=45\nNetTimeout=123\nSelfUpdate=1\n')
                code = loader((ROOT / filename).read_text(), start, end)
                result = bash(code + '\nprintf "%s|%s|%s|%s" "$MinimumAge" "$OldUpdates" "$NetTimeout" "$SelfUpdate"',
                              **{folder: tmp})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '12|45|123|1')

    def test_missing_config_retains_original_defaults(self):
        for filename, folder, start, end in COMPANIONS:
            with self.subTest(script=filename), tempfile.TemporaryDirectory() as tmp:
                code = loader((ROOT / filename).read_text(), start, end)
                result = bash(code + '\nprintf "%s|%s|%s|%s" "$MinimumAge" "$OldUpdates" "$NetTimeout" "$SelfUpdate"',
                              **{folder: tmp})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '7|60|900|0')

    def test_quotes_defaults_and_unknown_settings(self):
        for filename, folder, start, end in COMPANIONS:
            with self.subTest(script=filename), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / 'config.ini').write_text(
                    ' MinimumAge = "18"\nOldUpdates=\'22\'\nNetTimeout=bad\nSelfUpdate=2\n'
                    'SkipAgeCheck=1\nPATH=/evil\n')
                code = loader((ROOT / filename).read_text(), start, end)
                code += '\nprintf "VALUES:%s|%s|%s|%s|%s|%s" "$MinimumAge" "$OldUpdates" "$NetTimeout" "$SelfUpdate" "${SkipAgeCheck-unset}" "$PATH"'
                result = bash(code, **{folder: tmp}, PATH='/usr/bin:/bin')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('VALUES:18|22|900|0|unset|/usr/bin:/bin', result.stdout)


class ReferenceLogTests(unittest.TestCase):
    def test_token_absent_from_trace(self):
        text = (ROOT / 'syno.plexupdate-reference.sh').read_text()
        code = cut(text, '# SCRAPE PLEX ONLINE TOKEN', '# SCRAPE PLEX SERVER UPDATE CHANNEL')
        code += cut(text, 'if [ -z "$PlexChannl" ]; then', '# SCRAPE PLEX WEBSITE')
        code += cut(text, '# DISABLE XTRACE TEMPORARILY', 'if [ "$_curl_rc"')
        result = bash('grep() { printf "%s" "$TEST_TOKEN"; }; curl() { echo "{}"; }; set -x\n' + code,
                      TEST_TOKEN='private-reference-token', PlexFolder='/unused', PlexChannl='8', NetTimeout='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('private-reference-token', result.stdout + result.stderr)

    def test_logs_private_and_exit_redacts_even_all_secret_lines(self):
        text = (ROOT / 'syno.plexupdate-reference.sh').read_text()
        code = cut(text, '# REDIRECT STDOUT', '# SCRIPT VERSION')
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'reference'
            for existing in (False, True):
                with self.subTest(existing=existing):
                    if existing:
                        for suffix in ('.log', '.debug'):
                            Path(str(base) + suffix).write_text('old\n')
                            Path(str(base) + suffix).chmod(0o644)
                    result = bash(code + '\n{ set +x; } 2>/dev/null\nPlexOToken="private-reference-token"\nprintf "%s\\n" "$PlexOToken"\nprintf "%s\\n" "$PlexOToken" >&2\nexit 7',
                                  SrceFllPth=base)
                    self.assertEqual(result.returncode, 7, result.stderr)
                    for suffix in ('.log', '.debug'):
                        log = Path(str(base) + suffix)
                        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
                        self.assertNotIn('private-reference-token', log.read_text())


if __name__ == '__main__':
    unittest.main()

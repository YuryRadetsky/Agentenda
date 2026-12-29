"""Run actual fake CLI metadata subprocesses, never a provider request."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentdesk.provider_transport import (
    CODEX_FEATURES, TRUSTED_PATH, discover, environment,
)


CLAUDE_HELP = ('--restricted --tools --strict-mcp-config --no-session-persistence '
               '--max-budget-usd --permission-mode --output-format')
CODEX_HELP = ('--sandbox --ephemeral --ignore-user-config --no-subagents '
              '--no-read-memories --web-search --json --skip-git-repo-check')


class ProviderDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.account_home = self.root / 'account'
        self.account_home.mkdir(mode=0o700)
        self.profile = self.account_home / '.claude-agentdesk'
        self.profile.mkdir(mode=0o700)
        self.marker = self.profile / 'fixture-only.txt'
        self.marker.write_text('synthetic profile marker')
        self.log = self.root / 'metadata-log.jsonl'
        self.home_patch = patch('agentdesk.provider_transport.Path.home', return_value=self.account_home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.parent_env = patch.dict(os.environ, {
            'OPENAI_API_KEY': 'fixture-not-a-credential',
            'ANTHROPIC_AUTH_TOKEN': 'fixture-not-a-credential',
            'CLAUDE_CONFIG_DIR': str(self.profile),
            'CODEX_HOME': str(self.account_home),
            'HTTPS_PROXY': 'https://proxy.invalid',
            'PATH': str(self.root / 'untrusted-bin'),
        })
        self.parent_env.start()
        self.addCleanup(self.parent_env.stop)

    def stub(self, provider, *, missing_flags=False):
        path = self.root / (provider + '-metadata-cli')
        version = 'fixture-' + provider
        responses = {('--version',): version, ('--help',): CLAUDE_HELP}
        if provider == 'codex':
            responses = {
                ('--version',): version,
                ('exec', '--help'): CODEX_HELP,
                ('features', 'list'): '\n'.join(f'{f} stable true' for f in CODEX_FEATURES),
                ('--help',): '--ask-for-approval',
            }
        if missing_flags:
            responses[('features', 'list') if provider == 'codex' else ('--help',)] = ''
        path.write_text(f'#!{sys.executable}\n' + f'''
import json, os, pathlib, sys
provider = {provider!r}
responses = {responses!r}
args = tuple(sys.argv[1:])
assert args in responses, 'Only metadata arguments are supported in this fixture'
home = pathlib.Path(os.environ['HOME']).resolve()
cwd = pathlib.Path.cwd().resolve()
assert home != pathlib.Path({str(self.account_home)!r}).resolve()
assert home != cwd and home.parent == cwd.parent
assert not (home.stat().st_mode & 0o077)
assert not (cwd.stat().st_mode & 0o077)
assert not list(cwd.iterdir()), 'No project files are passed to preflight'
assert os.environ['PATH'] == {TRUSTED_PATH!r}
assert sys.stdin.read() == '', 'No input or interactive authorization'
assert all(key not in os.environ for key in ('OPENAI_API_KEY','ANTHROPIC_AUTH_TOKEN','HTTPS_PROXY','USER'))
if provider == 'claude':
    config = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR']).resolve()
    assert 'CODEX_HOME' not in os.environ
else:
    config = pathlib.Path(os.environ['CODEX_HOME']).resolve()
    assert 'CLAUDE_CONFIG_DIR' not in os.environ
assert config.is_dir() and config.parent == home.parent and config not in (home,cwd)
assert not (config.stat().st_mode & 0o077)
if args == ('--version',):
    assert not list(home.iterdir()) and not list(config.iterdir()), 'Probe starts in fresh empty homes'
    (home / 'fixture-cache').write_text('must be cleaned by discovery')
    (config / 'fixture-cache').write_text('must be cleaned by discovery')
with open({str(self.log)!r},'a') as log:
    log.write(json.dumps({{'args':args,'home':str(home),'cwd':str(cwd),'config':str(config)}})+'\\n')
print(responses[args])
''')
        path.chmod(0o700)
        return path

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def assert_probe_cleaned(self, expected_args):
        records = self.records()
        self.assertEqual([r['args'] for r in records], expected_args)
        for row in records:
            self.assertFalse(Path(row['home']).exists())
            self.assertFalse(Path(row['cwd']).exists())
            self.assertFalse(Path(row['config']).exists())
        self.assertEqual(self.marker.read_text(), 'synthetic profile marker')

    def test_claude_probe_does_not_use_real_dedicated_profile(self):
        stub = self.stub('claude')
        with patch('agentdesk.provider_transport.shutil.which', return_value=str(stub)) as which:
            self.assertEqual(discover('claude')['auth_profile'], 'agentdesk')
            which.assert_called_once_with('claude', path=TRUSTED_PATH)
        self.assert_probe_cleaned([['--version'], ['--help']])
        # The real approved transport still points to the chosen profile.
        self.assertEqual(environment('claude', 'agentdesk')['CLAUDE_CONFIG_DIR'], str(self.profile))
        self.assertEqual(environment('claude', 'agentdesk')['HOME'], str(self.account_home))

    def test_codex_bundle_fallback_uses_temporary_codex_home(self):
        stub = self.stub('codex')
        with patch('agentdesk.provider_transport.shutil.which', return_value=None) as which, \
             patch('agentdesk.provider_transport.CODEX_MAC_BUNDLE', stub):
            info = discover('codex')
            which.assert_called_once_with('codex', path=TRUSTED_PATH)
        self.assertEqual(info['version'], 'fixture-codex')
        self.assertEqual(info['auth_profile'], 'default')
        self.assertEqual(info['identity']['path'], str(stub))
        self.assert_probe_cleaned([['--version'], ['exec','--help'], ['features','list'], ['--help']])
        self.assertNotIn('CODEX_HOME', environment('codex'))

    def test_insecure_profile_fails_before_invoking_cli(self):
        stub = self.stub('claude')
        self.profile.chmod(0o755)
        with patch('agentdesk.provider_transport.shutil.which', return_value=str(stub)) as which:
            with self.assertRaisesRegex(ValueError, 'owner-only'):
                discover('claude')
            which.assert_not_called()
        self.assertFalse(self.log.exists())

    def test_missing_feature_fails_closed_and_cleans_probe(self):
        stub = self.stub('codex', missing_flags=True)
        with patch('agentdesk.provider_transport.shutil.which', return_value=str(stub)):
            with self.assertRaisesRegex(ValueError, 'feature controls changed'):
                discover('codex')
        self.assert_probe_cleaned([['--version'], ['exec','--help'], ['features','list']])


if __name__ == '__main__':
    unittest.main()

"""Claude Code as the worker of a code task: file tools only, no shell, no other agent takes over.

Codex stays necessary on this Mac because its sandbox runs the offline tests.
"""
from __future__ import annotations
import json,subprocess,tempfile
from .provider_transport import command,environment

EDIT_TOOLS='Read,Edit,Write,Glob,Grep'
# Estimated API-equivalent limits enforced by the CLI itself.
EDIT_BUDGET='2.00'
REVIEW_BUDGET='0.50'


def discovery(base,agent):
    """Attach the Claude CLI to the Codex discovery used for the test sandbox."""
    if agent is None:return base
    if agent!='claude':raise ValueError('Unknown worker')
    def discover(provider):
        cli=base(provider)
        if provider!='codex':return cli
        try:return cli|{'claude':base('claude')}
        except ValueError:raise ValueError('Claude Code unavailable or its version is not supported; no other agent takes over') from None
    return discover


def require_login(cli):
    """Local sign-in state only; no model request and no account details kept."""
    try:
        with tempfile.TemporaryDirectory(prefix='agentenda-claude-') as scratch:
            p=subprocess.run([cli['identity']['path'],'auth','status'],capture_output=True,stdin=subprocess.DEVNULL,timeout=15,cwd=scratch,env=environment('claude',cli['auth_profile']))
        state=json.loads(p.stdout)
    except (OSError,subprocess.TimeoutExpired,ValueError):raise ValueError('Claude Code sign-in state is unknown; check: claude auth status') from None
    if not isinstance(state,dict) or state.get('loggedIn') is not True:
        prefix='CLAUDE_CONFIG_DIR=~/.claude-agentdesk ' if cli['auth_profile']=='agentdesk' else ''
        raise ValueError('Claude Code is not signed in; run: '+prefix+'claude auth login')


def base_command(cli):
    # Personal and project instructions are not part of the approved request text.
    args=command('claude',cli['identity'],'inherit');args.insert(1,'--safe-mode')
    return args


def edit_command(cli):
    args=base_command(cli)
    for flag,value in (('--tools',EDIT_TOOLS),('--permission-mode','acceptEdits'),('--max-budget-usd',EDIT_BUDGET)):args[args.index(flag)+1]=value
    return args


def review_command(cli):
    args=base_command(cli);args[args.index('--max-budget-usd')+1]=REVIEW_BUDGET
    return args

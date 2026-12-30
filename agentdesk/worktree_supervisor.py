"""Short-lived watchdog for one isolated Codex process group.

The supervisor is started in its own session. If its direct controller exits,
its deadline expires, or output exceeds the cap, it kills its own process group.
No external PID is ever targeted by the watchdog.
"""
from __future__ import annotations
import json,os,signal,subprocess,sys,time
from pathlib import Path
from .provider_transport import MAX_TRACE


def marker(path,reason):
    # Readers must see no report or a complete one; the first reason stays.
    temp=path.with_name(f'.{path.name}.{os.getpid()}')
    try:
        with temp.open('x') as out:
            json.dump({'reason':reason,'at':time.time(),'termination_requested':True},out);out.flush();os.fsync(out.fileno())
        os.link(temp,path)
    except OSError:pass
    finally:
        try:temp.unlink(missing_ok=True)
        except OSError:pass


def main(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    if len(args)<4 or os.getpid()!=os.getpgrp():return 2
    try:parent=int(args[0]);timeout=int(args[1]);report=Path(args[2]);command=args[3:]
    except (ValueError,TypeError):return 2
    if timeout not in (120,300,600) or not report.is_absolute() or not Path(command[0]).is_absolute() or os.getppid()!=parent:return 2
    child=None;started=time.monotonic()
    try:
        child=subprocess.Popen(command,stdin=sys.stdin.buffer,stdout=sys.stdout.buffer,stderr=sys.stderr.buffer)
        while child.poll() is None:
            reason=None
            if os.getppid()!=parent:reason='controller_lost'
            elif time.monotonic()-started>timeout:reason='deadline'
            elif os.fstat(1).st_size>MAX_TRACE or os.fstat(2).st_size>MAX_TRACE:reason='output_limit'
            if reason:
                marker(report,reason)
                os.killpg(os.getpgrp(),signal.SIGKILL)
            time.sleep(.1)
        return child.returncode if child.returncode>=0 else 128-child.returncode
    except (OSError,ValueError):return 2
    finally:
        if child is not None and child.poll() is None:
            marker(report,'supervisor_exit');os.killpg(os.getpgrp(),signal.SIGKILL)

if __name__=='__main__':sys.exit(main())

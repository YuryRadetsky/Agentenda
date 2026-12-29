"""Provider command hook. Outputs only empty JSON; no context injection or control."""
import argparse
import json
import sys
from .lifecycle import ingest,MAX_INPUT


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--provider',choices=('claude','codex'),required=True);args=parser.parse_args(argv)
    try:
        raw=sys.stdin.buffer.read(MAX_INPUT+1)
        if len(raw)<=MAX_INPUT:
            value=json.loads(raw)
            if isinstance(value,dict):ingest(args.db,args.provider,value)
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError):pass
    # Always transparent. No actual hook input or model text is printed.
    print('{}')

if __name__=='__main__':main()

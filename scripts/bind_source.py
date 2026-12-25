#!/usr/bin/env python3
"""Explicitly associate a locally produced wiki page with captured raw evidence."""
import argparse
import json
from wiki_local_sources import bind, canonical, list_grants, source_uri


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_dir')
    parser.add_argument('page', nargs='?')
    parser.add_argument('raw', nargs='?')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--show-uri', action='store_true', help='Print URI for RAW, optionally preceded by PAGE')
    mode.add_argument('--list', action='store_true', help='List grants for the library or PAGE without writing')
    mode.add_argument('--renew', action='store_true', help='Reauthorize only an existing PAGE RAW pair')
    args = parser.parse_args()
    try:
        if args.list:
            if args.raw:
                parser.error('--list accepts at most one page')
            print(json.dumps(list_grants(args.kb_dir, args.page), ensure_ascii=False, indent=2))
        elif args.show_uri and args.page:
            print(source_uri(canonical(args.raw or args.page, 'raw')))
        elif args.page and args.raw:
            print(bind(args.kb_dir, args.page, args.raw, renew=args.renew))
        else:
            parser.error('expected PAGE RAW, RAW --show-uri, or [PAGE] --list')
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()

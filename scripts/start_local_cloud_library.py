"""Run the shared library locally with persistent data and private test tokens."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cloud_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8848)
    args = parser.parse_args()
    folder = ROOT / '.runtime' / 'local-cloud-library' / str(args.port)
    folder.mkdir(parents=True, exist_ok=True)
    credentials = folder / 'credentials.json'
    if not credentials.exists():
        value = {'read_token': secrets.token_urlsafe(32),
                 'write_token': secrets.token_urlsafe(32)}
        with os.fdopen(os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as output:
            json.dump(value, output)
    credentials.chmod(0o600)
    value = json.loads(credentials.read_text())
    server = cloud_server.make_server('127.0.0.1', args.port, folder / 'library.sqlite3',
                                     value['read_token'], value['write_token'])
    print(f'Local library: http://127.0.0.1:{args.port}', flush=True)
    print(f'Private credentials: {credentials}', flush=True)
    print(f'Database: {folder / "library.sqlite3"}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()

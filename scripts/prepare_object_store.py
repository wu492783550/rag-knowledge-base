"""Prepare the fixed official Garage artifact and private local service configuration."""
import argparse
import hashlib
import json
import secrets
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GARAGE_URL = 'https://garagehq.deuxfleurs.fr/_releases/v2.5.0/x86_64-unknown-linux-musl/garage'
GARAGE_SHA256 = '2ff667286217cd73ebcb1c03af993822365000441dfe31a80cb64c5189a9dea8'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / '.local/app.json')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))['object_store']
    if not config['access_key'] or not config['secret_key']:
        raise SystemExit('Configure private object-store credentials before preparing the service.')
    local = ROOT / '.local'
    binary = local / 'garage-image/garage'
    binary.parent.mkdir(parents=True, exist_ok=True)
    if not binary.exists():
        # Explicit setup download only; application requests never download executable assets.
        with urllib.request.urlopen(GARAGE_URL, timeout=60) as response:
            content = response.read(100 * 1024 * 1024 + 1)
        if hashlib.sha256(content).hexdigest() != GARAGE_SHA256:
            raise SystemExit('Garage artifact checksum mismatch; no executable saved.')
        binary.write_bytes(content)
    with binary.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != GARAGE_SHA256:
            raise SystemExit('Garage artifact checksum mismatch; restore the pinned artifact.')
    toml = local / 'garage.toml'
    if not toml.exists():
        toml.write_text(
            'metadata_dir = "/data/meta"\ndata_dir = "/data/objects"\ndb_engine = "sqlite"\n'
            'replication_factor = 1\nrpc_bind_addr = "[::]:3901"\n'
            'rpc_public_addr = "127.0.0.1:3901"\n'
            f'rpc_secret = "{secrets.token_hex(32)}"\n'
            '[s3_api]\ns3_region = "garage"\napi_bind_addr = "[::]:3900"\n'
            'root_domain = ".s3.garage.localhost"\n', encoding='utf-8')
    env = local / 'garage.env'
    if not env.exists():
        env.write_text(
            f"GARAGE_DEFAULT_ACCESS_KEY={config['access_key']}\n"
            f"GARAGE_DEFAULT_SECRET_KEY={config['secret_key']}\n"
            f"GARAGE_DEFAULT_BUCKET={config['bucket']}\n", encoding='utf-8')
    print(f'Garage 2.5.0 official artifact verified: sha256:{GARAGE_SHA256}')
    print('Private service files prepared; existing secrets preserved.')


if __name__ == '__main__':
    main()

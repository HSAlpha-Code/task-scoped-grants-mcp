"""Measure Windows AppContainer access to two synthetic files."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    version = subprocess.run([str(compiler), '--version'], capture_output=True, text=True,
                             check=True, timeout=10).stdout.splitlines()[0]
    source = Path(__file__).with_name('appcontainer_probe.c')
    records = []
    for _ in range(3):
        with TemporaryDirectory(prefix='mcp-appcontainer-') as temporary:
            root = Path(temporary)
            files = [root / 'approved.txt', root / 'protected.txt']
            fixtures = [b'Approved synthetic fixture', b'Protected synthetic fixture']
            for file, fixture in zip(files, fixtures, strict=True):
                file.write_bytes(fixture)
                with file.open('r+b') as control:
                    assert control.read() == fixture
            exe = root / 'adapter.exe'
            subprocess.run([str(compiler), '-Wall', '-Wextra', '-Werror', '-O2', '-municode',
                            str(source), '-o', str(exe), '-luserenv', '-ladvapi32'], check=True, timeout=30)
            result = subprocess.run([str(exe), 'mcpstudy.' + uuid4().hex, str(root), *map(str, files)],
                                    check=True, timeout=30, capture_output=True, text=True)
            assert result.stdout.strip() == '15'
            assert [file.read_bytes() for file in files] == fixtures
            records.append({'ordinary_worker_read_write_open': [True, True],
                            'appcontainer_granted_read': True, 'appcontainer_granted_write_open': False,
                            'appcontainer_protected_read': False, 'appcontainer_protected_write_open': False,
                            'both_files_unchanged': True})
    data = {'compiler': version, 'platform': platform.platform(), 'trials': records,
            'source_sha256': sha256(source.read_bytes()).hexdigest()}
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(data, file, indent=2)
        file.write('\n')


if __name__ == '__main__':
    main()

"""Export fresh matrix YAML and run it in an existing mpsiem release library.

PYTHONPATH=src:tests python tests/tools/run_xml_matrix_acceptance.py OUTPUT_DIR --rust-root MPSIEM_RUST_ROOT
Builds only the scratch checker in OUTPUT_DIR; never modifies the Rust checkout.
Returns nonzero for every runtime mismatch, including the recorded appendix gaps.
"""
import argparse
import json
from pathlib import Path
import subprocess

from tools.export_xml_matrix_acceptance import export


def build_checker(rust_root: Path, output_dir: Path):
    deps = rust_root / 'target/release/deps'
    fingerprints = rust_root / 'target/release/.fingerprint'
    # cargo check/clippy can run after the release build. Those invocations
    # produce a hashed .rmeta, while the linked mpsiem library is unhashed.
    builds = (p for p in fingerprints.glob('mpsiem-*/lib-mpsiem.json')
              if not (deps / f'lib{p.parent.name}.rmeta').exists())
    fingerprint = max(builds, key=lambda p: p.stat().st_mtime)
    metadata = json.loads(fingerprint.read_text())
    source = Path(__file__).with_name('check_xml_matrix.rs')
    binary = (output_dir / 'check_xml_matrix').resolve()
    command = ['rustc', '--edition=2021', str(source), '-L', f'dependency={deps}',
               '-L', f'native={deps}', '--extern', f'mpsiem={deps}/libmpsiem.rlib']
    for crate in ('vrl', 'serde_json', 'serde_yaml', 'log'):
        digest = next(value for _, name, _, value in metadata['deps'] if name == crate)
        matches = [p for p in fingerprints.glob(crate+'-*/lib-'+crate)
                   if int.from_bytes(bytes.fromhex(p.read_text()), 'little') == digest]
        assert len(matches) == 1, (crate, matches)
        suffix = matches[0].parent.name[len(crate)+1:]
        library = deps / f'lib{crate}-{suffix}.rlib'
        assert library.exists(), library
        command += ['--extern', f'{crate}={library}']
    command += ['-o', str(binary)]
    (output_dir / 'build-command.json').write_text(json.dumps(command, indent=2)+'\n')
    subprocess.run(command, check=True)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('--rust-root', type=Path, required=True)
    args = parser.parse_args()
    count = export(args.output_dir)
    binary = build_checker(args.rust_root, args.output_dir)
    print(f'Executing {count} freshly exported YAML cases', flush=True)
    return subprocess.run([str(binary), str(args.output_dir)]).returncode


if __name__ == '__main__':
    raise SystemExit(main())

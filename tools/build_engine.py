"""
Build the simulator's Rust engine and put it where a checkout can be imported from, without installing it:

    venv/Scripts/python tools/build_engine.py [<simulator dir>]      (default: sbbtracker/SBBBattleSim)

then run with PYTHONPATH="<simulator dir>/rust/python/python". Needs Rust (https://rustup.rs). `pip install --no-deps
./sbbtracker/SBBBattleSim/rust/python` builds the same engine and installs it.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def build(simulator: Path) -> Path:
    """Where the sbbfight package can be imported from."""
    rust = simulator.resolve() / 'rust'
    # (Each checkout compiles in a folder of its own. In a shared one cargo takes two checkouts for the same code, and gives
    # the second the engine of the first.)
    done = subprocess.run(['cargo', 'build', '--release', '--locked', '-p', 'sbbfight', '--message-format=json',
                           '--target-dir', str(rust / 'target')], cwd=rust,
                          env={'PYO3_PYTHON': sys.executable, **os.environ}, stdout=subprocess.PIPE, text=True)
    if done.returncode:
        raise SystemExit(f'the engine in {rust} does not compile')
    built = [message for message in map(json.loads, done.stdout.splitlines())
             if message.get('reason') == 'compiler-artifact' and message['target']['name'] == '_engine']
    library = next(Path(file) for file in built[-1]['filenames'] if Path(file).suffix in ('.dll', '.so', '.dylib'))
    package = rust / 'python' / 'python'
    shutil.copy2(library, package / 'sbbfight' / ('_engine.pyd' if library.suffix == '.dll' else '_engine.abi3.so'))
    return package


if __name__ == '__main__':
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / 'sbbtracker' / 'SBBBattleSim'))

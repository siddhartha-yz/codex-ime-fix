"""Test the locally installed modules without writing to the application."""
import argparse
import mmap
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import fix


def extract(archive, dest):
    # The fixture provides only a schema, suggestion, and stub services.
    # Load the actual ProseMirror, placeholder and prediction modules locally.
    with archive.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        def locate(*args):
            pos = data.find(*args)
            if pos < 0:
                raise ValueError(f"Unsupported local asset: {args[0]}")
            return pos

        modules = []
        view_key = b'dBFN' if data.find(b'dBFN:(function(') >= 0 else b'aRTe'
        for key in (b'rTVh', b'YG86', b'HLFh', b'f6KK', view_key):
            start = locate(key + b':(function(')
            part = data[start:start+150000]
            end = re.search(rb'\}\),[\w$]{4}:\(function\(', part)
            if not end:
                raise ValueError('Unknown module format')
            modules.append(part[:end.start()+2])
        for key, following in [(b'TBBz', b'dlg1'), (b'UwDf', b'FoiH')]:
            start = locate(key + b'(e,t,n){')
            end = locate(b'},' + following + b'(', start, start+14000)
            modules.append(data[start:end+1])
        (dest/'pm.js').write_bytes(b'const modules={' + b',\n'.join(modules) + b'};')
        start = locate(b'.ProseMirror .placeholder:before{content:attr')
        end = locate(b'.ProseMirror .ProseMirror-selectednode', start, start+3000)
        pred = locate(b'.ProseMirror .placeholder:has([data-cumberbatch])')
        last = locate(b'.ProseMirror .cumberbatch-content>p:last-child', pred, pred+6000)
        stop = locate(b'}', last, last+200) + 1
        (dest/'pm.css').write_bytes(data[start:end] + data[pred:stop])


def check_guards(archive, version):
    with archive.open('rb') as stream:
        _, _, member, offset, patched, _ = fix.read_member(stream, version)
        stream.seek(offset)
        data = stream.read(member['size'])
    assert fix.adapt(patched) == (data, patched, True)
    for case, modified in {
        'duplicate marker': data + fix.MARKER,
        'native handler': data.replace(b'compositionend:', b'compositionstart:()=>{},compositionend:'),
        'changed IME guard': data.replace(b'229===t.keyCode', b'0===t.keyCode'),
        'foreign patch': patched.replace(b'const imeStart=', b'const anotherStart='),
    }.items():
        try:
            fix.adapt(modified)
        except ValueError:
            continue
        raise AssertionError(f'Unexpectedly accepted {case}')
    print('Duplicate, native handler, changed guard, foreign patch: rejected', flush=True)


def check(resources):
    if os.geteuid() == 0:
        raise SystemExit('Run browser tests as an ordinary user.')
    version = fix.app_version(resources)
    print(f'Testing {version}', flush=True)
    original = resources/'webview.asar'
    installed = fix.manage(resources, 'status').endswith(': patched')
    if installed:
        original = resources/('webview.asar.before-ime-fix-' + version)
    with tempfile.TemporaryDirectory(prefix='ime-regression-') as tmp:
        d = Path(tmp)
        archive = d/'webview.asar'
        shutil.copyfile(original, archive)
        shutil.copyfile(resources/'linux-package-metadata.json', d/'linux-package-metadata.json')
        shutil.copyfile(HERE/'fixture.html', d/'fixture.html')
        assert fix.manage(d, 'status').endswith(': original')
        check_guards(archive, version)
        for mode in ('original', 'patched'):
            if mode == 'patched':
                fix.manage(d, 'install')
                assert fix.manage(d, 'install').endswith(': patched')
                if installed:
                    assert fix.same_file(archive, resources/'webview.asar'), 'Cannot recreate existing patch'
            extract(archive, d)
            subprocess.run(['node', HERE/'browser.cjs', mode], cwd=d, check=True)
        fix.manage(d, 'restore')
        assert fix.same_file(archive, original)
        print('Byte-exact restore: OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('resources', nargs='?', type=Path, default=fix.RESOURCES,
                        help='Resources directory of the installed or unpacked desktop app')
    check(parser.parse_args().resources)

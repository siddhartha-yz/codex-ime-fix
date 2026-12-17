#!/usr/bin/env python3
"""Offline, version-pinned Codex composer fix for ChatGPT Desktop on Linux."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile

RESOURCES = Path('/usr/lib/chatgpt/resources')
VERSION = '26.1204.51411'
CHUNK = 'webview/assets/async/231734.7ef8011f94.js'
# Integrity record of the supported, unmodified ASAR member.
ORIGINAL = '66c92af9c48a40a2408dcc86d4d7663fe7ce5c7620aeca0f5e0aeb9dedeff686'
ANCHOR = b'return i(l),{update:l}},props:{handleDOMEvents:{keydown:'
# t = EditorView, I = visible prediction, w = native hiddenForComposition meta.
# Run before ProseMirror starts composing, even without a preceding keyCode 229.
# The host's compositionend handler already resets the hidden flag.
PATCH = (
    b'const imeStart=()=>{if(null!=I(t))t.dispatch(t.state.tr.setMeta(w,!0))};'
    b't.dom.addEventListener("compositionstart",imeStart,true);'
    b'return i(l),{update:l,destroy(){'
    b't.dom.removeEventListener("compositionstart",imeStart,true)'
    b'}}},props:{handleDOMEvents:{keydown:'
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def entries(tree, prefix=''):
    for name, obj in tree['files'].items():
        path = prefix + name
        if 'files' in obj:
            yield from entries(obj, path + '/')
        elif 'offset' in obj:
            yield path, obj


def read_member(stream):
    stream.seek(0)
    first, size, payload, length = struct.unpack('<4I', stream.read(16))
    require(first == 4 and size == payload + 4 and size == 8 + ((length+3) & ~3)
            and size < 32 * 1024**2, 'Unsupported ASAR header')
    index = json.loads(stream.read(length))
    items = dict(entries(index))
    require(CHUNK in items, 'Unsupported bundle: expected composer chunk not found')
    obj = items[CHUNK]
    check = obj['integrity']
    require(check['algorithm'] == 'SHA256' and 0 < obj['size'] <= check['blockSize']
            <= 8 * 1024**2, 'Unsupported ASAR integrity layout')
    start = 8 + size + int(obj['offset'])
    stream.seek(start)
    data = stream.read(obj['size'])
    digest = hashlib.sha256(data).hexdigest()
    require(len(data) == obj['size'] and check['hash'] == digest
            and check['blocks'] == [digest], 'Composer ASAR integrity mismatch')
    patched = data.count(PATCH) == 1
    original = data.replace(PATCH, ANCHOR, 1) if patched else data
    require(original.count(ANCHOR) == 1 and
            (hashlib.sha256(original).hexdigest() if patched else digest) == ORIGINAL,
            'Unknown composer build or another patch is present')
    return index, items, start, data, patched


def write_patch(src, dst):
    index, items, start, data, patched = read_member(src)
    require(not patched, 'Already patched')
    obj = items[CHUNK]
    new = data.replace(ANCHOR, PATCH, 1)
    change = len(new) - len(data)
    require(len(new) <= obj['integrity']['blockSize'], 'Would cross a block boundary')
    digest = hashlib.sha256(new).hexdigest()
    obj['integrity'].update(hash=digest, blocks=[digest])
    obj['size'] = len(new)
    for info in items.values():
        if int(info['offset']) > int(obj['offset']):
            info['offset'] = str(int(info['offset']) + change)
    raw = json.dumps(index, ensure_ascii=False, separators=(',', ':')).encode()
    aligned = (len(raw) + 3) & ~3
    dst.write(struct.pack('<4I', 4, aligned + 8, aligned + 4, len(raw)))
    dst.write(raw)
    dst.write(bytes(aligned - len(raw)))
    count = int(obj['offset'])
    src.seek(start - count)
    while count:
        block = src.read(min(count, 1024**2))
        require(block, 'Truncated source archive')
        dst.write(block)
        count -= len(block)
    dst.write(new)
    src.seek(start + len(data))
    shutil.copyfileobj(src, dst, 1024**2)


def snapshot(path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


def same_file(a, b):
    with a.open('rb') as x, b.open('rb') as y:
        while True:
            data = x.read(1024**2)
            if data != y.read(1024**2):
                return False
            if not data:
                return True


def manage(root, action):
    version = json.loads((root/'linux-package-metadata.json').read_text())['version']
    require(version == VERSION, f'Unsupported version {version}; expected {VERSION}')
    live = root/'webview.asar'
    backup = root/('webview.asar.before-ime-fix-' + VERSION)
    require(live.is_file() and not live.is_symlink() and not backup.is_symlink(),
            'Expected regular files, not symlinks')
    before = snapshot(live)
    with live.open('rb') as src:
        patched = read_member(src)[-1]
    if action == 'status' or patched == (action == 'install'):
        return version + (': patched' if patched else ': original')
    if root == RESOURCES:
        require(os.geteuid() == 0, 'Run install/restore from your own terminal with sudo')
    # Recreate the expected patched file before restoring. Never overwrite a later
    # package update or independent change elsewhere in the archive.
    source = live if action == 'install' else backup
    with tempfile.NamedTemporaryFile(dir=root, prefix='.ime-', delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with source.open('rb') as src, temp.open('w+b') as dst:
            write_patch(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
            require(read_member(dst)[-1], 'Staged composer did not validate')
        require(snapshot(live) == before, 'Package changed during operation')
        if action == 'install':
            if backup.exists():
                require(same_file(live, backup), 'Existing backup differs; refusing to overwrite')
            else:
                os.link(live, backup)
            temp.chmod(live.stat().st_mode & 0o777)
            os.replace(temp, live)
        else:
            require(same_file(temp, live), 'Archive changed since install; refusing to restore')
            os.replace(backup, live)
        fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)
    return version + (': installed' if action == 'install' else ': restored') + '. Fully quit and reopen ChatGPT.'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['status', 'install', 'restore'])
    try:
        print(manage(RESOURCES, parser.parse_args().action))
    except (OSError, ValueError, KeyError, struct.error) as exc:
        sys.exit(f'Error: {exc}')

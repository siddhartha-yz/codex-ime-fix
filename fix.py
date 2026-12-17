#!/usr/bin/env python3
"""Offline, compatibility-checked Codex composer fix for ChatGPT Desktop on Linux."""
import argparse
import fcntl
import hashlib
import json
import mmap
import os
import re
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

RESOURCES = Path('/usr/lib/chatgpt/resources')
MARKER = b'"cumberbatch-composition"'
# Preserve the original integrity pin and byte-exact rollback for v1 users.
V1 = '26.1204.51411'
V1_ORIGINAL = '66c92af9c48a40a2408dcc86d4d7663fe7ce5c7620aeca0f5e0aeb9dedeff686'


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


# Find the single prediction plugin, not a filename or a chunk number.
def composer_member(stream, base, items):
    with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        pos = data.find(MARKER, base)
        require(pos >= 0 and data.find(MARKER, pos + 1) < 0,
                'Expected exactly one prediction marker; leaving the app unchanged')
    members = [obj for path, obj in items.items()
               if path.startswith('webview/') and path.endswith('.js')
               and int(obj['offset']) <= pos - base < int(obj['offset']) + obj['size']]
    require(len(members) == 1, 'Prediction marker is not in a unique JavaScript member')
    return members[0]


# Recover the visibility predicate and hide flag from the existing IME guard.
# Only simple local JS identifiers can be substituted. Unknown shapes fail closed.
KEYDOWN = re.compile(
    rb'\},props:\{handleDOMEvents:\{keydown:\(e,t\)=>\(229===t\.keyCode&&null!='
    rb'(?P<visible>[a-zA-Z_$][\w$]*)\(e\)&&\(e\.dispatch\(e\.state\.tr\.setMeta\('
    rb'(?P<meta>[a-zA-Z_$][\w$]*),!0\)\),(?P<reset>[a-zA-Z_$][\w$]*)\(e\)\),!1\),')
VIEW = re.compile(rb'view:(?P<view>[a-zA-Z_$][\w$]*)=>\{let (?P<update>[a-zA-Z_$][\w$]*)=\(\)=>\{')
HOOK = re.compile(rb'return (?P<init>[a-zA-Z_$][\w$]*)\((?P<cb>[a-zA-Z_$][\w$]*)\),\{update:(?P=cb)(?=[,}])')


def adapt(data):
    """Return original, patched, and installation state. Never execute bundle code."""
    require(data.count(MARKER) == 1, 'Missing or ambiguous prediction plugin')
    marker = data.index(MARKER)
    keys = list(KEYDOWN.finditer(data, marker, marker + 12000))
    require(len(keys) == 1, 'Unknown IME keydown handler')
    key = keys[0]
    views = list(VIEW.finditer(data, marker, key.start()))
    require(len(views) == 1, 'Unknown prediction view lifecycle')
    view = views[0]
    before = data[marker:key.start()]
    after = data[key.end():key.end()+1500]
    visible, meta, reset = key.groups()
    editor, update = view.groups()
    visible_fn = re.escape(visible) + rb'\(e\)\{return [\w$]+\(e\)\?[\w$]+\.getState\(e\.state\)\?\.prediction\.text\?\?null:null\}'
    require(data[:marker].endswith(b',' + meta + b'=')
            and re.search(rb'function ' + visible_fn, before)
            and b'.dataset.cumberbatch=' in before
            and b'.widget(1,' in before
            and b'.getState(' + editor + b'.state)?.prediction' in before[view.end() - marker:]
            and b'.composing&&' in before
            and b'?.hiddenForComposition!==!0' in before
            and b'e.getMeta(' + meta + b')' in before
            and b'hiddenForComposition:' in before
            and b'function ' + reset + b'(e){' in before
            and b'.tr.setMeta(' + meta + b',!1)' in before
            and b'compositionend:e=>(' + reset + b'(e),!1)' in after
            and b'handleKeyDown' in after and b'"Tab"' in after,
            'Prediction state or composition lifecycle changed')
    hooks = list(HOOK.finditer(data, view.end(), key.start()))
    require(len(hooks) == 1 and hooks[0]['cb'] == update, 'Unknown prediction update hook')
    hook = hooks[0]
    require(len({editor, update, visible, meta, hook['init'], b'imeStart'}) == 6,
            'Ambiguous local identifier bindings')
    original = hook[0] + b'}'
    # Capture before the normal ProseMirror handler. Native compositionend resets
    # the flag. Detach the listener with the corresponding plugin view.
    replacement = (
        b'const imeStart=()=>{if(null!=' + visible + b'(' + editor + b'))' +
        editor + b'.dispatch(' + editor + b'.state.tr.setMeta(' + meta + b',!0))};' +
        editor + b'.dom.addEventListener("compositionstart",imeStart,true);' +
        hook[0] + b',destroy(){' + editor +
        b'.dom.removeEventListener("compositionstart",imeStart,true)}}')
    end = key.start()
    installed = before.endswith(replacement)
    old = replacement if installed else original
    start = end - len(old)
    require(data[start:end] == old and data[start-1:start] == b';',
            'Another view hook is present')
    context = data[marker:start] + after.split(b'handleKeyDown', 1)[0]
    require(b'compositionstart' not in context.lower() and b'imeStart' not in context,
            'Existing composition handler detected; check native behavior before patching')
    return (data[:start] + original + data[end:],
            data[:start] + replacement + data[end:], installed)


def app_version(root):
    meta = json.loads((root/'linux-package-metadata.json').read_text())
    version = meta['version']
    require(meta.get('codexAppBrand') == 'chatgpt' and isinstance(version, str)
            and re.fullmatch(r'[0-9]+(?:\.[0-9]+){2,3}', version),
            'Unrecognized Linux desktop package')
    return version


def read_member(stream, version):
    stream.seek(0)
    first, size, payload, length = struct.unpack('<4I', stream.read(16))
    require(first == 4 and size == payload + 4 and size == 8 + ((length+3) & ~3)
            and size < 32 * 1024**2, 'Unsupported ASAR header')
    index = json.loads(stream.read(length))
    items = dict(entries(index))
    obj = composer_member(stream, 8 + size, items)
    check = obj['integrity']
    require(check['algorithm'] == 'SHA256' and 0 < obj['size'] <= check['blockSize']
            <= 8 * 1024**2, 'Unsupported ASAR integrity layout')
    start = 8 + size + int(obj['offset'])
    stream.seek(start)
    data = stream.read(obj['size'])
    digest = hashlib.sha256(data).hexdigest()
    require(len(data) == obj['size'] and check['hash'] == digest
            and check['blocks'] == [digest], 'Composer ASAR integrity mismatch')
    original, new, patched = adapt(data)
    if version == V1:
        require((hashlib.sha256(original).hexdigest() if patched else digest) == V1_ORIGINAL,
                'Unexpected original composer for the first supported build')
    return index, items, obj, start, new, patched


def write_patch(src, dst, version):
    index, items, obj, start, new, patched = read_member(src, version)
    require(not patched, 'Already patched')
    old_size = obj['size']
    change = len(new) - old_size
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
    src.seek(start + old_size)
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
    require(action in ('status', 'install', 'restore'), 'Unknown action')
    version = app_version(root)
    live = root/'webview.asar'
    backup = root/('webview.asar.before-ime-fix-' + version)
    require(live.is_file() and not live.is_symlink() and not backup.is_symlink()
            and (not backup.exists() or backup.is_file()),
            'Expected regular files, not symlinks')
    before = snapshot(live)
    with live.open('rb') as src:
        patched = read_member(src, version)[-1]
    if action == 'status' or patched == (action == 'install'):
        return version + (': patched' if patched else ': original')
    if root == RESOURCES:
        require(os.geteuid() == OWNER, 'Run install/restore from your own terminal with sudo')
    # Recreate the expected patched file before restoring. Never overwrite a later
    # package update or independent change elsewhere in the archive.
    source = live if action == 'install' else backup
    with tempfile.NamedTemporaryFile(dir=root, prefix='.ime-', delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with source.open('rb') as src, temp.open('w+b') as dst:
            write_patch(src, dst, version)
            dst.flush()
            os.fsync(dst.fileno())
            require(read_member(dst, version)[-1], 'Staged composer did not validate')

        def check_source():
            require(snapshot(live) == before and app_version(root) == version,
                    'Package changed during operation')

        check_source()
        if action == 'install':
            if backup.exists():
                require(same_file(live, backup), 'Existing backup differs; refusing to overwrite')
            else:
                os.link(live, backup)
            temp.chmod(live.stat().st_mode & 0o777)
            check_source()
            os.replace(temp, live)
        else:
            require(same_file(temp, live), 'Archive changed since install; refusing to restore')
            check_source()
            os.replace(backup, live)
        fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)
    return version + (': installed' if action == 'install' else ': restored') + '. Fully quit and reopen ChatGPT.'


# Both package managers use an administrator-owned snapshot, never the checkout.
HELPER = Path('/usr/local/lib/codex-ime-fix/fix.py')
CONF = Path('/etc/apt/apt.conf.d/95codex-ime-fix')
DPKG_CONF = Path('/etc/dpkg/dpkg.cfg.d/95codex-ime-fix')
HOOKS = {'apt-hook': CONF, 'dpkg-hook': DPKG_CONF}
STAMP = Path('/var/lib/codex-ime-fix/last.json')
DPKG_DB = Path('/var/lib/dpkg')
OWNER = 0
SIGNATURE = b'# codex-ime-fix: managed APT helper v1\n'


def hook_config():
    return (f'// Managed by codex-ime-fix. Remove with auto-disable.\n'
            f'DPkg::Post-Invoke {{ "/usr/bin/python3 -I -S -B {HELPER} apt-hook || true"; }};\n'
            ).encode()


def dpkg_config():
    # Local .deb installers may call dpkg -i directly, without APT post-invoke.
    return (f'# Managed by codex-ime-fix. Remove with auto-disable.\n'
            f'post-invoke=/usr/bin/python3 -I -S -B {HELPER} dpkg-hook || true\n'
            ).encode()


def local_dpkg_install():
    # Never act on the host for a transaction targeting a different installation.
    root = Path(os.environ.get('DPKG_ROOT') or '/')
    return (os.environ.get('DPKG_HOOK_ACTION') in ('install', 'configure')
            and root/'var/lib/dpkg' == DPKG_DB
            and Path(os.environ.get('DPKG_ADMINDIR', '')) == DPKG_DB)


def protected(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode) and info.st_uid == OWNER and not info.st_mode & 0o022,
            f'Unsafe owner, permissions or file type: {path}')


def check_directory(directory):
    for parent in (*reversed(directory.parents), directory):
        protected(parent, directory=True)


def check_path(path):
    check_directory(path.parent)
    if os.path.lexists(path):
        protected(path)


def atomic_write(path, data):
    check_path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ime-', delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            temp.chmod(0o644)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def installed_copy():
    source = Path(__file__).read_bytes()
    return source if source.startswith(SIGNATURE) else SIGNATURE + source


def check_managed():
    for path in (HELPER, STAMP, *HOOKS.values()):
        if os.path.lexists(path):
            check_path(path)
    if CONF.exists():
        require(CONF.read_bytes() == hook_config(), f'Unrecognized APT configuration: {CONF}')
    if DPKG_CONF.exists():
        require(DPKG_CONF.read_bytes() == dpkg_config(), f'Unrecognized dpkg configuration: {DPKG_CONF}')
    if HELPER.exists():
        require(HELPER.read_bytes().startswith(SIGNATURE), f'Unexpected helper: {HELPER}')
    if STAMP.exists():
        require(json.loads(STAMP.read_bytes()).get('owner') == 'codex-ime-fix',
                f'Unrecognized state: {STAMP}')


def current_package():
    live = RESOURCES/'webview.asar'
    meta = RESOURCES/'linux-package-metadata.json'
    for path in (live, meta):
        check_path(path)
    return [list(snapshot(live)), list(snapshot(meta))]


def sync_package(force=False):
    # Most invocations concern other packages: only stat two files and read a
    # small stamp. Do not open the ASAR, run dpkg-query or reapply a manual fix.
    if not (RESOURCES/'webview.asar').exists():
        if force:
            raise ValueError('ChatGPT Desktop is not installed')
        return ''
    signature = current_package()
    last = json.loads(STAMP.read_bytes()) if STAMP.exists() else {}
    if not force and last.get('files') == signature:
        return ''
    version = app_version(RESOURCES)
    status = subprocess.run(
        ['/usr/bin/dpkg-query', f'--admindir={DPKG_DB}', '-W',
         '-f=${Status} ${Version}', 'chatgpt'], capture_output=True, text=True,
        timeout=10, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    require(status.returncode == 0 and status.stdout == 'install ok installed ' + version,
            'Skipping: chatgpt is not fully installed or version does not match dpkg')
    backup = RESOURCES/('webview.asar.before-ime-fix-' + version)
    check_path(backup)
    created = not backup.exists()
    try:
        result = manage(RESOURCES, 'install')
    except (ValueError, KeyError, TypeError, struct.error) as error:
        if not force and current_package() == signature:
            save_state(signature, f'{version}: skipped: {error}', last.get('backup'))
        raise
    owned = last.get('backup')
    if created and backup.is_file():
        # Keep just the current auto-created backup. Never remove a manual
        # backup or a file whose identity has changed since we created it.
        if owned and re.fullmatch(r'[0-9]+(?:\.[0-9]+){2,3}', owned['version']):
            old = RESOURCES/('webview.asar.before-ime-fix-' + owned['version'])
            if old != backup and old.is_file() and not old.is_symlink() and list(snapshot(old)) == owned['file']:
                old.unlink()
        owned = {'version': version, 'file': list(snapshot(backup))}
    save_state(current_package(), result, owned)
    return result


def save_state(files, result, backup):
    record = dict(owner='codex-ime-fix', files=files, result=result, backup=backup)
    atomic_write(STAMP, json.dumps(record).encode())


def hook_status():
    return ('APT: ' + ('enabled' if CONF.exists() else 'disabled') +
            '\ndpkg: ' + ('enabled' if DPKG_CONF.exists() else 'disabled'))


def auto_status():
    check_managed()
    if not any(p.exists() for p in HOOKS.values()):
        return hook_status()
    require(HELPER.exists(), 'Missing helper; run auto-enable again')
    last = json.loads(STAMP.read_bytes()) if STAMP.exists() else {}
    lines = [hook_status(), 'Last check: ' + last.get('result', 'not yet run')]
    if not (RESOURCES/'webview.asar').exists():
        lines.append('ChatGPT Desktop is not installed')
    elif last.get('files') != current_package():
        lines.append(f'Current: {app_version(RESOURCES)}: unchecked')
        lines.append('Rerun auto-enable to check the current build and update both hooks')
    elif not all(p.exists() for p in HOOKS.values()) or HELPER.read_bytes() != installed_copy():
        lines.append('Rerun auto-enable to update the installed hooks and helper')
    return '\n'.join(lines)


def automation(action):
    if action == 'auto-status':
        return auto_status()
    require(action in ('auto-enable', 'auto-disable', *HOOKS), 'Unknown automation action')
    if action == 'dpkg-hook' and not local_dpkg_install():
        return ''
    require(os.geteuid() == OWNER, 'Use sudo for auto-enable and auto-disable')
    if action == 'auto-enable':
        for directory in (HELPER.parent, STAMP.parent, DPKG_CONF.parent):
            check_directory(directory.parent)
            directory.mkdir(mode=0o755, exist_ok=True)
            check_directory(directory)
    if action == 'auto-disable' and not any(os.path.lexists(p) for p in (*HOOKS.values(), HELPER, STAMP)):
        return hook_status()
    # Never leave a package manager waiting for an advisory lock.
    check_path(CONF)
    lock = os.open(CONF.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_managed()
        if action == 'auto-disable':
            DPKG_CONF.unlink(missing_ok=True)
            CONF.unlink(missing_ok=True)
            HELPER.unlink(missing_ok=True)
            STAMP.unlink(missing_ok=True)
            return hook_status() + '\nThe current patch and its backup are unchanged.'
        if action in HOOKS:
            if not HOOKS[action].exists() or not HELPER.exists():
                return ''
            return sync_package()
        result = sync_package(force=True)
        atomic_write(HELPER, installed_copy())
        atomic_write(CONF, hook_config())
        atomic_write(DPKG_CONF, dpkg_config())
        return hook_status() + '\n' + result
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['status', 'install', 'restore', 'auto-enable',
                                           'auto-disable', 'auto-status', *HOOKS])
    action = parser.parse_args().action
    try:
        if action in ('install', 'restore', 'status'):
            if action == 'restore':
                require(not any(os.path.lexists(p) for p in HOOKS.values()),
                        'Run auto-disable before restoring')
            result = manage(RESOURCES, action)
        else:
            result = automation(action)
        if result:
            print(result)
    except (OSError, ValueError, KeyError, TypeError, struct.error, subprocess.SubprocessError) as exc:
        if action in HOOKS:
            print(f'codex-ime-fix: {exc}', file=sys.stderr)
            return
        sys.exit(f'Error: {exc}')


if __name__ == '__main__':
    main()

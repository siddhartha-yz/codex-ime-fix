"""Run the post-invoke hook using real APT/dpkg, a private database and inert packages."""
import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import fix


def run(*args, env=None, success=True):
    p = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=env, timeout=60)
    if (p.returncode == 0) != success:
        raise RuntimeError(f'{args}: {p.returncode}\n{p.stdout}')
    return p.stdout


def small_bundle(resources):
    """Use only the original composer member; never run a vendor package script."""
    version = fix.app_version(resources)
    archive = resources/'webview.asar'
    if fix.manage(resources, 'status').endswith(': patched'):
        archive = resources/('webview.asar.before-ime-fix-' + version)
    with archive.open('rb') as f:
        _, _, obj, start, _, _ = fix.read_member(f, version)
        f.seek(start)
        code = f.read(obj['size'])
    obj['offset'] = '0'
    header = json.dumps({'files': {'webview': {'files': {'renamed.js': obj}}}}).encode()
    aligned = (len(header) + 3) & ~3
    return struct.pack('<4I', 4, 8+aligned, 4+aligned, len(header)) + header.ljust(aligned, b'\0') + code


def scenario(root, next_resources):
    conf = root/'etc/apt/apt.conf.d/95codex-ime-fix'
    dpkg_conf = root/'etc/dpkg/dpkg.cfg.d/95codex-ime-fix'
    helper = root/'usr/local/lib/codex-ime-fix/fix.py'
    stamp = root/'var/lib/codex-ime-fix/last.json'
    live = root/'usr/lib/chatgpt/resources/webview.asar'
    for dest in ('etc/apt/apt.conf.d', 'etc/apt/preferences.d', 'etc/apt/sources.list.d',
                 'var/lib/apt/lists/partial', 'var/lib/dpkg/info', 'var/lib/dpkg/updates',
                 'var/lib/dpkg/triggers', 'var/cache/apt/archives/partial', 'var/log/apt',
                 'usr/local/lib', 'etc/dpkg'):
        (root/dest).mkdir(parents=True, exist_ok=True)
    (root/'var/lib/dpkg/status').touch()
    (root/'etc/apt/sources.list').touch()
    config = root/'apt.conf'
    config.write_text(f'''
Dir "{root}/";
Dir::Etc::Parts "{conf.parent}/";
Dir::Etc::main "{root}/etc/apt/apt.conf";
Dir::State::status "{root}/var/lib/dpkg/status";
Dir::Bin::dpkg "/usr/bin/dpkg";
Dir::Bin::methods "/usr/lib/apt/methods";
Dir::Bin::solvers "/usr/lib/apt/solvers";
Dir::Bin::planners "/usr/lib/apt/planners";
DPkg::Options {{ "--root={root}"; "--force-not-root"; "--log={root}/var/log/dpkg.log"; }};
''')
    # dpkg reads configuration from the host, not --root. Load our exact
    # generated fragment through a private HOME instead of writing to /etc.
    (root/'.dpkg.cfg').symlink_to(dpkg_conf)
    env = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LC_ALL='C', APT_CONFIG=str(config),
               HOME=str(root))
    # Rebase the test copy only. Production never accepts an alternate root or
    # trusts a user-supplied directory/environment variable in a privileged hook.
    runner = root/'test-fix.py'
    code = Path(fix.__file__).read_text()
    code = code.replace("Path('/usr/", f"Path('{root}/usr/").replace(
        "Path('/etc/", f"Path('{root}/etc/").replace("Path('/var/", f"Path('{root}/var/")
    code = code.replace('OWNER = 0', 'OWNER = os.geteuid()')
    code = code.replace('        protected(parent, directory=True)',
                        f"        if parent.is_relative_to('{root}'):\n            protected(parent, directory=True)")
    runner.write_text(code)
    assert str(root) in code and str(fix.RESOURCES) in code
    assert f'--root={root}' in run('/usr/bin/apt-config', 'dump', env=env)

    def cli(action, success=True):
        return run('/usr/bin/python3', '-I', '-S', runner, action, success=success)

    def install(version, bundle=None, direct=False):
        name = 'chatgpt' if bundle is not None else 'unrelated'
        src = root/f'{name}-{version}'
        (src/'DEBIAN').mkdir(parents=True)
        (src/'DEBIAN/control').write_text(
            f'Package: {name}\nArchitecture: all\nVersion: {version}\n'
            'Maintainer: Test <test@example.invalid>\nDescription: inert fixture\n')
        if bundle is not None:
            dest = src/live.relative_to(root)
            dest.parent.mkdir(parents=True)
            dest.write_bytes(bundle)
            (dest.parent/'linux-package-metadata.json').write_text(json.dumps(
                dict(version=version, codexAppBrand='chatgpt')))
        deb = root/f'{name}-{version}.deb'
        run('/usr/bin/dpkg-deb', '--root-owner-group', '--build', src, deb)
        if direct:
            return run('/usr/bin/dpkg', f'--root={root}', '--force-not-root',
                       f'--log={root}/var/log/dpkg.log', '--force-confdef', '--force-confold',
                       '-i', deb, env=env)
        return run('/usr/bin/apt-get', '-y', 'install', deb, env=env)

    old = small_bundle(fix.RESOURCES)
    new = small_bundle(next_resources) if next_resources else old
    install('1.0.0', old)
    assert 'disabled' in cli('auto-status') and live.read_bytes() == old
    # Mirror a machine where the first release has already been installed.
    cli('install')
    manual = live.parent/'webview.asar.before-ime-fix-1.0.0'
    initial = fix.snapshot(live)
    assert 'enabled' in cli('auto-enable') and 'patched' in cli('status')
    assert initial == fix.snapshot(live)
    assert manual.read_bytes() == old
    initial = fix.snapshot(live)
    cli('auto-enable')
    assert initial == fix.snapshot(live)
    assert str(helper) in run('/usr/bin/apt-config', 'dump', env=env)
    assert 'auto-disable' in cli('restore', success=False)
    assert not helper.stat().st_mode & 0o022
    print('Opt-in, idempotent enable and restore guard: OK')
    # Reproduce an APT-only installation missing a local .deb upgrade.
    dpkg_conf.rename(root/'saved-fragment')
    assert '1.0.1: installed' in install('1.0.1', new)
    install('1.1.0', new, direct=True)
    status = cli('auto-status')
    assert 'APT: enabled' in status and 'dpkg: disabled' in status
    assert '1.1.0: unchecked' in status and live.read_bytes() == new
    (root/'saved-fragment').rename(dpkg_conf)
    for overrides in ({'DPKG_ROOT': '/other'}, {'DPKG_ADMINDIR': '/other'},
                      {'DPKG_HOOK_ACTION': 'unpack'}):
        hook_env = dict(env, DPKG_HOOK_ACTION='install', DPKG_ROOT=str(root),
                        DPKG_ADMINDIR=str(root/'var/lib/dpkg'))
        run('/usr/bin/python3', '-I', '-S', helper, 'dpkg-hook', env=hook_env | overrides)
        assert live.read_bytes() == new
    dpkg_conf.unlink()
    assert '1.1.0: installed' in cli('auto-enable')
    assert 'dpkg: enabled' in cli('auto-status') and 'patched' in cli('status')
    assert not dpkg_conf.stat().st_mode & 0o022
    print('Missed local upgrade detected and repaired on migration: OK')
    runner.rename(root/'checkout-offline')
    report = install('1.2.0', new, direct=True)
    (root/'checkout-offline').rename(runner)
    assert '1.2.0: installed' in report and 'patched' in cli('status'), report
    assert 'unchecked' not in cli('auto-status')
    assert (live.parent/'webview.asar.before-ime-fix-1.2.0').read_bytes() == new
    print('Direct dpkg -i upgrade patched with checkout offline: OK')
    initial = fix.snapshot(live)
    before = fix.snapshot(stamp)
    install('1')
    assert before == fix.snapshot(stamp) and initial == fix.snapshot(live)
    # Only the installed snapshot may be used by APT.
    runner.rename(root/'checkout-offline')
    report = install('2.0.0', new)
    (root/'checkout-offline').rename(runner)
    assert report.count('2.0.0: installed') == 1, report
    assert 'patched' in cli('status')
    assert manual.read_bytes() == old
    assert (live.parent/'webview.asar.before-ime-fix-2.0.0').read_bytes() == new
    print('Unrelated package skipped; actual APT upgrade patched with checkout offline: OK')
    bad = new.replace(fix.MARKER, b'X' * len(fix.MARKER))
    report = install('3.0.0', bad)
    assert 'codex-ime-fix:' in report and live.read_bytes() == bad, report
    assert 'skipped' in cli('auto-status')
    assert not (live.parent/'webview.asar.before-ime-fix-3.0.0').exists()
    before = fix.snapshot(stamp)
    install('2')
    assert before == fix.snapshot(stamp)
    print('Incompatible version untouched; apt-get succeeded; warning recorded: OK')
    report = install('3.1.0', bad, direct=True)
    assert 'codex-ime-fix:' in report and live.read_bytes() == bad, report
    assert '3.1.0: skipped' in cli('auto-status')
    print('Incompatible version untouched; dpkg -i succeeded; warning recorded: OK')
    install('4.0.0', new)
    assert 'patched' in cli('status')
    assert not (live.parent/'webview.asar.before-ime-fix-2.0.0').exists()
    assert manual.read_bytes() == old
    cli('auto-disable')
    assert not any(p.exists() for p in (conf, dpkg_conf, helper, stamp))
    assert 'disabled' in cli('auto-disable')
    assert 'patched' in cli('status')
    cli('restore')
    assert live.read_bytes() == new
    install('5.0.0', new)
    assert live.read_bytes() == new
    install('6.0.0', new, direct=True)
    assert live.read_bytes() == new
    print('Recovered on next compatible build, disabled, restored, stayed off: OK')
    conf.write_text('// managed by another tool')
    cli('auto-enable', success=False)
    assert conf.read_text() == '// managed by another tool'
    conf.unlink()
    dpkg_conf.write_text('# managed by another tool')
    cli('auto-enable', success=False)
    cli('auto-disable', success=False)
    assert dpkg_conf.read_text() == '# managed by another tool'
    dpkg_conf.unlink()
    helper.symlink_to(runner)
    cli('auto-enable', success=False)
    assert helper.is_symlink() and not conf.exists()
    print('Refused conflicting APT/dpkg configs and symlinked helper: OK')


if __name__ == '__main__':
    if os.geteuid() == 0 or not __debug__:
        raise SystemExit('Run as an ordinary user, with assertions enabled')
    parser = argparse.ArgumentParser()
    parser.add_argument('resources', type=Path, nargs='?', help='Optional second Linux build')
    args = parser.parse_args()
    os.umask(0o022)
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='ime-apt-') as temp:
        scenario(Path(temp), args.resources)

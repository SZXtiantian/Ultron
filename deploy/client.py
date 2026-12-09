"""Pinned Node and client assets, entirely inside the chosen deployment root."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import tarfile
import time
from urllib.request import urlopen
import zipfile

NODE_VERSION='24.16.0'


def install_client(root, source, *, node_archive=None):
    root=Path(root).resolve();source=Path(source).resolve()
    system={'Windows':'win','Linux':'linux','Darwin':'darwin'}.get(platform.system())
    arch={'AMD64':'x64','x86_64':'x64','aarch64':'arm64','arm64':'arm64'}.get(platform.machine())
    if not system or not arch:raise ValueError('Unsupported Node platform')
    suffix='zip' if system=='win' else 'tar.xz'
    name=f'node-v{NODE_VERSION}-{system}-{arch}'
    filename=f'{name}.{suffix}';base=f'https://nodejs.org/dist/v{NODE_VERSION}/'
    cache=root/'var/cache/node';cache.mkdir(parents=True,exist_ok=True)
    archive=Path(node_archive).resolve() if node_archive else cache/filename
    with urlopen(base+'SHASUMS256.txt',timeout=30) as response:
        sums=dict((parts[1].lstrip('*'),parts[0]) for line in response.read().decode().splitlines() if len(parts:=line.split())==2)
    expected=sums[filename]
    if not archive.exists():
        if node_archive:raise ValueError('Node archive not found')
        with urlopen(base+filename,timeout=60) as response,archive.open('wb') as target:shutil.copyfileobj(response,target)
    with archive.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(stream.read()).hexdigest()
    if digest!=expected:raise ValueError('Node archive SHA256 mismatch')
    runtime=root/'runtime';runtime.mkdir(exist_ok=True)
    destination=runtime/'node'
    if destination.exists():raise ValueError('Node runtime already exists; use a fresh installation')
    extraction=cache/'unpack';extraction.mkdir(exist_ok=True)
    def safe(member_name):
        path=PurePosixPath(member_name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0]!=name:
            raise ValueError('Invalid Node archive member')
    if suffix=='zip':
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.namelist():safe(member)
            bundle.extractall(extraction)
    else:
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                safe(member.name)
                if member.isdev():raise ValueError('Unexpected archive device')
                if member.issym() or member.islnk():
                    target=(extraction/member.name).parent/member.linkname if member.issym() else extraction/member.linkname
                    if not target.resolve().is_relative_to(extraction/name):raise ValueError('Archive link escapes runtime')
            bundle.extractall(extraction)
    unpacked=(extraction/name).resolve()
    if not unpacked.is_relative_to(root) or not destination.resolve().is_relative_to(root):
        raise ValueError('Runtime move escapes deployment')
    # Windows file scanners may briefly hold newly extracted directories open.
    for attempt in range(12):
        try:
            unpacked.rename(destination);break
        except PermissionError:
            if attempt==11:raise
            time.sleep(.5)
    node=destination/('node.exe' if system=='win' else 'bin/node')
    npm=destination/('node_modules/npm/bin/npm-cli.js' if system=='win' else 'lib/node_modules/npm/bin/npm-cli.js')
    target=root/'client'
    if target.exists():raise ValueError('Client destination already exists')
    target.mkdir()
    for filename in ('package.json','package-lock.json','tsconfig.json'):shutil.copyfile(source/filename,target/filename)
    shutil.copytree(source/'src',target/'src')
    environment={**os.environ,'PATH':str(node.parent)+os.pathsep+os.environ.get('PATH','')}
    for args in (['ci','--ignore-scripts'],['run','build'],['prune','--omit=dev','--ignore-scripts']):
        subprocess.run([str(node),str(npm),*args],cwd=target,env=environment,check=True)
    # Resolved, checked descendants only; source belongs to the disposable build copy.
    build_source=target/'src'
    if not build_source.resolve().is_relative_to(root):raise ValueError('Invalid client build path')
    shutil.rmtree(build_source)
    (target/'tsconfig.json').unlink()
    if not node_archive:archive.unlink()
    extraction.rmdir();cache.rmdir()
    return {'node':NODE_VERSION,'client':'0.4.1-dev.1'}

"""Run the isolated, password-protected Windows review site on a temporary HTTPS tunnel."""
import asyncio
import getpass
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.request

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE / 'backend'))
HOME = Path(os.environ['LOCALAPPDATA']) / 'QiyuReview'
ACCOUNT = HOME / 'access.json'
STATUS = HOME / 'status.json'
STOP = HOME / 'stop.txt'
FRONT = CODE / 'frontend'
QR = FRONT / '.demo' / '评审入口.png'
BINARY = HOME / 'cloudflared-2026.12.2.exe'
DIGEST = '6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264'
DOMAIN = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com\b')


def safe_write(path, data):
    temporary = path.with_suffix('.new')
    temporary.write_text(json.dumps(data, ensure_ascii=False), 'utf8')
    os.replace(temporary, path)


def status():
    return json.loads(STATUS.read_text('utf8')) if STATUS.exists() else {}


def acquire():
    handle = (HOME / 'instance.lock').open('a+b')
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def running():
    lock = acquire()
    if lock:
        lock.close()
    return lock is None


def configure():
    from review_access import verifier
    handle = acquire()
    if not handle:
        sys.exit('评审服务仍在运行，请先关闭。')
    with handle:
        user = input('账号：').strip()
        secret = getpass.getpass('密码（输入时不显示）：')
        if not 1 <= len(user) <= 80 or not 8 <= len(secret) <= 160 or secret != getpass.getpass('再次输入密码：'):
            raise ValueError('账号或密码不符合长度要求，或两次密码不一致。')
        salt = secrets.token_bytes(16)
        safe_write(ACCOUNT, {'format': 1, 'salt': salt.hex(), 'digest': verifier(user, secret, salt).hex()})
    print('登录设置已保存。')


async def tunnel_address(process):
    while line := await process.stdout.readline():
        if match := DOMAIN.search(line.decode('utf8', 'replace')):
            return match[0]
    raise RuntimeError('没有取得公网地址。')


async def drain(stream):
    # Do not keep requests, connection tokens, credentials or tunnel logs.
    while await stream.read(16384):
        pass


def check_login(origin):
    with urllib.request.urlopen(origin + '/', timeout=7) as response:
        return response.url == origin + '/' and response.status == 200 and b'/auth/login' in response.read(24000)


async def serve():
    import uvicorn
    from review_access import ModelBudget, ReviewGate, load_account

    load_account(ACCOUNT)
    if not BINARY.is_file() or hashlib.sha256(BINARY.read_bytes()).hexdigest() != DIGEST:
        raise RuntimeError('穿透程序缺失或版本校验失败。')
    os.environ.update(QIYU_DB=str(HOME / 'review.sqlite3'), QIYU_KEY_MODE='environment')
    os.environ.pop('QIYU_STATIC_DIR', None)
    import main
    if not main.deepseek.status()['configured']:
        raise RuntimeError('本机暂未配置模型。')
    main.deepseek.request_guard = ModelBudget(HOME / 'usage.sqlite3')
    run_id = secrets.token_hex(12)
    info = {'id': run_id, 'version': main.app.version, 'started': int(time.time())}
    safe_write(STATUS, dict(info, state='starting'))
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'LOCALAPPDATA', 'USERPROFILE', 'PROGRAMDATA', 'PATH'}}
    # Reserve our own loopback socket before starting the tunnel. Never redirect an existing demo.
    with socket.socket(socket.AF_INET) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        process = await asyncio.create_subprocess_exec(
            str(BINARY), 'tunnel', '--no-autoupdate', '--metrics', '127.0.0.1:0',
            '--protocol', 'http2', '--url', f'http://127.0.0.1:{port}',
            cwd=HOME, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        server, task = None, None
        try:
            origin = await asyncio.wait_for(tunnel_address(process), 45)
            logs = asyncio.create_task(drain(process.stdout))
            os.environ['QIYU_ORIGIN'] = origin
            app = ReviewGate(main.app, origin, ACCOUNT, FRONT / 'dist')
            server = uvicorn.Server(uvicorn.Config(app, proxy_headers=False, access_log=False,
                server_header=False, log_level='warning', timeout_graceful_shutdown=8, limit_concurrency=80))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            info.update(url=origin, port=port)
            safe_write(STATUS, dict(info, state='connecting'))
            start = time.monotonic()
            ready = False
            while not task.done() and process.returncode is None:
                if STOP.exists() and STOP.read_text('ascii').strip() == run_id:
                    break
                if not ready and server.started:
                    try:
                        ready = await asyncio.to_thread(check_login, origin)
                    except OSError:
                        pass
                    if ready:
                        QR.parent.mkdir(exist_ok=True)
                        result = subprocess.run(['node.exe', str(HERE / 'qr.cjs'), origin, str(QR)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12,
                            creationflags=subprocess.CREATE_NO_WINDOW)
                        safe_write(STATUS, dict(info, state='ready', qr=result.returncode == 0))
                    elif time.monotonic() - start > 150:
                        raise RuntimeError('公网登录页未能连通，已停止此次穿透。')
                await asyncio.sleep(0.6 if ready else 2.5)
            if process.returncode is not None or task.done():
                raise RuntimeError('公网服务已断开。')
        finally:
            if process.returncode is None:
                process.terminate()
                await process.wait()
            if server:
                server.should_exit = True
                await task
            safe_write(STATUS, dict(info, state='stopped'))


def control(action):
    if not HOME.is_dir():
        sys.exit('请先配置本机评审环境。')
    if action == 'run':
        lock = acquire()
        if not lock:
            return
        try:
            asyncio.run(serve())
        except Exception as exc:
            safe_write(STATUS, {'state': 'failed', 'error': str(exc) if isinstance(exc, RuntimeError)
                                else type(exc).__name__})
            sys.exit(1)
        finally:
            lock.close()
        return
    if action == 'account':
        if running():
            sys.exit('请先关闭评审入口，再更换账号密码。')
        configure()
        return
    if action == 'stop':
        if not running():
            print('评审入口已关闭。')
            return
        STOP.write_text(status().get('id', ''), 'ascii')
        for _ in range(80):
            if not running():
                print('评审入口已关闭。')
                return
            time.sleep(.5)
        sys.exit('服务仍在关闭，请再次查看状态。')
    if action not in ('start', 'status'):
        sys.exit('可选操作：start / stop / status / account')
    if action == 'start' and not running():
        if not ACCOUNT.exists() or not (FRONT / 'dist/index.html').exists():
            sys.exit('评审账号或前端构建缺失，未开放公网。')
        print('正在准备评审网址，请稍候。', flush=True)
        last_id = status().get('id')
        worker = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), 'run'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        for _ in range(220):
            time.sleep(1)
            state = status()
            if worker.poll() is not None or (running() and state.get('state') == 'ready' and state.get('id') != last_id):
                break
    state = status()
    if not running():
        if state.get('state') == 'failed':
            sys.exit('评审入口启动失败：' + state.get('error', '请重试。'))
        print('评审入口未运行。')
    elif state.get('state') == 'ready':
        print('栖语评审网址  ' + state['url'])
        if state.get('qr'):
            print('手机二维码  ' + str(QR))
        print('请保持电脑开机联网，停止后重新启动会更换网址。')
    else:
        print('正在建立连接，请稍后查看。')


if __name__ == '__main__':
    control(sys.argv[1] if len(sys.argv) == 2 else 'status')

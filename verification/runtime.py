"""Start disposable copies of the portfolio apps for black-box acceptance."""

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(base, path, payload=None, headers=None, expected=(200, 201, 202)):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base + path, data, {"Content-Type": "application/json", **(headers or {})})
    try:
        with HTTP.open(req, timeout=20) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    if status not in expected:
        raise AssertionError(f"{req.get_method()} {path}: HTTP {status}, {body.decode('utf-8')[:300]}")
    return json.loads(body) if body else None


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def running(command, cwd, port, ready, env=None):
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(command, cwd=cwd, env={**os.environ, **(env or {})},
                               stdin=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Startup exited with {process.returncode}")
            try:
                request(base, ready)
                break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.2)
        else:
            raise TimeoutError(f"Service did not become ready on {base}")
        yield base
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def java_binary():
    home = os.environ.get("JAVA_HOME")
    if home:
        binary = Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java")
        if binary.is_file():
            return str(binary)
    binary = shutil.which("java")
    if not binary:
        raise RuntimeError("请安装项目 README 指定的 JDK 并设置 JAVA_HOME。")
    return binary

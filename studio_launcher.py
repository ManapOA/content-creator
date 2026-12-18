"""Start and stop this checkout's local studio without a PID file or a shutdown URL."""

import argparse
import re
import secrets
import subprocess
import sys
import time
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path

HOST = "127.0.0.1"
DATA = Path("data")
HEADER = "X-Studio-Instance"


def marker(port: int, instance: str) -> Path:
    return DATA / f".studio-{port}-{instance}.running"


def running(port: int) -> Path | None:
    """Match the health response with a local marker, including password-protected studios."""
    connection = HTTPConnection(HOST, port, timeout=3)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        instance = response.getheader(HEADER, "")
        if response.status in (200, 401) and re.fullmatch("[0-9a-f]{32}", instance):
            path = marker(port, instance)
            if path.is_file():
                return path
    except ConnectionRefusedError:
        return None
    except (OSError, HTTPException):
        pass
    finally:
        connection.close()
    raise RuntimeError(f"Порт {port} занят или не отвечает. Проверьте, как запущена студия.")


def serve(port: int) -> None:
    import uvicorn

    from content_creator import api

    # A fresh name prevents a leftover stop request from affecting a future launch.
    instance = secrets.token_hex(16)
    path = marker(port, instance)
    request = path.with_suffix(".stop")
    busy = path.with_suffix(".busy")

    async def check_stop() -> None:
        if not request.exists():
            return
        # An in-flight HTTP request can still enqueue work or hold the job lock.
        if not server.server_state.tasks:
            with api.jobs_lock:
                if not api.active_jobs:
                    server.should_exit = True
                    return
        try:
            request.replace(busy)
        except FileNotFoundError:
            pass  # The launcher already timed out and withdrew its request.

    server = uvicorn.Server(uvicorn.Config(
        api.app, host=HOST, port=port, proxy_headers=False, access_log=False,
        headers=[(HEADER, instance)], callback_notify=check_stop, timeout_notify=1,
    ))
    path.touch()
    try:
        server.run()
        api.executor.shutdown(wait=True)
    finally:
        request.unlink(missing_ok=True)
        busy.unlink(missing_ok=True)
        path.unlink(missing_ok=True)


def start(port: int, open_browser: bool) -> None:
    url = f"http://{HOST}:{port}/studio/seasons"
    print("Проверяю запуск студии...")
    if running(port) is None:
        DATA.mkdir(exist_ok=True)
        log = DATA / f"studio-{port}.log"
        with log.open("ab") as output:
            process = subprocess.Popen(
                [sys.executable, __file__, "serve", "--port", str(port)],
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            time.sleep(0.2)
            if process.poll() is not None:
                raise RuntimeError(f"Студия не запустилась. Проверьте {log} и установку из README.md.")
            if running(port) is not None:
                break
        else:
            raise RuntimeError(f"Студия ещё не отвечает. Проверьте {log}.")
    print(f"Студия работает. {url}")
    if open_browser and not webbrowser.open(url):
        raise RuntimeError("Откройте ссылку в браузере вручную.")


def stop(port: int) -> None:
    path = running(port)
    if path is None:
        print("Студия уже остановлена.")
        return
    busy = path.with_suffix(".busy")
    busy.unlink(missing_ok=True)
    request = path.with_suffix(".stop")
    request.touch()
    deadline = time.monotonic() + 15
    while path.exists():
        if busy.exists():
            raise RuntimeError("Студия занята. Дождитесь завершения задач и повторите stop.cmd.")
        if time.monotonic() >= deadline:
            request.unlink(missing_ok=True)
            raise RuntimeError("Не удалось подтвердить остановку. Проверьте журнал студии.")
        time.sleep(0.1)
    print("Студия остановлена.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "serve"])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Порт должен быть от 1 до 65535.")
    if args.action == "serve":
        serve(args.port)
    elif args.action == "start":
        start(args.port, not args.no_browser)
    else:
        stop(args.port)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        sys.exit(str(error))

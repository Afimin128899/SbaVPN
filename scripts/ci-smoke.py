"""Bounded smoke/load checks for an isolated Docker Compose project only."""

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import ProxyHandler, build_opener


def get(service, path, *, app_port=False):
    opener = build_opener(ProxyHandler({}))
    port = ":8000" if app_port else ""
    start = time.monotonic()
    with opener.open(f"http://{service}{port}{path}", timeout=5) as response:
        body = response.read(256 * 1024)
        assert response.status == 200
    return body, (time.monotonic() - start) * 1000


def main():
    for service, path in (("website", "/"), ("miniapp", "/mini/"), ("admin", "/admin/")):
        content, _ = get(service, path)
        assert b"<html" in content.lower(), service
    for _ in range(3):
        data, _ = get("backend", "/api/health", app_port=True)
        assert json.loads(data)["ok"] is True

    def request(index):
        if index % 2:
            data, elapsed = get("backend", "/api/health", app_port=True)
            assert json.loads(data)["ok"] is True
        else:
            data, elapsed = get("website", "/")
            assert b"<html" in data.lower()
        return elapsed

    with ThreadPoolExecutor(max_workers=8) as pool:
        timings = list(pool.map(request, range(80)))
    p95 = statistics.quantiles(timings, n=20, method="inclusive")[18]
    print(f"80 isolated HTTP requests, 8 workers, 0 failures, p95={p95:.0f} ms")
    assert p95 < 2000, "Smoke p95 exceeded 2 seconds"


if __name__ == "__main__":
    main()

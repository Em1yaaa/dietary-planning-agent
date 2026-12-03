from __future__ import annotations

import argparse
import http.client
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


class SpaRequestHandler(SimpleHTTPRequestHandler):
    """Serve the Vite production build and fall back to index.html for app routes."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".webp": "image/webp"}
    backend_host = "127.0.0.1"
    backend_port = 8000

    def is_api(self) -> bool:
        path = urlsplit(self.path).path
        return path.startswith(("/v1/", "/api/v1/")) or path in {"/health", "/readyz", "/docs", "/openapi.json"}

    def proxy_api(self) -> None:
        """Relay SSE bytes immediately; never return the SPA HTML for an API path."""
        upstream = http.client.HTTPConnection(self.backend_host, self.backend_port, timeout=120)
        responded = False
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 20 * 1024 * 1024:
                self.send_error(413, "Request body too large")
                return
            hop_headers = {"host", "connection", "transfer-encoding", "keep-alive", "upgrade"}
            headers = {key: value for key, value in self.headers.items() if key.lower() not in hop_headers}
            body = self.rfile.read(length) if length else None
            upstream.request(self.command, self.path, body=body, headers=headers)
            response = upstream.getresponse()
            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() not in hop_headers | {"server", "date"}:
                    self.send_header(key, value)
            self.send_header("X-Fotile-API-Proxy", "competition-2026-10-08")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            # Bypass the static file cache-header policy.
            super().end_headers()
            responded = True
            while data := response.read1(16384):
                self.wfile.write(data)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, http.client.HTTPException, ValueError):
            if not responded:
                self.send_error(502, "Backend unavailable; restart the backend service")
        finally:
            upstream.close()
            self.close_connection = True

    def do_GET(self) -> None:
        if self.is_api():
            self.proxy_api()
        else:
            super().do_GET()

    def do_HEAD(self) -> None:
        if self.is_api():
            self.proxy_api()
        else:
            super().do_HEAD()

    def do_POST(self) -> None:
        if self.is_api():
            self.proxy_api()
        else:
            self.send_error(404, "Not an API endpoint")

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_POST

    def send_head(self):  # type: ignore[no-untyped-def]
        request_path = urlsplit(self.path).path
        translated = Path(self.translate_path(request_path))
        if request_path not in {"/", ""} and not translated.exists() and "." not in Path(request_path).name:
            self.path = "/index.html"
        return super().send_head()

    def end_headers(self) -> None:
        request_path = urlsplit(self.path).path
        if self.is_api():
            self.send_header("Cache-Control", "no-store")
        elif request_path.endswith(".html") or request_path in {"/", ""}:
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the Fotile frontend production build.")
    parser.add_argument("--directory", required=True)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--backend-port", type=int, default=8000)
    args = parser.parse_args()
    SpaRequestHandler.backend_port = args.backend_port

    directory = Path(args.directory).resolve()
    if not (directory / "index.html").is_file() or not (directory / "home.html").is_file():
        raise SystemExit(f"Frontend build is incomplete: {directory}")

    handler = lambda *handler_args, **handler_kwargs: SpaRequestHandler(
        *handler_args, directory=str(directory), **handler_kwargs
    )
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"Frontend serving {directory} at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

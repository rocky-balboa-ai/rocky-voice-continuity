import http.server, ssl, sys, os, json, urllib.request, urllib.error, logging, traceback
from http.server import ThreadingHTTPServer

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

os.chdir(os.path.dirname(os.path.abspath(__file__)))

OPENCLAW_URL = 'http://127.0.0.1:18789/v1/chat/completions'
OPENCLAW_TOKEN = os.environ.get('OPENCLAW_TOKEN', '590938dd476d7937133e9f00cb7765a0')
MAX_BODY = 1_000_000  # 1MB
ALLOWED_ORIGINS = {
    'https://rockys-virtual-machine.tail6a22a4.ts.net:8888',
    'https://localhost:8888',
    'https://127.0.0.1:8888',
}

class Handler(http.server.SimpleHTTPRequestHandler):
    def send_cors(self):
        origin = self.headers.get('Origin', '')
        if origin in ALLOWED_ORIGINS:
            self.send_header('Access-Control-Allow-Origin', origin)
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')

    def send_json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', len(body))
        self.send_cors()
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_cors()
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_cors()
        self.end_headers()

    def do_GET(self):
        if self.path == '/health':
            self.send_json(200, {"status": "ok"})
            return
        super().do_GET()

    def do_POST(self):
        if self.path == '/api/rocky':
            # Validate content length
            content_len = int(self.headers.get('Content-Length', 0))
            if content_len == 0 or content_len > MAX_BODY:
                self.send_json(400, {"error": f"Invalid body size (max {MAX_BODY})"})
                return

            try:
                body = self.rfile.read(content_len)
                user_data = json.loads(body)
            except (json.JSONDecodeError, Exception) as e:
                self.send_json(400, {"error": f"Invalid JSON: {e}"})
                return

            query = user_data.get('query', '').strip()
            if not query:
                self.send_json(400, {"error": "Missing 'query' field"})
                return

            if len(query) > 10000:
                self.send_json(400, {"error": "Query too long (max 10000 chars)"})
                return

            payload = json.dumps({
                "model": "openclaw:main",
                "messages": [
                    {"role": "system", "content": "You are responding to a voice query from Fred via the Rocky voice widget. Keep your response concise and conversational — it will be spoken aloud. No markdown, no bullet points. Just natural speech. Max 2-3 sentences unless more detail is needed."},
                    {"role": "user", "content": query}
                ],
                "user": "rocky-voice-widget"
            }).encode()

            req = urllib.request.Request(
                OPENCLAW_URL,
                data=payload,
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {OPENCLAW_TOKEN}',
                    'x-openclaw-agent-id': 'main',
                }
            )

            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read())
                answer = data['choices'][0]['message']['content']
                log.info(f"OK: {query[:50]}... → {answer[:50]}...")
                self.send_json(200, {"answer": answer})

            except urllib.error.HTTPError as e:
                log.error(f"OpenClaw HTTP {e.code}: {e.reason}")
                self.send_json(502, {"error": f"Backend error: {e.code}"})
            except urllib.error.URLError as e:
                log.error(f"OpenClaw unreachable: {e.reason}")
                self.send_json(503, {"error": f"Cannot reach backend: {e.reason}"})
            except (KeyError, IndexError, TypeError) as e:
                log.error(f"Bad response structure: {e}")
                self.send_json(502, {"error": "Invalid backend response"})
            except Exception as e:
                log.error(f"Unexpected: {e}")
                traceback.print_exc()
                self.send_json(500, {"error": "Internal error"})
            return

        self.send_json(404, {"error": "Not found"})

    def log_message(self, format, *args):
        log.info(f"[{self.command}] {args[0] if args else ''}")

# Use ThreadingHTTPServer so OpenClaw calls don't block static file serving
server = ThreadingHTTPServer(('0.0.0.0', 8888), Handler)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.minimum_version = ssl.TLSVersion.TLSv1_2
ctx.load_cert_chain('ts-cert.pem', 'ts-key.pem')
server.socket = ctx.wrap_socket(server.socket, server_side=True)
log.info("✅ Rocky Voice server on https://rockys-virtual-machine.tail6a22a4.ts.net:8888/rocky-voice-widget.html")
server.serve_forever()

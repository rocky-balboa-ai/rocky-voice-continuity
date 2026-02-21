import http.server, ssl, sys, os, json, urllib.request, urllib.error, logging, traceback
from http.server import ThreadingHTTPServer

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

os.chdir(os.path.dirname(os.path.abspath(__file__)))

OPENCLAW_URL = 'http://127.0.0.1:18789/v1/chat/completions'
OPENCLAW_TOKEN = os.environ.get('OPENCLAW_TOKEN', '590938dd476d7937133e9f00cb7765a0')
MAX_BODY = 1_000_000  # 1MB
VOICE_SUMMARY_PATH = os.environ.get('VOICE_SUMMARY_PATH', '/Users/rockybalboa/clawd/memory/voice-session-summary.md')
MAX_SUMMARY_CHARS = 2000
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
        if self.path == '/api/voice-context':
            return self._handle_voice_context_get()
        super().do_GET()

    def _handle_voice_context_get(self):
        """Return the voice session summary for context injection."""
        try:
            if os.path.exists(VOICE_SUMMARY_PATH):
                with open(VOICE_SUMMARY_PATH, 'r') as f:
                    content = f.read()
                # Strip YAML frontmatter
                if content.startswith('---'):
                    parts = content.split('---', 2)
                    if len(parts) >= 3:
                        content = parts[2].strip()
                # Extract updated timestamp from frontmatter
                updated = None
                if os.path.exists(VOICE_SUMMARY_PATH):
                    import re
                    with open(VOICE_SUMMARY_PATH, 'r') as f:
                        raw = f.read()
                    m = re.search(r'updated:\s*(.+)', raw)
                    if m and m.group(1).strip() != 'null':
                        updated = m.group(1).strip()
                self.send_json(200, {"summary": content[:MAX_SUMMARY_CHARS], "updated": updated})
            else:
                self.send_json(200, {"summary": "", "updated": None})
        except Exception as e:
            log.error(f"voice-context GET error: {e}")
            self.send_json(200, {"summary": "", "updated": None})

    def do_POST(self):
        if self.path == '/api/voice-context/update':
            return self._handle_voice_context_update()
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

    def _handle_voice_context_update(self):
        """Receive session transcript and ask OpenClaw to update the summary."""
        content_len = int(self.headers.get('Content-Length', 0))
        if content_len == 0 or content_len > MAX_BODY:
            self.send_json(400, {"error": "Invalid body size"})
            return

        try:
            body = self.rfile.read(content_len)
            data = json.loads(body)
        except (json.JSONDecodeError, Exception) as e:
            self.send_json(400, {"error": f"Invalid JSON: {e}"})
            return

        transcript = data.get('transcript', '').strip()
        if not transcript:
            self.send_json(400, {"error": "Missing 'transcript' field"})
            return

        # Read existing summary
        existing_summary = ''
        try:
            if os.path.exists(VOICE_SUMMARY_PATH):
                with open(VOICE_SUMMARY_PATH, 'r') as f:
                    existing_summary = f.read()
        except Exception:
            pass

        # Ask OpenClaw to generate an updated summary
        update_prompt = (
            f"You are maintaining a rolling voice session summary for Rocky Voice Widget.\n\n"
            f"EXISTING SUMMARY:\n{existing_summary}\n\n"
            f"NEW SESSION TRANSCRIPT:\n{transcript}\n\n"
            f"Write an updated summary that:\n"
            f"1. Keeps the most relevant context from the last 3-5 sessions\n"
            f"2. Highlights key topics discussed, decisions made, and open threads\n"
            f"3. Is max 500 words — concise and useful for context injection\n"
            f"4. Uses YAML frontmatter with type: voice-session-summary and updated: <current ISO timestamp>\n"
            f"5. Drops old/stale context that's no longer relevant\n\n"
            f"Output ONLY the updated markdown file content, nothing else."
        )

        payload = json.dumps({
            "model": "openclaw:main",
            "messages": [
                {"role": "system", "content": "You update voice session summaries. Output only the file content."},
                {"role": "user", "content": update_prompt}
            ],
            "user": "rocky-voice-summary-updater"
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
                result = json.loads(resp.read())
            new_summary = result['choices'][0]['message']['content']

            # Write updated summary
            with open(VOICE_SUMMARY_PATH, 'w') as f:
                f.write(new_summary)

            log.info(f"Voice summary updated ({len(new_summary)} chars)")
            self.send_json(200, {"status": "updated", "length": len(new_summary)})

        except Exception as e:
            log.error(f"voice-context update error: {e}")
            self.send_json(502, {"error": f"Failed to update summary: {e}"})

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

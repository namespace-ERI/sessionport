"""Opt-in integration test using installed clients and a loopback-only model stub."""
import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
CLIENTS = ("claude", "codex", "antigravity")


def marker(label):
    return label + "-" + uuid.uuid4().hex


def texts(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content if isinstance(part, dict)
                         and isinstance(part.get("text"), str))
    return ""


def history(body):
    messages = body.get("input", body.get("messages", body.get("contents", [])))
    return [("assistant" if item.get("role") == "model" else item.get("role"),
             texts(item.get("content", item.get("parts", []))))
            for item in messages if isinstance(item, dict) and item.get("role")]


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        body = json.loads(raw)
        if self.path.split("?")[0].endswith("/messages/count_tokens"):
            self.reply({"input_tokens": 12})
            return
        messages = history(body.get("request", body))
        self.server.requests.append(messages)
        token = self.server.answer
        if "streamGenerateContent" in self.path or "generateContent" in self.path:
            result = {"candidates": [{"content": {"role": "model", "parts": [{"text": token}]},
                                      "finishReason": "STOP", "index": 0}],
                      "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 2,
                                        "totalTokenCount": 22}}
            if "streamGenerateContent" in self.path:
                self.reply_sse([(None, result)])
            else:
                self.reply(result)
        elif self.path.split("?")[0].endswith("/messages"):
            self.claude(body, token)
        elif self.path.split("?")[0].endswith("/responses"):
            self.codex(token)
        else:
            self.send_error(404)

    def reply(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def reply_sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for name, data in events:
            if name:
                self.wfile.write(("event: " + name + "\n").encode())
            self.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())

    def claude(self, body, token):
        msg = {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
               "content": [], "model": body.get("model"), "stop_reason": None,
               "stop_sequence": None, "usage": {"input_tokens": 20, "output_tokens": 2}}
        block = {"type": "text", "text": token}
        if not body.get("stream"):
            self.reply(dict(msg, content=[block], stop_reason="end_turn"))
            return
        events = [("message_start", {"message": msg}),
                  ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                  ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": token}}),
                  ("content_block_stop", {"index": 0}),
                  ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                     "usage": {"output_tokens": 2}}), ("message_stop", {})]
        self.reply_sse([(name, dict(data, type=name)) for name, data in events])

    def codex(self, token):
        resp = {"id": "resp_" + uuid.uuid4().hex, "object": "response",
                "status": "in_progress", "created_at": 1780000000, "output": []}
        item = {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
                "status": "in_progress", "content": []}
        block = {"type": "output_text", "text": token, "annotations": []}
        done = dict(item, status="completed", content=[block])
        events = [("response.created", {"response": resp}),
                  ("response.output_item.added", {"output_index": 0, "item": item}),
                  ("response.content_part.added", {"item_id": item["id"], "output_index": 0,
                                                   "content_index": 0, "part": dict(block, text="")}),
                  ("response.output_text.delta", {"item_id": item["id"], "output_index": 0,
                                                  "content_index": 0, "delta": token}),
                  ("response.output_item.done", {"output_index": 0, "item": done}),
                  ("response.completed", {"response": dict(resp, status="completed", output=[done])})]
        self.reply_sse([(name, dict(data, type=name, sequence_number=i)) for i, (name, data) in enumerate(events)])


def environment(home, url):
    # Do not inherit provider credentials, proxy URLs, hooks or personal config.
    cwd = home / "project"
    cwd.mkdir(parents=True)
    codex = home / ".codex"
    claude = home / ".claude"
    agy = home / ".gemini" / "antigravity-cli"
    for folder in (codex, claude, agy, home / "tmp"):
        folder.mkdir(parents=True)
    (agy / "settings.json").write_text('{"modelProvider":"gemini"}')
    (codex / "config.toml").write_text(
        'model_provider = "localprobe"\nmodel = "gpt-5"\n'
        'cli_auth_credentials_store = "file"\n[model_providers.localprobe]\n'
        'name = "Local Probe"\nwire_api = "responses"\n'
        f'base_url = "{url}/v1"\nrequest_max_retries = 0\nstream_max_retries = 0\n')
    return {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home / "tmp"),
            "LANG": "en_US.UTF-8", "TERM": "dumb", "NO_COLOR": "1",
            "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_DATA_HOME": str(home / ".local/share"), "XDG_STATE_HOME": str(home / ".local/state"),
            "CODEX_HOME": str(codex), "CLAUDE_CONFIG_DIR": str(claude),
            "SESSIONPORT_CODEX_HOME": str(codex), "SESSIONPORT_CLAUDE_HOME": str(claude),
            "SESSIONPORT_ANTIGRAVITY_HOME": str(agy),
            "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "local-test-only",
            "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "GOOGLE_GEMINI_BASE_URL": url, "GEMINI_API_KEY": "local-test-only",
            "PYTHONPATH": str(REPO), "NO_PROXY": "127.0.0.1,localhost", "CI": "true",
            "HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1"}


def run(args, env, cwd):
    cp = subprocess.run(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                        capture_output=True, text=True, timeout=60)
    if cp.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {cp.returncode}\n"
                           + cp.stdout[-2000:] + cp.stderr[-2000:])
    return cp.stdout


def native(binary, provider, sid, prompt, env, cwd):
    if provider == "claude":
        args = [binary, "--bare", "-p", "--tools", "", "--strict-mcp-config",
                "--setting-sources", "", "--output-format", "json", "--model", "sonnet"]
        if sid:
            args.extend(["--resume", sid])
        return run(args + [prompt], env, cwd)
    if provider == "codex":
        args = [binary, "exec", "--skip-git-repo-check", "--json", "--sandbox", "read-only"]
        if sid:
            args.extend(["resume", sid])
        return run(args + [prompt], env, cwd)
    args = [binary]
    if sid:
        args.extend(["--conversation", sid])
    return run(args + ["--print", prompt], env, cwd)


def verify_turn(server, provider, binary, sid, prompt, answer, expected, env, cwd):
    server.requests.clear()
    server.answer = answer
    output = native(binary, provider, sid, prompt, env, cwd)
    with (cwd.parent / "model-history.jsonl").open("a", encoding="utf-8") as trace:
        for messages in server.requests:
            trace.write(json.dumps(messages, ensure_ascii=False) + "\n")
    for messages in server.requests:
        cursor = 0
        for role, text in messages:
            if cursor < len(expected) and expected[cursor][0] == role and expected[cursor][1] in text:
                cursor += 1
        printed_reply = answer in output or json.dumps(answer, ensure_ascii=False)[1:-1] in output
        if cursor == len(expected) and printed_reply:
            return output
    raise AssertionError(f"{provider}: expected history {expected!r} or answer missing. "
                         f"Received request roles {[[r for r, _ in m] for m in server.requests]}. "
                         f"CLI output {output[-1000:]}")


def seed_file(provider, env):
    folder = Path(env[f"SESSIONPORT_{provider.upper()}_HOME"])
    pattern = {"claude": "projects/*/*.jsonl", "codex": "sessions/**/rollout-*.jsonl",
               "antigravity": "conversations/*.db"}[provider]
    files = list(folder.glob(pattern))
    if len(files) != 1:
        raise AssertionError(f"Expected one {provider} source in {folder}, got {files}")
    return files[0]


def matrix(root, providers, bins, server, seeds_only, existing_profiles):
    url = f"http://127.0.0.1:{server.server_port}"
    seeds = {}
    for provider in providers:
        home = root / ("source-" + provider)
        env = environment(home, url)
        prompt, answer = marker("source-user"), marker("source-assistant")
        verify_turn(server, provider, bins[provider], None, prompt, answer,
                    [("user", prompt)], env, home / "project")
        fixture = seed_file(provider, env)
        # Each client's native filename ends with the conversation UUID.
        sid = str(uuid.UUID(fixture.stem[-36:]))
        second_prompt = marker("second-user") + "\n请保留换行。"
        second_reply = marker("second-assistant") + "\n`value = 42`"
        messages = [("user", prompt), ("assistant", answer), ("user", second_prompt)]
        verify_turn(server, provider, bins[provider], sid, second_prompt, second_reply,
                    messages, env, home / "project")
        seeds[provider] = (fixture, messages + [("assistant", second_reply)])
        print(f"PASS native {provider} source", flush=True)
    if seeds_only:
        return
    for source in providers:
        for target in providers:
            if target == source:
                continue
            home = root / (source + "-to-" + target)
            env = environment(home, url)
            cwd = home / "project"
            if existing_profiles:
                prior = marker("unrelated-destination-user")
                verify_turn(server, target, bins[target], None, prior, marker("unrelated-reply"),
                            [("user", prior)], env, cwd)
            fixture, seed_messages = seeds[source]
            output = run([sys.executable, "-m", "sessionport", "migrate", str(fixture),
                          "--from", source, "--to", target, "--cwd", str(cwd), "--json"], env, cwd)
            imported = json.loads(output)
            sid = imported["id"]
            follow, reply = marker("continue-user"), marker("continued-assistant")
            expected = seed_messages + [("user", follow)]
            verify_turn(server, target, bins[target], sid, follow, reply, expected, env, cwd)
            reopen, final = marker("reopen-user"), marker("reopened-assistant")
            verify_turn(server, target, bins[target], sid, reopen, final,
                        expected + [("assistant", reply), ("user", reopen)], env, cwd)
            print(f"PASS {source} -> {target}: imported history, continued, reopened", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clients", nargs="+", choices=CLIENTS, default=list(CLIENTS))
    p.add_argument("--seeds-only", action="store_true")
    p.add_argument("--existing-profiles", action="store_true",
                   help="Create a separate existing native thread in each destination first")
    for name in CLIENTS:
        p.add_argument("--" + name + "-bin", default="agy" if name == "antigravity" else name)
    p.add_argument("--keep", type=Path, help="Retain synthetic artifacts in a new, empty directory")
    args = p.parse_args()
    bins = {name: shutil.which(getattr(args, name + "_bin")) for name in args.clients}
    for name, binary in bins.items():
        if not binary:
            p.error(f"Missing {name} executable (supply --{name}-bin)")
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        root = Path(tmp).resolve()
        if args.keep:
            root = args.keep.resolve()
            root.mkdir(parents=True, exist_ok=False)
            print(f"Keeping synthetic sessions under {root}", flush=True)
        server.requests = []
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            matrix(root, args.clients, bins, server, args.seeds_only, args.existing_profiles)
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()

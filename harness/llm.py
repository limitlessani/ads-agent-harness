"""Model calls through the local Claude Code login. No tools, no settings, no MCP: the model sees only the prompt.

Routing: Haiku sorts, Sonnet writes, Opus decides. Every call is priced, logged, capped and cached,
so a stopped run resumes without paying twice.
"""

import hashlib, json, os, pathlib, subprocess, tempfile, threading, time

ROUTES = {
    "tag": ("claude-haiku-5-5", "low"),
    "write": ("claude-sonnet-5-6", "low"),
    "consolidate": ("claude-sonnet-5-6", "medium"),
    "decide": ("claude-opus-5-6", "medium"),
}
ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "runs" / "cache"


class BudgetStop(Exception):
    pass


class LLM:
    def __init__(self, ledger, cap_usd):
        self.ledger, self.cap, self.spent, self.lock = pathlib.Path(ledger), cap_usd, 0.0, threading.Lock()
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("")
        CACHE.mkdir(parents=True, exist_ok=True)
        self.cwd = tempfile.mkdtemp(prefix="harness-llm-")

    def call(self, job, system, prompt, schema, label=""):
        model, effort = ROUTES[job]
        blob = json.dumps([model, effort, system, prompt, schema], sort_keys=True)
        f = CACHE / (hashlib.sha256(blob.encode()).hexdigest()[:32] + ".json")
        cached = f.exists()
        if cached:
            rec = json.loads(f.read_text())
        else:
            if self.spent >= self.cap:
                raise BudgetStop(f"run cap of ${self.cap} reached")
            rec = self._run(model, effort, system, prompt, schema)
            f.write_text(json.dumps(rec))
        with self.lock:
            self.spent += 0 if cached else rec["cost"]
            with self.ledger.open("a") as h:
                h.write(
                    json.dumps(
                        dict(
                            job=job,
                            label=label,
                            model=model,
                            cached=cached,
                            **{k: rec[k] for k in ("cost", "secs", "tin", "tout")},
                        )
                    )
                    + "\n"
                )
        return rec["out"]

    def _run(self, model, effort, system, prompt, schema):
        cmd = [
            "claude",
            "-p",
            "--model",
            model,
            "--effort",
            effort,
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--system-prompt",
            system,
            "--json-schema",
            json.dumps(schema),
            "--output-format",
            "json",
            "--max-budget-usd",
            "1",
        ]
        err = ""
        for n in range(3):
            t = time.time()
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=self.cwd, timeout=400)
            except subprocess.TimeoutExpired:
                err = "timeout"
                continue
            try:
                d = json.loads(p.stdout)
                d = d[-1] if isinstance(d, list) else d
                if not d.get("is_error") and d.get("structured_output") is not None:
                    u = d["usage"]
                    return dict(
                        out=d["structured_output"],
                        cost=d["total_cost_usd"],
                        secs=round(time.time() - t, 1),
                        tout=u["output_tokens"],
                        tin=u["input_tokens"]
                        + u.get("cache_creation_input_tokens", 0)
                        + u.get("cache_read_input_tokens", 0),
                    )
                err = str(d.get("result") or d.get("subtype"))[:300]
            except (ValueError, KeyError) as e:
                err = f"{e}: {p.stdout[:200]} {p.stderr[:200]}"
            time.sleep(5 * (n + 1))
        raise RuntimeError(f"{model} failed three times: {err}")


def obj(**props):
    return dict(type="object", properties=props, required=list(props), additionalProperties=False)


def arr(x):
    return dict(type="array", items=x)


S, N = dict(type="string"), dict(type="number")


def enum(xs):
    return dict(type="string", enum=list(xs))

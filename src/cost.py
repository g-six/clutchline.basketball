"""Estimate model costs from successful responses, including generated reasoning."""

from collections import Counter


def cost(cfg, usage):
    if usage.get("provider") == "qwen":
        return 0.0  # No Gemini usage. AWS compute is billed separately.
    prompt = usage.get("prompt_token_count")
    output = usage.get("candidates_token_count")
    if prompt is None or output is None or not cfg.input_usd_per_million:
        return None
    generated = output + (usage.get("thoughts_token_count") or 0)
    return (
        prompt * cfg.input_usd_per_million + generated * cfg.output_usd_per_million
    ) / 1_000_000


class Meter:
    def __init__(self, cfg, state):
        self.cfg = cfg
        self.state = state
        state["attempt_token_usage"] = Counter()
        state["analysis_settings"] = {
            "fps": cfg.video_fps,
            "resolution": cfg.gemini_media_resolution,
            "thinking": cfg.gemini_thinking_level,
            "chunk_seconds": cfg.chunk_seconds,
            "overlap_seconds": cfg.overlap_seconds,
        }
        if cfg.input_usd_per_million:
            state["rates_usd_per_million"] = {
                "input": cfg.input_usd_per_million,
                "output": cfg.output_usd_per_million,
            }
            state["estimated_job_usd"] = state["estimated_attempt_usd"] = 0.0

    def record(self, usage, resumed=False):
        tokens = {
            k: v
            for k, v in usage.items()
            if k.endswith("token_count") and isinstance(v, int)
        }
        amount = cost(self.cfg, usage)
        for scope, key in [("job", "token_usage"), ("attempt", "attempt_token_usage")]:
            if scope == "attempt" and resumed:
                continue
            self.state[key].update(tokens)
            field = f"estimated_{scope}_usd"
            if field in self.state:
                previous = self.state[field]
                self.state[field] = (
                    None
                    if previous is None or amount is None
                    else round(previous + amount, 9)
                )
        return amount

    def allowed(self):
        if not self.cfg.job_budget_usd:
            return True
        spent = self.state.get("estimated_job_usd")
        return spent is not None and spent < self.cfg.job_budget_usd

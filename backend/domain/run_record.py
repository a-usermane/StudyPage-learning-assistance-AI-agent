"""Small, content-free telemetry for a single learning request."""
from dataclasses import dataclass, field
from time import monotonic


@dataclass
class RunRecord:
    started: float = field(default_factory=monotonic)
    calls: int = 0
    peak: int = 0
    compressed: bool = False
    trimmed: bool = False
    omitted: int = 0
    steps: list = field(default_factory=list)
    usage: list = field(default_factory=list)
    unavailable: list = field(default_factory=list)
    emit: object = None

    def event(self, kind, **data):
        if self.emit:
            self.emit(kind, data)

    def summary(self, config, tools):
        counts = {}
        if self.usage and len(self.usage) == self.calls:
            counts = {key: sum(row[key] for row in self.usage) for key in ("input_tokens", "output_tokens")}
        return dict(model=config.get("model", ""), duration_ms=round(1000 * (monotonic() - self.started)),
                    model_calls=self.calls, steps=self.steps, compressed=self.compressed,
                    trimmed=self.trimmed, omitted_skills=self.omitted, unavailable=self.unavailable,
                    estimated_input=self.peak, input_limit=config.get("context_budget", 0) - config.get("output_tokens", 0),
                    evidence_count=len(tools.evidence), **counts)

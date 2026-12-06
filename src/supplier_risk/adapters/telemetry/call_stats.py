"""Model-call counters. Created per run (and per key run), never process-wide."""

from dataclasses import dataclass, field
from typing import Literal

Counter = Literal["calls", "retries", "fallbacks"]


@dataclass
class CallStats:
    """Counts for one scope. A child (e.g. one key run) also counts into its parent (the run)."""

    calls: int = 0  # requests sent, retries included
    retries: int = 0
    fallbacks: int = 0
    parent: "CallStats | None" = field(default=None, repr=False, compare=False)

    def count(self, counter: Counter) -> None:
        setattr(self, counter, getattr(self, counter) + 1)
        if self.parent is not None:
            self.parent.count(counter)

    def child(self) -> "CallStats":
        return CallStats(parent=self)

    def totals(self) -> dict[str, int]:
        """Keys in the order runs have always stored them in Run.stats."""
        return {"retries": self.retries, "fallbacks": self.fallbacks, "model_calls": self.calls}

import threading
import time
from typing import Any

import psutil


class HardwareScheduler:
    def __init__(
        self,
        max_concurrency: int = 1,
        memory_threshold_percent: float = 90.0,
        idle_timeout_mins: int = 5,
    ):
        self.max_concurrency = max_concurrency
        self.memory_threshold_percent = memory_threshold_percent
        self.idle_timeout_mins = idle_timeout_mins
        self.active_jobs = 0
        self.model_last_used: dict[str, float] = {}
        self._lock = threading.Lock()

    def get_hardware_metrics(self) -> dict[str, Any]:
        mem = psutil.virtual_memory()
        cpu_percent = psutil.cpu_percent(interval=0.1)
        return {
            "memory_total_mb": int(mem.total / (1024 * 1024)),
            "memory_used_mb": int(mem.used / (1024 * 1024)),
            "memory_available_mb": int(mem.available / (1024 * 1024)),
            "memory_percent": mem.percent,
            "cpu_percent": cpu_percent,
            "active_jobs": self.active_jobs,
        }

    def can_admit_model_load(self, estimated_mb: int) -> tuple[bool, str | None]:
        mem = psutil.virtual_memory()
        avail_mb = int(mem.available / (1024 * 1024))
        # Ensure at least 500MB headroom or memory_percent limit
        if avail_mb < 500 and mem.percent > self.memory_threshold_percent:
            return False, f"Memory threshold exceeded: System has only {avail_mb}MB free."
        return True, None

    def acquire_inference_slot(self) -> bool:
        with self._lock:
            if self.active_jobs >= self.max_concurrency:
                return False
            self.active_jobs += 1
            return True

    def release_inference_slot(self):
        with self._lock:
            if self.active_jobs > 0:
                self.active_jobs -= 1

    def record_model_usage(self, model_id: str):
        self.model_last_used[model_id] = time.time()

    def get_idle_models_for_eviction(self) -> list:
        now = time.time()
        idle_threshold_sec = self.idle_timeout_mins * 60
        evict = []
        for model_id, last_time in self.model_last_used.items():
            if now - last_time > idle_threshold_sec:
                evict.append(model_id)
        return evict


scheduler = HardwareScheduler()

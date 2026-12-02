import torch
from engine.exceptions.errors import ResourceExhaustedError

class ResourceMonitor:
    """Monitors GPU resources and enforces VRAM policy."""

    def __init__(self, vram_max_device_used_gb: float = 5.5):
        self.max_used_bytes = int(vram_max_device_used_gb * 1024**3)

    def is_gpu_available(self) -> bool:
        """Checks if device-wide VRAM usage is within policy threshold."""
        if not torch.cuda.is_available():
            return False

        free_bytes, total_bytes = torch.cuda.mem_get_info()
        device_wide_used = total_bytes - free_bytes

        return device_wide_used <= self.max_used_bytes

    def check_and_raise(self):
        """Raises ResourceExhaustedError if policy threshold exceeded."""
        if not self.is_gpu_available():
            raise ResourceExhaustedError("Device-wide VRAM usage exceeds 5.5 GB policy threshold.")

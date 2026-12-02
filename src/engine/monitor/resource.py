import os
from typing import Optional

import torch
from engine.exceptions.errors import ResourceExhaustedError


DEFAULT_MIN_FREE_VRAM_GB = 2.5
ENV_MIN_FREE_VRAM_GB = "VOXORA_MIN_FREE_VRAM_GB"


class ResourceMonitor:
    """Monitors GPU resources and enforces minimum free VRAM policy."""

    def __init__(self, min_free_vram_gb: Optional[float] = None):
        if min_free_vram_gb is None:
            min_free_vram_gb = float(os.getenv(ENV_MIN_FREE_VRAM_GB, DEFAULT_MIN_FREE_VRAM_GB))
        self.min_free_vram_gb = float(min_free_vram_gb)
        self.min_free_bytes = int(self.min_free_vram_gb * 1024**3)

    def is_gpu_available(self) -> bool:
        """Checks if device-wide free VRAM meets the minimum free threshold."""
        if not torch.cuda.is_available():
            return False

        free_bytes, _total_bytes = torch.cuda.mem_get_info()
        return free_bytes >= self.min_free_bytes

    def check_and_raise(self):
        """Raises ResourceExhaustedError if free VRAM is below policy threshold."""
        if not self.is_gpu_available():
            raise ResourceExhaustedError(
                f"Insufficient free GPU VRAM: minimum {self.min_free_vram_gb} GB free required."
            )

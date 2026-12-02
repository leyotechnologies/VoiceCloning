import os
from typing import Optional

import torch
from engine.exceptions.errors import ResourceExhaustedError


DEFAULT_MIN_FREE_VRAM_GB = 2.5
DEFAULT_MIN_FREE_VRAM_LOADED_GB = 0.75
ENV_MIN_FREE_VRAM_GB = "VOXORA_MIN_FREE_VRAM_GB"
ENV_MIN_FREE_VRAM_LOADED_GB = "VOXORA_MIN_FREE_VRAM_LOADED_GB"


class ResourceMonitor:
    """Monitors GPU resources and enforces minimum free VRAM policy."""

    def __init__(
        self,
        min_free_vram_gb: Optional[float] = None,
        min_free_vram_loaded_gb: Optional[float] = None,
    ):
        if min_free_vram_gb is None:
            min_free_vram_gb = float(os.getenv(ENV_MIN_FREE_VRAM_GB, DEFAULT_MIN_FREE_VRAM_GB))
        if min_free_vram_loaded_gb is None:
            min_free_vram_loaded_gb = float(
                os.getenv(ENV_MIN_FREE_VRAM_LOADED_GB, DEFAULT_MIN_FREE_VRAM_LOADED_GB)
            )
        self.min_free_vram_gb = float(min_free_vram_gb)
        self.min_free_bytes = int(self.min_free_vram_gb * 1024**3)
        self.min_free_vram_loaded_gb = float(min_free_vram_loaded_gb)
        self.min_free_loaded_bytes = int(self.min_free_vram_loaded_gb * 1024**3)

    def is_gpu_available(self, model_loaded: bool = False) -> bool:
        """Checks if device-wide free VRAM meets the cold-load or warm-inference threshold."""
        if not torch.cuda.is_available():
            return False

        free_bytes, _total_bytes = torch.cuda.mem_get_info()
        required = self.min_free_loaded_bytes if model_loaded else self.min_free_bytes
        return free_bytes >= required

    def check_and_raise(self, model_loaded: bool = False):
        """Raises ResourceExhaustedError if free VRAM is below policy threshold."""
        if not self.is_gpu_available(model_loaded=model_loaded):
            req_gb = self.min_free_vram_loaded_gb if model_loaded else self.min_free_vram_gb
            raise ResourceExhaustedError(
                f"Insufficient free GPU VRAM: minimum {req_gb} GB free required."
            )

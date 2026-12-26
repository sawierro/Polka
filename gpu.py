"""Locate the CUDA libraries shipped in this project's virtual environment."""
from pathlib import Path
import os
import sys

vendor = Path(sys.prefix) / "Lib/site-packages/nvidia"
bins = [str(d) for d in vendor.glob("*/bin")]
os.environ["PATH"] = os.pathsep.join(bins + [os.environ["PATH"]])
os.environ["CUDA_PATH"] = str(vendor/"cuda_runtime")
dll_dirs = [os.add_dll_directory(d) for d in bins]

#!/usr/bin/env python3
"""Compatibility entry point for the H20 controller's historical filename."""
import os
from pathlib import Path
import sys

controller = Path(__file__).resolve().with_name("run-gemm.py")
os.execv(sys.executable, [sys.executable, "-B", str(controller), *sys.argv[1:]])

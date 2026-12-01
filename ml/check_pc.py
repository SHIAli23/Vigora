"""Check whether this computer is ready to train the photo classifier, and how.

Prints the Python version, whether torch is installed and sees an NVIDIA GPU,
the CPU cores, free memory and free disk space, then recommends a command:

    GPU found     ->  python ml/train.py           (full training)
    no GPU        ->  python ml/train.py --fast    (features once, last layer only)

If torch is the CPU-only build but the computer has an NVIDIA card, it explains
how to install the CUDA build of torch instead.

Usage:
    python ml/check_pc.py
"""

from __future__ import annotations

import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ML_DIR = Path(__file__).resolve().parent
REQUIREMENTS = ML_DIR / "requirements-train.txt"
SUPPORTED_PYTHON = ((3, 10), (3, 13))
MIN_RAM_GB = 4
MIN_DISK_GB = 5  # base model + Hugging Face caches + checkpoints
# import name -> pip name of the training packages besides torch
PACKAGES = {
    "torchvision": "torchvision",
    "transformers": "transformers",
    "datasets": "datasets",
    "accelerate": "accelerate",
    "sklearn": "scikit-learn",
    "matplotlib": "matplotlib",
    "PIL": "Pillow",
}
GB = 1024**3


# ------------------------------------------------------------------ checks


def python_info() -> dict:
    v = sys.version_info[:2]
    low, high = SUPPORTED_PYTHON
    return {
        "version": platform.python_version(),
        "supported": low <= v <= high,
        "in_venv": sys.prefix != sys.base_prefix,
    }


def torch_info() -> dict:
    """torch version, whether it is a CUDA build and the GPU it sees (if any)."""
    try:
        import torch
    except ImportError:
        return {"installed": False}
    info = {
        "installed": True,
        "version": torch.__version__,
        "cuda_build": torch.version.cuda is not None,
        "cuda_version": torch.version.cuda,
        "gpu": None,
    }
    try:
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            info["gpu"] = {"name": props.name, "memory_gb": props.total_memory / GB}
    except Exception as exc:  # noqa: BLE001 - a broken driver should not stop the check
        info["error"] = str(exc)
    return info


def nvidia_gpus() -> list[dict]:
    """NVIDIA cards reported by nvidia-smi (empty if there is none or no driver)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout
        header = subprocess.run([exe], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    # "CUDA Version: 12.8" (older drivers) or "CUDA UMD Version: 13.3" (newer ones)
    match = re.search(r"CUDA (?:UMD )?Version:\s*([\d.]+)", header)
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            try:
                memory = float(parts[1]) / 1024
            except ValueError:
                memory = None
            gpus.append(
                {"name": parts[0], "memory_gb": memory, "driver": parts[2], "cuda": match.group(1) if match else None}
            )
    return gpus


def free_ram_gb() -> float | None:
    """Available memory in GB, or None if it can't be read."""
    try:
        if platform.system() == "Windows":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys / GB
        elif Path("/proc/meminfo").exists():
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024 / GB
        elif hasattr(os, "sysconf"):
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES") / GB
    except Exception:  # noqa: BLE001 - only informational
        pass
    return None


def free_disk_gb(path: Path = ML_DIR) -> float:
    return shutil.disk_usage(path).free / GB


def missing_packages() -> list[str]:
    return [pip for module, pip in PACKAGES.items() if importlib.util.find_spec(module) is None]


def pinned_versions() -> dict[str, str]:
    """torch / torchvision versions pinned in requirements-train.txt."""
    pins = {}
    if REQUIREMENTS.exists():
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^(torch|torchvision)==([\w.+]+)", line.strip())
            if m:
                pins[m.group(1)] = m.group(2)
    return pins


def gather() -> dict:
    return {
        "python": python_info(),
        "torch": torch_info(),
        "nvidia": nvidia_gpus(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_gb": free_ram_gb(),
        "disk_gb": free_disk_gb(),
        "missing": missing_packages(),
    }


# ---------------------------------------------------------------- advice


def cuda_install_lines(info: dict) -> list[str]:
    pins = pinned_versions()
    torch_v = pins.get("torch", "<version>")
    vision_v = pins.get("torchvision", "<version>")
    driver_cuda = next((g["cuda"] for g in info["nvidia"] if g.get("cuda")), None)
    limit = f" (your driver supports CUDA up to {driver_cuda})" if driver_cuda else ""
    return [
        "torch is the CPU-only build, but this computer has an NVIDIA GPU. Install the CUDA build:",
        "  pip uninstall -y torch torchvision",
        f"  pip install torch=={torch_v} torchvision=={vision_v} --index-url https://download.pytorch.org/whl/cuXXX",
        "  where cuXXX is a CUDA version listed on https://pytorch.org/get-started/locally/",
        f"  (Stable, Windows, Pip, Python), e.g. cu128 for CUDA 12.8, not newer than the driver{limit}.",
        "  Then run this check again.",
    ]


def advice(info: dict) -> tuple[list[str], list[str]]:
    """(warnings, recommendation lines)."""
    warnings: list[str] = []
    py, torch = info["python"], info["torch"]
    low, high = SUPPORTED_PYTHON
    if not py["supported"]:
        warnings.append(
            f"Python {py['version']} is not supported by the pinned packages; use Python "
            f"{low[0]}.{low[1]}-{high[0]}.{high[1]} (e.g. py -3.12 -m venv ml/.venv)."
        )
    if not py["in_venv"]:
        warnings.append(
            "Not in a virtual environment. Recommended: py -3.12 -m venv ml/.venv, then "
            "ml\\.venv\\Scripts\\activate (PowerShell) and pip install -r ml/requirements-train.txt"
        )
    if info["missing"]:
        warnings.append(
            f"Missing packages: {', '.join(info['missing'])} - run: pip install -r ml/requirements-train.txt"
        )
    if info["ram_gb"] is not None and info["ram_gb"] < MIN_RAM_GB:
        warnings.append(
            f"Only {info['ram_gb']:.1f} GB of free memory; close other programs or use a smaller --batch-size (8)."
        )
    if info["disk_gb"] < MIN_DISK_GB:
        warnings.append(f"Only {info['disk_gb']:.1f} GB free on disk; training needs about {MIN_DISK_GB} GB.")

    if not torch["installed"]:
        lines = ["torch is not installed: pip install -r ml/requirements-train.txt"]
        if info["nvidia"]:
            lines += cuda_install_lines(info)
        return warnings, lines

    gpu = torch.get("gpu")
    if gpu:
        lines = [
            f"GPU ready ({gpu['name']}): full training gives the best model.",
            "  python ml/train.py",
        ]
        if gpu["memory_gb"] < 6:
            lines.append(f"  With {gpu['memory_gb']:.1f} GB of GPU memory add --batch-size 16 if it runs out of memory.")
        return warnings, lines

    lines = []
    if info["nvidia"] and not torch["cuda_build"]:
        lines += cuda_install_lines(info) + ["", "Until then, train on the CPU:"]
    elif info["nvidia"]:
        lines += [
            "torch has CUDA, but cannot use the NVIDIA GPU"
            + (f" ({torch['error']})" if torch.get("error") else "")
            + ". Update the NVIDIA driver, then run this check again.",
            "",
            "Until then, train on the CPU:",
        ]
    else:
        lines.append("No NVIDIA GPU: train on the CPU with --fast (minutes instead of hours).")
    lines += [
        "  python ml/train.py --fast",
        "  (computes the image features once, then trains only the last layer;",
        "   --freeze-backbone is slower but uses augmentation; full training on a CPU takes hours)",
    ]
    return warnings, lines


# ------------------------------------------------------------------- main


def report(info: dict) -> str:
    py, torch = info["python"], info["torch"]
    rows = [f"Python:      {py['version']}" + ("" if py["supported"] else "  (not supported - use 3.10-3.13)")]
    if torch["installed"]:
        build = f"CUDA {torch['cuda_version']} build" if torch["cuda_build"] else "CPU-only build"
        rows.append(f"torch:       {torch['version']} ({build})")
        gpu = torch.get("gpu")
        rows.append(f"GPU (torch): {gpu['name']}, {gpu['memory_gb']:.1f} GB" if gpu else "GPU (torch): none")
    else:
        rows.append("torch:       not installed")
    if info["nvidia"]:
        for g in info["nvidia"]:
            mem = f", {g['memory_gb']:.1f} GB" if g.get("memory_gb") else ""
            rows.append(f"nvidia-smi:  {g['name']}{mem}, driver {g['driver']}")
    else:
        rows.append("nvidia-smi:  no NVIDIA GPU found")
    rows.append(f"CPU cores:   {info['cpu_cores']}")
    rows.append(f"Free RAM:    {info['ram_gb']:.1f} GB" if info["ram_gb"] is not None else "Free RAM:    unknown")
    rows.append(f"Free disk:   {info['disk_gb']:.1f} GB (on the drive with {ML_DIR})")

    warnings, lines = advice(info)
    out = ["Training check for the Vigora photo classifier", "-" * 50, *rows, ""]
    for w in warnings:
        out.append(f"WARNING: {w}")
    if warnings:
        out.append("")
    out += ["Recommendation:", *lines]
    return "\n".join(out)


def main() -> int:
    print(report(gather()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

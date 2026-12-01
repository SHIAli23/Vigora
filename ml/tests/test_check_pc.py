"""Tests for check_pc.py with the GPU checks replaced (works on any computer)."""

import sys

import check_pc

CPU_TORCH = {"installed": True, "version": "2.14.1+cpu", "cuda_build": False, "cuda_version": None, "gpu": None}
CARD = {"name": "NVIDIA GeForce RTX 3060", "memory_gb": 12.0, "driver": "580.10", "cuda": "13.0"}


def test_runs_without_a_gpu(monkeypatch, capsys):
    monkeypatch.setattr(check_pc, "nvidia_gpus", lambda: [])
    try:
        import torch
    except ImportError:
        pass  # without torch there is no GPU to hide
    else:
        monkeypatch.setattr(torch.cuda, "is_available", lambda: False)

    assert check_pc.main() == 0
    out = capsys.readouterr().out
    for line in ("Python:", "torch:", "CPU cores:", "Free RAM:", "Free disk:", "Recommendation:"):
        assert line in out
    assert "python ml/train.py --fast" in out
    assert "pip uninstall" not in out


def test_cpu_torch_with_an_nvidia_card_explains_the_cuda_build(monkeypatch):
    monkeypatch.setattr(check_pc, "torch_info", lambda: CPU_TORCH)
    monkeypatch.setattr(check_pc, "nvidia_gpus", lambda: [CARD])
    out = check_pc.report(check_pc.gather())
    assert "CPU-only build" in out
    assert "RTX 3060" in out
    assert "pip uninstall -y torch torchvision" in out
    assert "download.pytorch.org/whl/cu" in out
    assert "CUDA up to 13.0" in out
    assert "python ml/train.py --fast" in out  # until the CUDA build is installed


def test_gpu_recommends_full_training(monkeypatch):
    gpu_torch = {**CPU_TORCH, "cuda_build": True, "cuda_version": "12.8", "gpu": {"name": "RTX 3060", "memory_gb": 12.0}}
    monkeypatch.setattr(check_pc, "torch_info", lambda: gpu_torch)
    monkeypatch.setattr(check_pc, "nvidia_gpus", lambda: [CARD])
    _, lines = check_pc.advice(check_pc.gather())
    assert "  python ml/train.py" in lines
    assert not any("--fast" in line for line in lines)


def test_missing_torch_and_old_python(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)  # import torch now fails
    assert check_pc.torch_info() == {"installed": False}

    info = check_pc.gather()
    info["python"] = {"version": "3.9.18", "supported": False, "in_venv": True}
    warnings, lines = check_pc.advice(info)
    assert any("3.10-3.13" in w for w in warnings)
    assert any("pip install -r ml/requirements-train.txt" in line for line in lines)


def test_free_ram_and_disk_are_read():
    assert check_pc.free_disk_gb() > 0
    ram = check_pc.free_ram_gb()
    assert ram is None or ram > 0

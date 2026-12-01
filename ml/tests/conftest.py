import os
import sys
from pathlib import Path

# Make the scripts in ml/ importable (classes.py, build_dataset.py, ...).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Tests never download anything from Hugging Face.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")

import sys
from pathlib import Path

# Make the scripts in ml/ importable (classes.py, build_dataset.py, ...).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

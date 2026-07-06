"""Checkpoint module configuration."""

from pathlib import Path
from config import WORKDIR

CHECKPOINT_DIR = WORKDIR / ".checkpoints"
CHECKPOINT_RETENTION_DAYS = 7

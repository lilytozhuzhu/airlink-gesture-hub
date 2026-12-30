"""Make the src layout importable from a checkout without pip."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[1] / "src" / "phone_hub")]

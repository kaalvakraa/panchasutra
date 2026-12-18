import os
import sys
import tempfile
from pathlib import Path

# keep test data out of the real data folder; must be set before market-lab's modules are imported
os.environ.setdefault("PANCHASUTRA_DATA", tempfile.mkdtemp(prefix="ps-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

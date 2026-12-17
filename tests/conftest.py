import os
import sys
import tempfile

# Configure before the app is imported.
_tmp = tempfile.mkdtemp()
os.environ.update(
    EMBEDDINGS="hash",
    CHROMA_DIR=os.path.join(_tmp, "chroma"),
    DEMO_DIR=os.path.join(_tmp, "demo"),
    LLM_API_KEY="test-key",
    QUERIES_PER_MIN="1000",
    CONNECTS_PER_MIN="1000",
)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

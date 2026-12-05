"""Console launcher (shows Python errors, suitable for VS Code or troubleshooting)."""
from memocha import launch
from memocha_python import require_python_314

if __name__ == "__main__":
    require_python_314()
    launch()

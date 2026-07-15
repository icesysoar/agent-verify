import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_verify import runner

if __name__ == "__main__":
    raise SystemExit(runner.main())

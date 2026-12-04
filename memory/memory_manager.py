"""Kept for backward compatibility: the run log now lives in ``equity_agent/history.py``.

``AgentMemoryManager`` is ``equity_agent.history.RunLog`` with this folder as the default location of
``learnings.json`` (unchanged). New code should call ``equity_agent.history.log_run``.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from equity_agent.history import RunLog  # noqa: E402


class AgentMemoryManager(RunLog):
    def __init__(self, memory_dir=None):
        super().__init__(memory_dir or os.path.dirname(os.path.abspath(__file__)))

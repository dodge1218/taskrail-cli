"""TaskRail local task harness."""

__version__ = "0.2.2"

from .boundary import ignore_current_directory_for_programs as _ignore_cwd

_ignore_cwd()

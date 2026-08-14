"""A Jupyter kernel for gretl's hansl scripting language."""

from ._version import __version__
from .kernel import GretlKernel

__all__ = ["GretlKernel", "__version__"]

"""Entry point: python -m gretl_kernel -f {connection_file}"""

from .app import GretlKernelApp
from .kernel import GretlKernel

GretlKernelApp.launch_instance(kernel_class=GretlKernel)

"""Entry point: python -m gretl_kernel -f {connection_file}"""

from ipykernel.kernelapp import IPKernelApp

from .kernel import GretlKernel

IPKernelApp.launch_instance(kernel_class=GretlKernel)

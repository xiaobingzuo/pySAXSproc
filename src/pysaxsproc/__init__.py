"""pySAXSproc -- 2-D X-ray scattering image viewing, calibration and reduction.

A Python port of the MATLAB toolkit (SAXSimageviewer / detQCalib /
qCalibration).  See README.md for scope and PROGRESS.md for the current state
of the port.

Importing this package does not import Qt: the model
(:mod:`pysaxsproc.model`) and file io (:mod:`pysaxsproc.io`) layers are usable
headlessly for scripted reduction.  The GUI lives in :mod:`pysaxsproc.app`.
"""

__version__ = "0.1.0.dev0"

__all__ = ["__version__"]

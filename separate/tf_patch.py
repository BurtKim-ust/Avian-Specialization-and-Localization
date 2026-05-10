"""Patch tensorflow.lite to use ai_edge_litert instead."""
import sys
import types

# Create fake tensorflow.lite.python module
tf_lite = types.ModuleType("tensorflow.lite")
tf_lite_python = types.ModuleType("tensorflow.lite.python")

import ai_edge_litert.interpreter as litert_interp
tf_lite_python.interpreter = litert_interp

# Register in sys.modules so birdnet finds them
sys.modules["tensorflow.lite"] = tf_lite
sys.modules["tensorflow.lite.python"] = tf_lite_python
sys.modules["tensorflow.lite.python.interpreter"] = litert_interp

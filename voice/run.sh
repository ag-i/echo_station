#!/bin/sh
# Starts the assistant.  faster-whisper (ctranslate2) dlopens cuBLAS and cuDNN, which come from pip
# wheels here, and the dynamic loader only reads LD_LIBRARY_PATH at process start: hence this wrapper.
cd "$(dirname "$0")"
SP=$PWD/.venv/lib/python3.13/site-packages/nvidia
export LD_LIBRARY_PATH="$SP/cublas/lib:$SP/cudnn/lib:$SP/cuda_nvrtc/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec .venv/bin/python server.py "$@"

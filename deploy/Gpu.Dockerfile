ARG WORKER
FROM ${WORKER}
USER root
RUN pip install --no-cache-dir torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu126 && \
    pip install --no-cache-dir transformers==4.57.6 accelerate==1.12.0 pillow==12.1.1 lm-format-enforcer==0.11.3 && \
    python -c 'from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor; from lmformatenforcer.integrations.transformers import build_transformers_prefix_allowed_tokens_fn'
ENV HF_HOME=/tmp/hf HF_HUB_DISABLE_XET=1
USER appuser
ENTRYPOINT ["python", "-m", "src.gpu"]

#!/bin/bash
#SBATCH -p gpu-leeburton-pool
#SBATCH --account=power-leeburton-users_v2
#SBATCH --gres=gpu:nvidia_h100_80gb_hbm3:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=7-00:00:00
#SBATCH --signal=B:TERM@300
#SBATCH --open-mode=append
#SBATCH --output=logs/bmd-llm-%j.out

ENV=/bmd/bmdguest/envs/bmd-llm
export PATH="$ENV/bin:$PATH"

export HF_HOME=/bmd/bmdguest/projects/bmd-guest/hf_cache
export VLLM_CACHE_ROOT=/bmd/bmdguest/projects/bmd-guest/vllm_cache
mkdir -p "$HF_HOME" "$VLLM_CACHE_ROOT"

# The model BMD Guest uses is a deployment setting. Override these when
# submitting (sbatch exports the environment); the defaults are the current
# model. Changing them also needs the broker's "model" and "context_chars".
MODEL_ID="${BMD_GUEST_MODEL_ID:-google/gemma-4-26b-a4b-it}"
SERVED_NAME="${BMD_GUEST_SERVED_NAME:-gemma-4-26b}"
MAX_MODEL_LEN="${BMD_GUEST_MAX_MODEL_LEN:-32768}"
QUANTIZATION="${BMD_GUEST_QUANTIZATION-fp8}"      # set to "" for none
echo "Serving $MODEL_ID as $SERVED_NAME (max_model_len=$MAX_MODEL_LEN, quantization=${QUANTIZATION:-none})"

$ENV/bin/vllm serve "$MODEL_ID" \
  ${QUANTIZATION:+--quantization "$QUANTIZATION"} \
  --host 0.0.0.0 \
  --port 8000 \
  --served-model-name "$SERVED_NAME" \
  --max-model-len "$MAX_MODEL_LEN" \
  --gpu-memory-utilization 0.90 &

VLLM_PID=$!

trap 'echo "Walltime approaching, shutting down"; kill $VLLM_PID; wait $VLLM_PID; scontrol requeue $SLURM_JOB_ID; exit 0' TERM
wait $VLLM_PID

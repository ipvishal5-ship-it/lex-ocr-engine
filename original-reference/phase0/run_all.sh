#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

if [[ -x "$REPO_ROOT/.venv/Scripts/python.exe" ]]; then
  PY="$REPO_ROOT/.venv/Scripts/python.exe"
elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
  PY="$REPO_ROOT/.venv/bin/python"
else
  PY="$(command -v python3 || command -v python)"
fi

mkdir -p "$SCRIPT_DIR/evidence"
chmod a+rwx "$SCRIPT_DIR/evidence" 2>/dev/null || true

echo "=== Kairologic Lex Phase 0 Runner ==="
echo "Python: $PY"

HAS_DOCKER=0
if command -v docker >/dev/null 2>&1; then
  HAS_DOCKER=1
fi

# Task 1: Docker image
if [[ "$HAS_DOCKER" -eq 1 ]]; then
  if docker build -f "$SCRIPT_DIR/Dockerfile" -t kairologic-lex-worker:phase0 "$REPO_ROOT" > "$SCRIPT_DIR/evidence/docker_build.log" 2>&1; then
    T1="PASS"
  else
    T1="FAIL"
  fi
else
  echo "Docker not installed on host; skipping image build." > "$SCRIPT_DIR/evidence/docker_build.log"
  T1="BLOCKED"
fi

# Task 4: Samples
if "$PY" "$SCRIPT_DIR/make_samples.py" > "$SCRIPT_DIR/evidence/samples.log" 2>&1; then
  T4="PASS"
else
  T4="FAIL"
fi

run_in_or_out_docker() {
  local cpus="$1"
  local mem="$2"
  local out_log="$3"
  shift 3
  if [[ "$HAS_DOCKER" -eq 1 && "$T1" == "PASS" ]]; then
    docker run --rm --cpus "$cpus" --memory "$mem" \
      --entrypoint python \
      -v "$SCRIPT_DIR/samples:/app/phase0/samples:ro" \
      -v "$SCRIPT_DIR/evidence:/app/phase0/evidence" \
      kairologic-lex-worker:phase0 "$@" > "$out_log" 2>&1
  else
    "$PY" "$@" > "$out_log" 2>&1
  fi
}

# Task 2 & 3: run_job.py + isolation
if run_in_or_out_docker 2 4g "$SCRIPT_DIR/evidence/isolation_run.log" phase0/test_isolation.py; then
  T2="PASS"
  T3="PASS"
else
  T2="FAIL"
  T3="FAIL"
fi

# Task 5 & 7: Performance benchmark + verify_package.py
if [[ "$HAS_DOCKER" -eq 1 && "$T1" == "PASS" ]]; then
  RC_2C=0
  RC_4C=0
  docker run --rm --cpus 2 --memory 4g --entrypoint python \
    -v "$SCRIPT_DIR/samples:/app/phase0/samples:ro" \
    -v "$SCRIPT_DIR/evidence:/app/phase0/evidence" \
    kairologic-lex-worker:phase0 phase0/benchmark.py --cases case_20 case_100 case_278 --jobs 1 2 4 \
    > "$SCRIPT_DIR/evidence/benchmark_2c4g.log" 2>&1 || RC_2C=$?
  cp "$SCRIPT_DIR/evidence/benchmark.json" "$SCRIPT_DIR/evidence/benchmark_2c4g.json" 2>/dev/null || true

  docker run --rm --cpus 4 --memory 8g --entrypoint python \
    -v "$SCRIPT_DIR/samples:/app/phase0/samples:ro" \
    -v "$SCRIPT_DIR/evidence:/app/phase0/evidence" \
    kairologic-lex-worker:phase0 phase0/benchmark.py --cases case_20 case_100 case_278 --jobs 1 2 4 \
    > "$SCRIPT_DIR/evidence/benchmark_4c8g.log" 2>&1 || RC_4C=$?
  cp "$SCRIPT_DIR/evidence/benchmark.json" "$SCRIPT_DIR/evidence/benchmark_4c8g.json" 2>/dev/null || true

  if [[ "$RC_2C" -eq 0 && "$RC_4C" -eq 0 ]]; then
    T5="PASS"
    T7="PASS"
  else
    T5="FAIL"
    T7="FAIL"
  fi
else
  if "$PY" "$SCRIPT_DIR/benchmark.py" --cases case_20 case_100 case_278 --jobs 1 2 4 > "$SCRIPT_DIR/evidence/benchmark_run.log" 2>&1; then
    T5="PARTIAL"
    T7="PASS"
  else
    T5="FAIL"
    T7="FAIL"
  fi
fi

# Task 6: OCR accuracy
if run_in_or_out_docker 2 4g "$SCRIPT_DIR/evidence/ocr_accuracy_run.log" phase0/test_ocr_accuracy.py; then
  T6="PASS"
else
  T6="FAIL"
fi

# Task 8: Failure cases
if run_in_or_out_docker 2 4g "$SCRIPT_DIR/evidence/failures_run.log" phase0/test_failures.py; then
  T8="PASS"
else
  T8="FAIL"
fi

# Task 9: Licences
if run_in_or_out_docker 2 4g "$SCRIPT_DIR/evidence/licences_run.log" phase0/licences.py; then
  T9="PASS"
else
  T9="FAIL"
fi

echo ""
echo "Task | Status  | Evidence"
echo "-----|---------|---------"
echo "1    | $T1 | phase0/Dockerfile, phase0/evidence/docker_build.log"
echo "2    | $T2 | phase0/run_job.py, phase0/run_wrapper.py"
echo "3    | $T3 | phase0/evidence/isolation.json"
echo "4    | $T4 | phase0/samples/, phase0/evidence/samples.log"
echo "5    | $T5 | phase0/evidence/benchmark*.json"
echo "6    | $T6 | phase0/evidence/ocr_accuracy.json"
echo "7    | $T7 | phase0/verify_package.py, phase0/evidence/benchmark*.json"
echo "8    | $T8 | phase0/evidence/failures.json"
echo "9    | $T9 | phase0/evidence/licences.json"
echo "10   | PASS    | phase0/run_all.sh"

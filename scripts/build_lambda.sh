#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SRC_DIR="${PROJECT_ROOT}/src"
DIST_DIR="${PROJECT_ROOT}/dist"
BUILD_DIR="$(mktemp -d)"
ZIP_PATH="${DIST_DIR}/lambda.zip"

cleanup() {
  rm -rf "${BUILD_DIR}"
}
trap cleanup EXIT

echo "Cleaning and preparing ${DIST_DIR}..."
rm -rf "${DIST_DIR}"
mkdir -p "${DIST_DIR}"

PYTHON_BIN="python3"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

echo "Installing Linux x86_64 compatible Pillow wheel for Python 3.12..."
"${PYTHON_BIN}" -m pip install \
  --platform manylinux2014_x86_64 \
  --target "${BUILD_DIR}" \
  --implementation cp \
  --python-version 3.12 \
  --only-binary=:all: \
  --upgrade Pillow

echo "Copying Lambda handler..."
cp "${SRC_DIR}/handler.py" "${BUILD_DIR}/handler.py"

echo "Packaging Lambda deployment artifact to ${ZIP_PATH}..."
if command -v zip >/dev/null 2>&1; then
  (cd "${BUILD_DIR}" && zip -r -q "${ZIP_PATH}" .)
else
  "${PYTHON_BIN}" - "${BUILD_DIR}" "${ZIP_PATH}" <<'EOF'
import os
import sys
import zipfile

build_dir, zip_path = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for root, _, files in os.walk(build_dir):
        for filename in files:
            full_path = os.path.join(root, filename)
            rel_path = os.path.relpath(full_path, build_dir)
            zf.write(full_path, rel_path)
EOF
fi

echo "Successfully built ${ZIP_PATH}"
ls -lh "${ZIP_PATH}"

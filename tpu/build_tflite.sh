#!/usr/bin/env bash
# Cross-compile TFLite label_image (with NNAPI + top-k labels) for android arm64.
# Runs INSIDE an ubuntu:22.04 container with /work mounted. Logs everything.
set -eux

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends git cmake build-essential wget unzip python3 ca-certificates

cd /work

# --- Android NDK r25c ---
NDK=/work/android-ndk-r25c
if [ ! -d "$NDK" ]; then
  wget -q https://dl.google.com/android/repository/android-ndk-r25c-linux.zip
  unzip -q android-ndk-r25c-linux.zip
  rm -f android-ndk-r25c-linux.zip
fi

# --- TensorFlow source (shallow, pinned) ---
if [ ! -d tensorflow ]; then
  git clone --depth 1 --branch v2.16.1 https://github.com/tensorflow/tensorflow.git
fi

# --- CMake configure for android arm64 (NNAPI is ON by default on android) ---
mkdir -p /work/tflite_build
cd /work/tflite_build
cmake ../tensorflow/tensorflow/lite \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a \
  -DANDROID_PLATFORM=android-27 \
  -DCMAKE_BUILD_TYPE=Release \
  -DTFLITE_ENABLE_GPU=OFF \
  -DTFLITE_ENABLE_XNNPACK=ON

# Build the core lib first (long pole), then the label_image example.
cmake --build . -j"$(nproc)" --target tensorflow-lite 2>&1
echo "=== LIB_BUILD_DONE ==="

# label_image is an example target in the TFLite CMake tree.
if cmake --build . -j"$(nproc)" --target label_image 2>&1; then
  echo "=== LABEL_IMAGE_BUILD_DONE ==="
  find /work/tflite_build -name 'label_image' -type f -exec cp {} /work/label_image_arm64 \; -print
else
  echo "=== LABEL_IMAGE_TARGET_MISSING — falling back to minimal ==="
  cmake --build . -j"$(nproc)" --target minimal 2>&1 || true
  find /work/tflite_build -name 'minimal' -type f -exec cp {} /work/minimal_arm64 \; -print
fi
echo "=== ALL_DONE ==="
ls -la /work/label_image_arm64 /work/minimal_arm64 2>/dev/null || true

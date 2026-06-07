# EdgeTPU image classification on the Pixel (Tensor G4 / Darwinn TPU)

`classify_image` runs MobileNet-v1 **purely on the Darwinn EdgeTPU** at ~1.25 ms/inference
(≈20× CPU). This documents how, and the dead-ends so nobody re-walks them.

## The result (measured, on-device)

| backend | MobileNet-v1 224 int8 | nodes on accelerator |
|---|---|---|
| CPU (XNNPACK, 8-thread) | 10.7 ms | — |
| GPU (Mali, OpenGL fallback) | 14.3 ms | 31/31 |
| **EdgeTPU (NNAPI, CPU-disabled)** | **1.25–1.58 ms** | **31/31, 1 partition** |

20× over single-thread CPU, 6.8× over multithreaded XNNPACK. Labels match CPU exactly
(correctness check). `9k=.jpg` → jersey/notebook/barbershop (low confidence — it's a thumbnail).

## How (the route that works)

NNAPI is the **only** sanctioned path to the Tensor TPU from userspace. You do **not** dlopen
the vendor delegate; you let NNAPI broker to its `google-edgetpu` device.

```
./label_image -m mobilenet_v1_1.0_224_quant.tflite -i img.bmp -l labels.txt \
  --use_nnapi=true --nnapi_accelerator_name=google-edgetpu --disable_nnapi_cpu=true
```

- `--nnapi_accelerator_name=google-edgetpu` pins the TPU.
- `--disable_nnapi_cpu=true` disables NNAPI's CPU reference device → **pure TPU or fail loudly**
  (no silent CPU fallback hiding behind "31/31 delegated").
- `label_image` reads **BMP only** — `classify_image` converts the input to 220×224 BMP first.

`classify_image` shells out to this binary and enforces a guard: if `Applied NNAPI delegate`
is absent from the output, it returns an error rather than a CPU result.

## Dead-ends (do not retry)

1. **`load_delegate('/vendor/lib64/libedgetpu_litert.so')` from Python** — blocked.
   - In glibc proot: `libdl.so: cannot open shared object file` (Bionic dep, glibc can't satisfy).
   - In native Bionic Termux: `not accessible for the namespace "(default)"` — Android linker
     isolation walls `/vendor/lib64` off from app-domain processes. **No build fixes this.**
2. **NNAPI from Python `tflite_runtime`** — no NNAPI delegate `.so` exists to `load_delegate`;
   NNAPI is compiled into the C++ runtime and not surfaced to Python. Hence the C++ binary.
3. **`--backend=google_tensor_artisan` (LiteRT Tensor executor)** — `Unsupported backend: 5` on
   G4; the public `litert_lm_main` doesn't implement it. G5-gated (see `g5_kit/`).

## Build recipe (the binary)

`label_image` was cross-compiled with CMake + Android NDK r25c (TF v2.16.1) — see
`build_tflite.sh`. NOT bazel. One target:

```
cmake ../tensorflow/tensorflow/lite \
  -DCMAKE_TOOLCHAIN_FILE=$NDK/build/cmake/android.toolchain.cmake \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-27 -DCMAKE_BUILD_TYPE=Release
cmake --build . --target label_image    # NNAPI provider is built in by default on android
```

Run it from inside the proot or native Termux with `LD_LIBRARY_PATH=/vendor/lib64:.` so NNAPI's
google-edgetpu driver resolves.

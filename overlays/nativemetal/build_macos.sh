#!/bin/bash
set -euo pipefail
# Run in a work directory containing patched nm/ and mesa/ trees.
sdk=$(xcrun --sdk iphoneos --show-sdk-path)
export IPHONEOS_DEPLOYMENT_TARGET=26.0
target=(-target arm64e-apple-ios26.0 -isysroot "$sdk")
cat > cross.ini <<EOF
[binaries]
bison = '$(command -v bison)'
c = ['clang', '-target', 'arm64e-apple-ios26.0', '-isysroot', '$sdk']
cpp = ['clang++', '-target', 'arm64e-apple-ios26.0', '-isysroot', '$sdk']
objc = ['clang', '-target', 'arm64e-apple-ios26.0', '-isysroot', '$sdk']
objcpp = ['clang++', '-target', 'arm64e-apple-ios26.0', '-isysroot', '$sdk']
ar = 'ar'
strip = 'strip'
[host_machine]
system = 'darwin'
cpu_family = 'aarch64'
cpu = 'arm64e'
endian = 'little'
EOF
rust_src="$(rustc --print sysroot)/lib/rustlib/src/rust/library"
# Use the standard library's bundled crates for the arm64e target.
export RUSTC_BOOTSTRAP=1
# Enable full NIR generation. Ninja only builds the static libraries listed below.
meson setup build mesa --cross-file cross.ini --wrap-mode=nofallback --buildtype=release \
  -Db_ndebug=true -Dplatforms= -Dgallium-drivers=softpipe -Dvulkan-drivers= -Dtools=freedreno \
  -Dglx=disabled -Degl=disabled -Dgbm=disabled -Dllvm=disabled -Dgles1=disabled \
  -Dgles2=disabled -Dopengl=true -Dzstd=disabled -Dxmlconfig=disabled -Dexpat=disabled \
  -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled
libs=(src/freedreno/{ir3/libfreedreno_ir3,isa/libir3encode,isa/libir3decode,common/libfreedreno_common}.a
      src/compiler/{nir/libnir,isaspec/libisaspec,libcompiler}.a src/util/libmesa_util.a
      src/c11/impl/libmesa_util_c11.a src/util/{libmesa_util_simd,blake3/libblake3}.a)
ninja -C build "${libs[@]}"

base=("${target[@]}" -O2 -std=c++20 -fstack-protector-strong -DNDEBUG -D_DARWIN_C_SOURCE
      -DNM_PM4_ENABLE_A8XX=1 -DNM_AIR_HAS_MESA=1 -Inm/schema/include
      -Inm/cpp/pm4-a740/include -Inm/cpp/air-to-nir/include)
air=(-DHAVE_FUNC_ATTRIBUTE_PACKED=1 -DUTIL_ARCH_LITTLE_ENDIAN=1 -DUTIL_ARCH_BIG_ENDIAN=0
     -DHAVE_PTHREAD=1 -DHAVE_TIMESPEC_GET=1 -DHAVE_STRUCT_TIMESPEC=1)
for d in mesa/{include,src,src/compiler,src/compiler/nir,src/freedreno,src/freedreno/common,src/freedreno/ir3} \
         build/{src,src/compiler,src/compiler/nir,src/freedreno/ir3,src/freedreno/isa}; do
    air+=(-isystem "$d")
done
objects=()
mkdir -p obj
for src in nm/cpp/pm4-a740/src/{ib_writer,emitter,sysmem_3d,gmem_a740,ubwc_a740,descriptors_a740}.cpp \
           nm/cpp/compiler-shim/src/compiler_shim.cpp \
           nm/cpp/air-to-nir/src/{mtlb_parser,bitcode_reader,air_metadata,air_to_nir,ir3_pipeline,air_to_nir_cabi,air_cache}.cpp \
           nm/objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm; do
    obj="obj/$(basename "${src%.*}").o"
    objects+=("$obj")
    case "$src" in
        *.mm) flags=(-fobjc-arc -Wno-deprecated-declarations -DNM_V2_DYLIB_ENTRY=1) ;;
        */pm4-a740/*) flags=(-Inm/cpp/pm4-a740/third_party/mesa-registers/generated) ;;
        */compiler-shim/*) flags=(-Inm/cpp/compiler-shim/include) ;;
        *) flags=("${air[@]}") ;;
    esac
    clang++ "${base[@]}" "${flags[@]}" -c "$src" -o "$obj"
done
cargo --config 'source.crates-io.replace-with="rust-src"' \
    --config "source.rust-src.directory=\"$rust_src/vendor\"" \
    build --release --manifest-path nm/Cargo.toml -p native-metal-v2-ffi --lib \
    --target arm64e-apple-ios -Zbuild-std=std,panic_unwind
lib=libNativeMetalA830.dylib
clang++ "${target[@]}" -dynamiclib -install_name "@rpath/$lib" "${objects[@]}" \
    nm/target/arm64e-apple-ios/release/libnative_metal_v2_ffi.a "${libs[@]/#/build/}" \
    -Wl,-dead_strip -lobjc -lz -framework Foundation -framework Metal -framework IOSurface \
    -framework CoreFoundation -framework Accelerate -framework QuartzCore -framework IOKit -o "$lib"
strip -x "$lib"
codesign -f -s - --identifier com.annibale.NativeMetalA830 "$lib"
otool -L "$lib" | tee deps.txt
if grep -Ei 'vulkan|freedreno|metal2vulkan|LLVM|PrivateFrameworks' deps.txt; then
    echo "Forbidden dependency" >&2
    exit 1
fi
nm -gU "$lib" | grep ' T _nm_v2_create_device_for_port$' || { echo "Missing device entry" >&2; exit 1; }
codesign -v "$lib"

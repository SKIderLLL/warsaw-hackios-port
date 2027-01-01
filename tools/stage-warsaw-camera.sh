#!/bin/sh
# Run locally on a staged warsaw root with the patched kernel/userland sources.
set -eu
root=${1:?usage: stage-warsaw-camera.sh ROOT CAMERA_ARTIFACT_DIR}
ci=${2:?missing warsaw-camera directory}
top=$(dirname "$0")/..
tools=$top/src/hackios-xnu-kernel/tools
sh "$top/tools/stage-warsaw-video.sh" "$root" "$ci"
install -m 0755 "$ci/libannibale-media.dylib" "$root/lib/"
media='/annibale/lib/libannibale-media.dylib cameracaptured mediaserverd deferredmediad'
grep -q '^/annibale/lib/libannibale-media\.dylib ' "$root/etc/inject.conf" ||
    echo "$media" >> "$root/etc/inject.conf"

for sensor in sunny_ov20b40_front_i ofilm_ovx8000_wide_i; do
    case $sensor in
        sunny_*) mode=4; tab=ov20b-front; isp=ov20b40 ;;
        ofilm_*) mode=24; tab=ovx8000-wide; isp=ovx8000 ;;
    esac
    module=$top/fw/camera/com.qti.sensormodule.warsaw_$sensor.bin
    tuned=$top/fw/camera/com.qti.tuned.warsaw_$sensor.bin
    python3 "$tools/camsensor.py" --profile "$module" "$mode" "$root/fw/camera-$tab-mode$mode.tab" >/dev/null
    python3 "$tools/camtuning.py" "$tuned" "$root/fw/camera-$isp.isp" "$module" "$mode" >/dev/null
done

v57=$root/lib/CMCaptureResources/V57
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
WARSAW_PANEL=1 python3 "$top/src/hackios-xnu-userland/userland/mkcameraresources.py" "$v57" "$tmp/V57"
cp "$tmp/V57/"*.plist "$v57/"
